"""STFD 固定测试集（120 张）· ui_unet 基线评测（Issue #118）。

固定口径（与 Issue #118 交付说明一致）：
  - 5 类 × 24 张 = 120 张，按文件名排序后**等距抽样**（确定性，无随机种子）
  - 跑**现网链路** `app.services.analysis.run_analysis(kernel="ui_unet")`
    → 生产口径 `final = 0.7 × deep`（D13 域门控）
  - 检出判定：`final >= 45`（不放宽判据线）
  - 掩膜指标：IoU / GT 覆盖率 / 块级区域命中
    GT 取值一律用 `> 0` 读取（STFD 掩膜是 1-bit，0/1；**不得**用 `>127`）

用法：
    .venv-gpu12\\Scripts\\python.exe scripts\\eval_stfd.py
    # 生成/更新清单（含逐文件 SHA256，路径写相对路径）
    .venv-gpu12\\Scripts\\python.exe scripts\\eval_stfd.py --write-manifest

输出：
    控制台分五类表 + outputs/stfd_eval_120.json
    清单：tests/fixtures/manifests/STFD_120.json（--write-manifest）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

TYPES = ["1_Copy-move", "2_Splicing", "3_Removal", "4_Insertion", "5_Replacement"]
DEFAULT_DATA = "data/STFD/extracted/STFD_ICASSP2023"
PER_TYPE = 24                 # 5 × 24 = 120
THRESHOLD = 45.0              # 检出判据线（不放宽）
MANIFEST = "tests/fixtures/manifests/STFD_120.json"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel(path: Path) -> str:
    return str(path.resolve().relative_to(_ROOT)).replace("\\", "/")


def equidistant(items: list[Path], k: int) -> list[Path]:
    """按已排序列表等距取 k 个（与 #118 交付口径一致，确定性）。"""
    if len(items) <= k:
        return list(items)
    idx = np.linspace(0, len(items) - 1, k).round().astype(int)
    return [items[i] for i in sorted(set(idx.tolist()))]


def collect(base: Path) -> list[dict]:
    tasks = []
    for t in TYPES:
        tamper_dir, mask_dir = base / t / "tamper", base / t / "masks"
        imgs = sorted(p for p in tamper_dir.iterdir()
                      if p.suffix.lower() in (".png", ".jpg", ".jpeg")
                      and (mask_dir / p.name).is_file())
        for p in equidistant(imgs, PER_TYPE):
            tasks.append({"type": t, "image": p, "mask": mask_dir / p.name})
    return tasks


def _bin(path: Path) -> np.ndarray:
    """读掩膜：统一用 > 0（兼容 STFD 的 0/1 与仓库的 0/255）。"""
    with Image.open(path) as im:
        return np.asarray(im.convert("L")) > 0


def main() -> int:
    ap = argparse.ArgumentParser(description="STFD 120 张固定测试集 · ui_unet 基线评测")
    ap.add_argument("--data", default=DEFAULT_DATA)
    ap.add_argument("--report", default="outputs/stfd_eval_120.json")
    ap.add_argument("--write-manifest", action="store_true")
    args = ap.parse_args()

    base = _ROOT / args.data
    if not base.is_dir():
        print(f"[ERROR] 数据目录不存在：{base}（STFD 图像不入库，需本地准备）")
        return 2

    tasks = collect(base)
    if len(tasks) != len(TYPES) * PER_TYPE:
        print(f"[ERROR] 样本数不符：{len(tasks)}（期望 {len(TYPES) * PER_TYPE}）")
        return 2
    print(f"STFD 固定测试集：{len(tasks)} 张（5 类 × {PER_TYPE}，等距抽样）")

    from app.services import analysis

    rows: list[dict] = []
    t0 = time.time()
    for i, t in enumerate(tasks, 1):
        r = analysis.run_analysis(str(t["image"]), kernel="ui_unet")
        if "error" in r:
            print(f"  [{i}] {t['type']} {t['image'].name} 跳过：{r['error']}")
            continue
        final = r["final"].get("score")
        deep = (r.get("deep") or {}).get("score")
        trad = (r.get("traditional") or {}).get("score")
        mask_path = (r.get("deep") or {}).get("mask_path")
        iou = cover = None
        if mask_path:
            pred = _bin(Path(mask_path))
            gt = _bin(t["mask"])
            if pred.shape != gt.shape:
                gt = np.asarray(Image.fromarray(gt.astype(np.uint8) * 255).resize(
                    (pred.shape[1], pred.shape[0]))) > 0
            inter = np.logical_and(pred, gt).sum()
            union = np.logical_or(pred, gt).sum()
            gt_n = gt.sum()
            iou = float(inter / union) if union else 0.0
            cover = float(inter / gt_n) if gt_n else 0.0
        rows.append({"type": t["type"], "name": t["image"].name,
                     "final": final, "deep": deep, "trad": trad,
                     "iou": iou, "gt_cover": cover})
        if i % 20 == 0:
            print(f"  {i}/{len(tasks)}  {time.time() - t0:.0f}s", flush=True)

    print("-" * 84)
    print(f"{'类别':<16}{'n':>3}{'均分':>8}{'>=45':>7}{'>=45 比例':>11}"
          f"{'IoU':>8}{'GT覆盖':>9}{'块级命中':>9}")
    per_type: dict[str, dict] = {}
    for t in TYPES:
        sub = [r for r in rows if r["type"] == t]
        if not sub:
            continue
        vals = [float(r["final"] or 0) for r in sub]
        det = sum(1 for v in vals if v >= THRESHOLD)
        ious = [r["iou"] for r in sub if r["iou"] is not None]
        covs = [r["gt_cover"] for r in sub if r["gt_cover"] is not None]
        hits = sum(1 for c in covs if c > 0)
        per_type[t] = {
            "n": len(sub), "mean_final": round(float(np.mean(vals)), 1),
            "detected": det,
            "detected_ratio": round(det / len(sub), 3),
            "iou_mean": round(float(np.mean(ious)), 4) if ious else None,
            "gt_cover_mean": round(float(np.mean(covs)), 3) if covs else None,
            "block_hits": hits,
        }
        v = per_type[t]
        print(f"{t:<16}{v['n']:>3}{v['mean_final']:>8.1f}{v['detected']:>7}"
              f"{v['detected_ratio'] * 100:>10.0f}%{v['iou_mean'] or 0:>8.3f}"
              f"{v['gt_cover_mean'] or 0:>9.3f}{v['block_hits']:>7}/{v['n']}")

    all_vals = [float(r["final"] or 0) for r in rows]
    det_all = sum(1 for v in all_vals if v >= THRESHOLD)
    det25 = sum(1 for v in all_vals if v >= 25)
    report = {
        "dataset": "STFD_120",
        "kernel": "ui_unet",
        "pipeline": "analysis.run_analysis(kernel='ui_unet') → final = 0.7 × deep",
        "n": len(rows),
        "threshold": THRESHOLD,
        "recall_overall": round(det_all / len(rows), 4) if rows else 0,
        "detected": det_all,
        "mean_final": round(float(np.mean(all_vals)), 1) if all_vals else None,
        "detected_at_25": round(det25 / len(rows), 4) if rows else 0,
        "per_type": per_type,
        "elapsed_s": round(time.time() - t0, 1),
        "rows": rows,
    }
    out = _ROOT / args.report
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("-" * 84)
    print(f"总检出（>=45）：{det_all}/{len(rows)} = {report['recall_overall'] * 100:.0f}%"
          f"｜>=25：{det25}/{len(rows)} = {report['detected_at_25'] * 100:.0f}%"
          f"｜均分 {report['mean_final']}")
    print(f"报告：{out}")

    if args.write_manifest:
        mf = []
        for t in tasks:
            mf.append({
                "type": t["type"],
                "image": _rel(t["image"]),
                "image_sha256": _sha256(t["image"]),
                "image_bytes": t["image"].stat().st_size,
                "mask": _rel(t["mask"]),
                "mask_sha256": _sha256(t["mask"]),
                "mask_bytes": t["mask"].stat().st_size,
            })
        dst = _ROOT / MANIFEST
        dst.parent.mkdir(parents=True, exist_ok=True)
        img_bytes = sum(f["image_bytes"] for f in mf)
        mask_bytes = sum(f["mask_bytes"] for f in mf)
        dst.write_text(json.dumps({
            "dataset": "STFD_120",
            "source": "STFD (Screenshot Text Forgery Dataset), Yu et al., ICASSP 2023; HF Zegkim/STFD",
            "license_note": "数据集作者要求不得再分发图像；本仓库只存清单与 SHA256，不存图像",
            "sampling": "每类按文件名排序后 np.linspace 等距取 24 张（确定性，无随机种子）",
            "provenance": (
                "仓库侧按交付说明的抽样口径**重建**，未与 2026-09-26 交付清单逐文件比对。"
                "交付包：242 文件 / 91.8 MB；本清单：240 文件 / "
                f"{round((img_bytes + mask_bytes) / 1e6, 1)} MB（图像 {round(img_bytes / 1e6, 1)} MB"
                f" + 掩膜 {round(mask_bytes / 1e6, 1)} MB）——字节总量不同，"
                "**不能断言为同一批 120 张**，基线数字对比须以此为限"
            ),
            "verification": "unverified（缺 2026-09-26 交付清单原文）",
            "per_type": PER_TYPE,
            "n": len(mf),
            "root": "data/STFD/extracted/STFD_ICASSP2023（本地准备，不入库）",
            "files": mf,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"清单：{dst}（{len(mf)} 条，图像 {img_bytes / 1e6:.1f} MB + 掩膜 {mask_bytes / 1e6:.1f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
