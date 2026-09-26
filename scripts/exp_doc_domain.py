# -*- coding: utf-8 -*-
"""文档域适配 · 实验脚手架（#66）

用途：在**不改生产代码**的前提下，比较预处理方式与聚合口径对文档域可分性的影响。
产出：分组统计（mean / max / ≥45）、组间间距、AUC、以及采集方式画像。

运行：
    set DOC_UNMOD_DIR=<未篡改样本目录>
    set DOC_TAMP_DIR=<篡改样本目录>
    python scripts/exp_doc_domain.py

默认目录（本机约定，样本不入库）：
    F:\\_verilens_repro\\pkg_docdomain\\SROIE_未篡改_抽样
    F:\\_verilens_repro\\pkg_docdomain\\T_SROIE_篡改_抽样\\images

口径说明：
    · 本脚本输出的是 **deep 分**（内核算出的原始分）；
      结果页/报告页显示的是 **final 分**，`final ≈ 0.7 × deep`（传统分≈0 时，契约 §6）
    · 评测前按 **≤16 MP** 过滤（超过会被编排层按 §11.3 拒收）
    · 仅用于实验，不改变任何生产路径；结论需回填 docs/ 实验记录
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

import torch  # noqa: E402

from forensics.kernels import provider_doc_unet as P  # noqa: E402
from forensics.kernels.provider_ui_unet import (  # noqa: E402
    GRID, INPUT_SIZE, OVERLAP, _connected_count, _tile_boxes,
)
from forensics.utils.scoring import score_from_map  # noqa: E402

MAX_PX = 16_000_000
FUSE = 0.7                      # final ≈ 0.7 × deep
UNMOD_DIR = os.environ.get("DOC_UNMOD_DIR", r"F:\_verilens_repro\pkg_docdomain\SROIE_未篡改_抽样")
TAMP_DIR = os.environ.get("DOC_TAMP_DIR", r"F:\_verilens_repro\pkg_docdomain\T_SROIE_篡改_抽样\images")


def collect(directory: str) -> list[str]:
    """收集 ≤16MP 的 jpg 样本（与编排层上限一致）。"""
    out: list[str] = []
    for dp, _dn, fns in os.walk(directory):
        for f in sorted(fns):
            if f.lower().endswith((".jpg", ".jpeg", ".png")):
                p = os.path.join(dp, f)
                with Image.open(p) as im:
                    w, h = im.size
                if w * h <= MAX_PX:
                    out.append(p)
    return out


def _to_tensor(pil_img):
    a = np.asarray(pil_img).astype(np.float32) / 255.0
    return torch.from_numpy(a).permute(2, 0, 1)


def _forward_map(model, dev, pil_img) -> np.ndarray:
    """整图 → 256×256 → 概率图。"""
    x = _to_tensor(pil_img).unsqueeze(0).to(dev)
    with torch.no_grad():
        return torch.sigmoid(model(x))[0, 0].cpu().numpy().astype("float32")


def _tile_tails(model, dev, rgb) -> tuple[np.ndarray, list]:
    """按 ui_unet 口径分块：每块 → 256×256 → 取块内 99 分位。"""
    w, h = rgb.size
    tg = _tile_boxes(w, h)
    xs = [_to_tensor(rgb.crop(box).resize((INPUT_SIZE, INPUT_SIZE), Image.BILINEAR)) for box, _g in tg]
    X = torch.stack(xs).to(dev)
    outs = []
    with torch.no_grad():
        for i in range(0, len(X), 8):
            outs.append(torch.sigmoid(model(X[i:i + 8])).flatten(1))
    q = torch.cat(outs)
    return torch.quantile(q, 0.99, dim=1).cpu().numpy(), [g for _b, g in tg]


def score_square(model, dev, rgb) -> float:
    """A · 现网口径：正方形压缩 + score_from_map。"""
    return float(score_from_map(_forward_map(model, dev, rgb.resize((INPUT_SIZE, INPUT_SIZE), Image.BILINEAR))))


def score_letterbox(model, dev, rgb) -> float:
    """B · 保比例缩放 + padding。"""
    w, h = rgb.size
    s = INPUT_SIZE / max(w, h)
    nw, nh = max(1, round(w * s)), max(1, round(h * s))
    canvas = Image.new("RGB", (INPUT_SIZE, INPUT_SIZE), (255, 255, 255))
    canvas.paste(rgb.resize((nw, nh), Image.BILINEAR), ((INPUT_SIZE - nw) // 2, (INPUT_SIZE - nh) // 2))
    return float(score_from_map(_forward_map(model, dev, canvas)))


def score_tiling(model, dev, rgb) -> float:
    """C · 沿长边切方形块，逐块推理后拼回原尺寸再聚合。"""
    w, h = rgb.size
    side = min(w, h)
    n = max(1, int(round(max(w, h) / side)))
    canvas = np.zeros((h, w), dtype=np.float32)
    step = (h if h >= w else w) / n
    for i in range(n):
        if h >= w:
            box = (0, int(round(i * step)), w, int(round((i + 1) * step)))
        else:
            box = (int(round(i * step)), 0, int(round((i + 1) * step)), h)
        crop = rgb.crop(box)
        pr = _forward_map(model, dev, crop.resize((INPUT_SIZE, INPUT_SIZE), Image.BILINEAR))
        x0, y0, x1, y1 = box
        up = np.asarray(Image.fromarray((pr * 255).astype(np.uint8)).resize((x1 - x0, y1 - y0), Image.BILINEAR),
                        dtype=np.float32) / 255.0
        canvas[y0:y1, x0:x1] = up
    return float(score_from_map(canvas))


def gate_score(tails: np.ndarray, grid: list, T: float, K: int) -> float:
    """块级 + 连通门控（与 ui_unet 同规则）。"""
    hit = tails >= T
    cells = {g for g, hh in zip(grid, hit) if hh}
    conn = _connected_count(cells) if cells else 0
    if not (hit.sum() >= K and conn >= K):
        return 0.0
    return float(tails[hit].max()) * 100.0


def auc(pos: list[float], neg: list[float]) -> float:
    """Mann-Whitney AUC（pos=篡改，neg=未篡改）。0.5=不可分，1.0=完美。"""
    tot = correct = 0
    for y in pos:
        for x in neg:
            tot += 1
            correct += 1.0 if y > x else (0.5 if y == x else 0.0)
    return correct / tot if tot else float("nan")


def _stats(scores: list[float]) -> str:
    a = np.array(scores, dtype=np.float32)
    return "%.1f/%.1f/%d" % (a.mean(), a.max(), int((a >= 45).sum()))


def main() -> int:
    model = P.load_model()
    dev = P._MODEL_CACHE.get("device", "cpu")
    unmod, tamp = collect(UNMOD_DIR), collect(TAMP_DIR)
    print("device=%s | 权重=%s" % (dev, P.get_weight_path()))
    print("样本：未篡改 %d | 篡改 %d（均按 ≤16MP 过滤）" % (len(unmod), len(tamp)))
    if not unmod or not tamp:
        print("样本为空 —— 请检查 DOC_UNMOD_DIR / DOC_TAMP_DIR"); return 1

    rows = {"unmod": [], "tamp": []}
    for tag, files in (("unmod", unmod), ("tamp", tamp)):
        for p in files:
            with Image.open(p) as im:
                rgb = im.convert("RGB")
                tl, grid = _tile_tails(model, dev, rgb)
                rows[tag].append({
                    "square": score_square(model, dev, rgb),
                    "letterbox": score_letterbox(model, dev, rgb),
                    "tiling": score_tiling(model, dev, rgb),
                    "tails": tl, "grid": grid,
                })

    print()
    print("=== E0-a 预处理（deep 口径；final ≈ 0.7×deep）===")
    print("%-12s %-16s %-16s %s" % ("模式", "未篡改", "篡改", "间距"))
    for key, name in (("square", "A 正方形压缩"), ("letterbox", "B letterbox"), ("tiling", "C tiling")):
        u = [d[key] for d in rows["unmod"]]
        t = [d[key] for d in rows["tamp"]]
        print("%-12s %-16s %-16s %+.1f" % (name, _stats(u), _stats(t), np.mean(t) - np.mean(u)))

    print()
    print("=== E0-b 聚合口径（final 口径 = 0.7×deep）===")
    print("%-22s %-16s %-16s %s" % ("聚合", "未篡改", "篡改", "间距"))
    u0 = [d["square"] * FUSE for d in rows["unmod"]]
    t0 = [d["square"] * FUSE for d in rows["tamp"]]
    print("%-22s %-16s %-16s %+.1f" % ("score_from_map（现网）", _stats(u0), _stats(t0), np.mean(t0) - np.mean(u0)))
    for T in (0.5, 0.7, 0.9, 0.95, 0.99):
        for K in (2, 3):
            u = [gate_score(d["tails"], d["grid"], T, K) * FUSE for d in rows["unmod"]]
            t = [gate_score(d["tails"], d["grid"], T, K) * FUSE for d in rows["tamp"]]
            print("%-22s %-16s %-16s %+.1f" % ("块级连通 T=%.2f K=%d" % (T, K), _stats(u), _stats(t),
                                              np.mean(t) - np.mean(u)))

    print()
    print("=== 客观可分性（deep 口径）===")
    u = [d["square"] for d in rows["unmod"]]
    t = [d["square"] for d in rows["tamp"]]
    print("未篡改 n=%d mean=%.1f | 篡改 n=%d mean=%.1f" % (len(u), np.mean(u), len(t), np.mean(t)))
    print("★ AUC = %.3f（目标 ≥0.90）" % auc(t, u))

    print()
    print("=== 达标换算（final 口径 → deep）===")
    print("干净集均分 ≤15 ⇒ deep ≤ %.1f｜单张 ≤25 ⇒ deep ≤ %.1f｜篡改 ≥45 ⇒ deep ≥ %.1f"
          % (15 / FUSE, 25 / FUSE, 45 / FUSE))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
