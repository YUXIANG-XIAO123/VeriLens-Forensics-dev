# -*- coding: utf-8 -*-
"""基线对照（Issue #157）

用途：在同一数据、同一协议下，把「文献经典基线」「本项目传统引擎」「本项目融合」放到一张表里，
      给「我们的方法效果如何」一个参照系。

⚠️ 评分口径（先定死，不在评测集上调参）：
    · ELA   ：JPEG q90 重存 → 与原始像素求绝对差 → 灰度 → 取 p99.5 → score = min(100, p99.5 / 20.0 * 100)
    · NOISE ：灰度 - 5×5 中值滤波 = 残差 → 16×16 块标准差 → 取 p99 → score = min(100, p99 / 8.0 * 100)
    · TRAD  ：forensics.traditional.run_traditional(path)["score"]（项目既有，未调参）
    · FUSE  ：forensics.fusion.fuse(deep, trad) 的 final（项目生产口径，需 GPU）

    三个归一化常数（20.0 / 8.0 / p 分位）为**先验设定**，未在评测集上搜索。
    文档里报两个阈值点：固定 45（项目判据线）、以及各方法在验证集外的最优阈值（仅作参考）。

用法：
    python scripts/baseline_compare.py --dataset columbia --data-root <root> --out <json>
    python scripts/baseline_compare.py --dataset grip --data-root <root> --out <json> --with-fuse
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
from typing import Callable

import numpy as np

# 让 `forensics` / `app` 可导入（本脚本在 scripts/ 下，仓库根在其父目录）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# --------------------------------------------------------------------- 评分基线


def score_ela(path: str, quality: int = 90, norm: float = 20.0) -> float:
    """Error Level Analysis：重存为 JPEG 后的像素差。"""
    from PIL import Image

    with Image.open(path) as im:
        rgb = im.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=quality)
        buf.seek(0)
        re = Image.open(buf).convert("RGB")
        a = np.asarray(rgb, dtype=np.int16)
        b = np.asarray(re, dtype=np.int16)
    diff = np.abs(a - b).mean(axis=2)          # 逐像素通道平均绝对差
    p = float(np.percentile(diff, 99.5))
    return float(min(100.0, p / norm * 100.0))


def score_noise(path: str, block: int = 16, norm: float = 8.0) -> float:
    """噪声一致性：中值滤波残差的局部分块标准差（高分位）。"""
    import cv2

    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return 0.0
    med = cv2.medianBlur(img, 5)
    resid = img.astype(np.float32) - med.astype(np.float32)
    h, w = resid.shape
    stds = []
    for y in range(0, h - block + 1, block):
        for x in range(0, w - block + 1, block):
            stds.append(float(resid[y:y + block, x:x + block].std()))
    if not stds:
        return 0.0
    p = float(np.percentile(np.asarray(stds), 99))
    return float(min(100.0, p / norm * 100.0))


def score_traditional(path: str) -> float:
    from forensics.traditional import run_traditional

    r = run_traditional(path)
    s = (r or {}).get("score")
    return float(s) if s is not None else 0.0


def make_score_fuse():
    """返回一个 lazy 的融合评分函数（首次调用时才加载模型）。"""
    state = {}

    def _f(path: str) -> float:
        if "fuse" not in state:
            from forensics.fusion import fuse
            from app.services.analysis import run_deep

            state["fuse"] = fuse
            state["run_deep"] = run_deep
        deep = state["run_deep"](path)
        trad = run_traditional_cached(path)
        out = state["fuse"](deep, trad)
        s = out.get("score")
        return float(s) if s is not None else 0.0

    return _f


_trad_cache: dict[str, dict] = {}


def run_traditional_cached(path: str) -> dict:
    if path not in _trad_cache:
        from forensics.traditional import run_traditional

        _trad_cache[path] = run_traditional(path) or {}
    return _trad_cache[path]


# --------------------------------------------------------------------- 指标


def metrics(labels: np.ndarray, scores: np.ndarray, thr: float) -> dict:
    pred = (scores >= thr).astype(int)
    tp = int(((pred == 1) & (labels == 1)).sum())
    tn = int(((pred == 0) & (labels == 0)).sum())
    fp = int(((pred == 1) & (labels == 0)).sum())
    fn = int(((pred == 0) & (labels == 1)).sum())
    n = len(labels)
    tpr = tp / (tp + fn) if (tp + fn) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    acc = (tp + tn) / n if n else 0.0
    return {"acc": acc, "tpr": tpr, "fpr": fpr, "tp": tp, "tn": tn, "fp": fp, "fn": fn, "n": n}


def auc(labels: np.ndarray, scores: np.ndarray) -> float:
    """AUC（Mann-Whitney U，含并列处理）。"""
    pos = scores[labels == 1]
    neg = scores[labels == 0]
    if len(pos) == 0 or len(neg) == 0:
        return float("nan")
    order = np.argsort(np.concatenate([pos, neg]), kind="mergesort")
    ranks = np.empty(len(order), dtype=np.float64)
    ranks[order] = np.arange(1, len(order) + 1, dtype=np.float64)
    # 并列取平均秩
    allv = np.concatenate([pos, neg])
    _, inv, cnt = np.unique(allv, return_inverse=True, return_counts=True)
    sum_ranks = np.zeros(len(cnt))
    np.add.at(sum_ranks, inv, ranks)
    avg = sum_ranks / cnt
    ranks = avg[inv]
    r_pos = ranks[:len(pos)].sum()
    return float((r_pos - len(pos) * (len(pos) + 1) / 2.0) / (len(pos) * len(neg)))


def best_threshold(labels: np.ndarray, scores: np.ndarray) -> tuple[float, float]:
    """在给定分数上扫一遍，返回使准确率最高的阈值（仅作参考，不用于生产判据）。"""
    cands = np.unique(np.round(np.concatenate([scores, [0.0, 100.0]]), 2))
    best_t, best_a = 45.0, -1.0
    for t in cands:
        a = metrics(labels, scores, float(t))["acc"]
        if a > best_a:
            best_t, best_a = float(t), a
    return best_t, best_a


# --------------------------------------------------------------------- 主流程


def load_manifest(dataset: str) -> list[dict]:
    mf = os.path.join(os.path.dirname(__file__), "eval_manifests",
                      "daily_image_%s_20261010.json" % dataset)
    data = json.load(open(mf, encoding="utf-8"))
    return data if isinstance(data, list) else (data.get("files") or data.get("items") or [])


METHODS: dict[str, Callable[[str], float]] = {
    "ela": score_ela,
    "noise": score_noise,
    "traditional": score_traditional,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True, choices=["columbia", "grip", "autosplice"])
    ap.add_argument("--data-root", required=True, help="含 data/ 的根目录")
    ap.add_argument("--out", required=True)
    ap.add_argument("--methods", default="ela,noise,traditional")
    ap.add_argument("--with-fuse", action="store_true", help="加入本项目融合（需 GPU，慢）")
    ap.add_argument("--limit", type=int, default=0, help="每类最多几张（0=全部）")
    args = ap.parse_args()

    items = load_manifest(args.dataset)
    if args.limit:
        pos = [x for x in items if x["label"] == 1][: args.limit]
        neg = [x for x in items if x["label"] == 0][: args.limit]
        items = pos + neg
    print("[%s] 样本 %d 张（正 %d / 负 %d）"
          % (args.dataset, len(items), sum(1 for x in items if x["label"] == 1),
             sum(1 for x in items if x["label"] == 0)))

    names = [m.strip() for m in args.methods.split(",") if m.strip()]
    funcs = dict(METHODS)
    if args.with_fuse:
        funcs["fuse"] = make_score_fuse()
        names.append("fuse")

    labels = np.asarray([x["label"] for x in items], dtype=int)
    result = {"dataset": args.dataset, "n": len(items), "methods": {}}

    for name in names:
        fn = funcs[name]
        scores = []
        for i, it in enumerate(items, 1):
            p = os.path.join(args.data_root, "data", it["path"].replace("data/", "", 1).replace("/", os.sep))
            try:
                scores.append(fn(p))
            except Exception as e:  # 单张失败不中断
                print("   ⚠️ %s 失败(%s): %s" % (name, it["id"], str(e)[:60]))
                scores.append(0.0)
            if i % 20 == 0:
                print("   %-12s %d/%d" % (name, i, len(items)))
        arr = np.asarray(scores, dtype=float)
        m45 = metrics(labels, arr, 45.0)
        bt, ba = best_threshold(labels, arr)
        a = auc(labels, arr)
        result["methods"][name] = {
            "score_mean_pos": float(arr[labels == 1].mean()) if (labels == 1).any() else None,
            "score_mean_neg": float(arr[labels == 0].mean()) if (labels == 0).any() else None,
            "auc": a,
            "at_thr45": m45,
            "best_thr": bt,
            "best_acc": ba,
            "scores": [round(float(x), 2) for x in arr],
        }
        print("   → %-12s AUC=%.3f ｜ @45 acc=%.1f%% tpr=%.1f%% fpr=%.1f%% ｜ best=%.1f@%.1f"
              % (name, a, m45["acc"] * 100, m45["tpr"] * 100, m45["fpr"] * 100, ba * 100, bt))

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    json.dump(result, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print()
    print("已写出:", args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
