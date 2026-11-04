"""STFD 全域评测：深度内核与传统内核同口径全量跑分。

用途
----
把 STFD 全量（默认 3932 张篡改图 + 外部干净集）逐张跑一遍，为「深度 vs 传统」
的通道对照提供全域数据，替代只跑 120 张固定测试集的抽样口径。

口径
----
- 深度分：`get_provider("ui_unet").analyze()` 的 `score`；同时记录 `tiles_hit` /
  `max_connected` / `tail_max`，并在有 GT 掩膜时记录掩膜 IoU。
- 传统分：`get_provider("traditional").analyze()` 的 `score`。
- 两者都是 provider 原始分（非 `final` 分档），可直接并列比较。

用法
----
    # 深度（含掩膜 IoU）
    python scripts/eval_stfd_full.py --kernel deep \\
        --data data_STFD/extracted/STFD_ICASSP2023 \\
        --clean 109=clean/#109采集60 --clean 测试=clean/测试图片45 \\
        --report outputs/stfd_full_deep.jsonl

    # 传统（纯 CPU，不占显卡）
    python scripts/eval_stfd_full.py --kernel traditional \\
        --data data_STFD/extracted/STFD_ICASSP2023 --report outputs/stfd_full_trad.jsonl

    # 两者一起
    python scripts/eval_stfd_full.py --kernel both --data ... --report outputs/stfd_full.jsonl

输出
----
JSONL，每行一张图：
    tamper: {"kernel","kind","cat","img","score","tiles_hit","max_connected","tail_max","mask_iou","gt_frac"}
    clean:  {"kernel","kind","cat","img","score","tiles_hit","max_connected","tail_max"}

样本与权重不入库（.gitignore），路径由命令行给出。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

CLASSES = ["1_Copy-move", "2_Splicing", "3_Removal", "4_Insertion", "5_Replacement"]


def _load_gray(path):
    import cv2
    return cv2.imread(path, cv2.IMREAD_GRAYSCALE)


def _iou(gt, pred):
    import cv2
    gt = (gt > 0).astype("uint8")
    pred = (pred > 0).astype("uint8")
    if gt.shape != pred.shape:
        pred = cv2.resize(pred, (gt.shape[1], gt.shape[0]), interpolation=cv2.INTER_NEAREST)
    inter = int((gt & pred).sum())
    union = int((gt | pred).sum())
    return (float(inter) / float(union)) if union > 0 else None


def _run_kernel(name, args):
    from forensics.kernels import get_provider

    provider = get_provider(name)
    n_tamper = n_clean = n_err = 0
    t0 = time.time()
    out = open(args.report, "w", encoding="utf-8")

    try:
        for cat in CLASSES:
            tamper_dir = os.path.join(args.data, cat, "tamper")
            masks_dir = os.path.join(args.data, cat, "masks")
            if not os.path.isdir(tamper_dir):
                continue
            for img in sorted(glob.glob(os.path.join(tamper_dir, "*.png"))):
                name_only = os.path.basename(img)
                try:
                    r = provider.analyze(img)
                    meta = r.get("meta") or {}
                    rec = {
                        "kernel": name, "kind": "tamper", "cat": cat, "img": name_only,
                        "score": r.get("score"),
                        "tiles_hit": meta.get("tiles_hit"),
                        "max_connected": meta.get("max_connected"),
                        "tail_max": meta.get("tail_max"),
                    }
                    gt_path = os.path.join(masks_dir, name_only)
                    if args.iou and os.path.exists(gt_path):
                        gt = _load_gray(gt_path)
                        mp = r.get("mask_path")
                        pred = _load_gray(mp) if (mp and os.path.exists(mp)) else None
                        rec["mask_iou"] = _iou(gt, pred) if pred is not None else None
                        rec["gt_frac"] = round(float((gt > 0).mean()), 6)
                    out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    n_tamper += 1
                except Exception as exc:  # 单张失败不中断全量
                    n_err += 1
                    out.write(json.dumps({"kernel": name, "kind": "tamper", "cat": cat,
                                          "img": name_only, "error": str(exc)[:80]},
                                         ensure_ascii=False) + "\n")
                if n_tamper % 400 == 0 and n_tamper:
                    print("[%s] tamper=%d err=%d %.0fs" % (name, n_tamper, n_err, time.time() - t0), flush=True)

        for spec in args.clean:
            tag, _, subdir = spec.partition("=")
            root = subdir or tag
            if not os.path.isdir(root):
                continue
            for img in sorted(glob.glob(os.path.join(root, "*.*"))):
                try:
                    r = provider.analyze(img)
                    meta = r.get("meta") or {}
                    out.write(json.dumps({
                        "kernel": name, "kind": "clean", "cat": "clean/" + tag,
                        "img": os.path.basename(img), "score": r.get("score"),
                        "tiles_hit": meta.get("tiles_hit"),
                        "max_connected": meta.get("max_connected"),
                        "tail_max": meta.get("tail_max"),
                    }, ensure_ascii=False) + "\n")
                    n_clean += 1
                except Exception:
                    n_err += 1
    finally:
        out.close()

    print("[%s] DONE tamper=%d clean=%d err=%d %.0fs" % (
        name, n_tamper, n_clean, n_err, time.time() - t0), flush=True)


def main():
    ap = argparse.ArgumentParser(description="STFD 全域评测（深度 / 传统同口径）")
    ap.add_argument("--kernel", choices=["deep", "traditional", "both"], default="deep")
    ap.add_argument("--data", default="data_STFD/extracted/STFD_ICASSP2023",
                    help="STFD 根目录（含 5 个类目录，每类 tamper/ + masks/）")
    ap.add_argument("--clean", action="append", default=[],
                    help="干净集，格式 标签=目录，可重复")
    ap.add_argument("--report", default="outputs/stfd_full.jsonl", help="输出 JSONL")
    ap.add_argument("--iou", dest="iou", action="store_true", default=True,
                    help="深度内核是否计算掩膜 IoU（默认开）")
    ap.add_argument("--no-iou", dest="iou", action="store_false")
    args = ap.parse_args()

    os.makedirs(os.path.dirname(os.path.abspath(args.report)) or ".", exist_ok=True)
    targets = ["ui_unet"] if args.kernel == "deep" else (
        ["traditional"] if args.kernel == "traditional" else ["ui_unet", "traditional"])

    for name in targets:
        # 单文件模式下，both 时给每个内核单独写一份，避免互相覆盖
        if len(targets) > 1:
            stem, ext = os.path.splitext(args.report)
            args.report = "%s_%s%s" % (stem, name, ext)
        _run_kernel(name, args)


if __name__ == "__main__":
    main()
