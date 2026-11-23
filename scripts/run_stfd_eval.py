# -*- coding: utf-8 -*-
"""STFD 数据集评测 ui_unet 内核（检出率 / 误报率 / 像素级 IoU）。

用法：
  .venv-gpu12\\Scripts\\python.exe scripts\\run_stfd_eval.py
输出：
  控制台汇总 + outputs/stfd_eval_report.json
"""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

STFD = _ROOT / "data" / "STFD" / "extracted" / "STFD_ICASSP2023"
TYPES = ["1_Copy-move", "2_Splicing", "3_Removal", "4_Insertion", "5_Replacement"]
PER_TYPE = 20  # 每类抽样数
SEED = 42

# 标注过的干净图（防误报对照）
CLEAN = [
    _ROOT / "tests" / "fixtures" / "negative" / "chat_ui.png",      # UI 域内
    _ROOT / "tests" / "fixtures" / "negative" / "textpage.png",     # 文档
    _ROOT / "tests" / "fixtures" / "negative" / "receipt.png",      # 票据
    _ROOT / "data" / "GRIP_CMFD",                                   # 目录，下面取 original
    _ROOT / "data" / "dataset_samples" / "AutoSplice_原图_43712.jpg",
    _ROOT / "data" / "dataset_samples" / "GRIP_原图_C01_013.png",
]


def collect_samples(dataset: str) -> list[dict]:
    random.seed(SEED)
    samples = []
    if dataset == "columbia":
        splc = _ROOT / "data" / "Columbia" / "extracted" / "4cam_splc" / "4cam_splc"
        mask_dir = splc / "edgemask"
        imgs = sorted(p for p in splc.iterdir()
                      if p.suffix.lower() == ".tif"
                      and (mask_dir / (p.stem + "_edgemask.jpg")).is_file())
        pick = random.sample(imgs, min(PER_TYPE, len(imgs)))
        for p in pick:
            samples.append({"type": "columbia_splc", "img": p,
                            "mask": mask_dir / (p.stem + "_edgemask.jpg"), "label": 1})
        return samples

    if dataset == "grip":
        base_dir = _ROOT / "data" / "GRIP_CMFD" / "extracted" / "CMFDdb_grip"
        forged = sorted(p for p in (base_dir / "forged_images").iterdir()
                        if p.suffix.lower() == ".png" and p.stem.startswith("TP_")
                        and (p.parent / (p.stem.replace("_copy", "_gt") + ".png")).is_file())
        pick = random.sample(forged, min(PER_TYPE, len(forged)))
        for p in pick:
            samples.append({"type": "grip_copymove", "img": p,
                            "mask": p.parent / (p.stem.replace("_copy", "_gt") + ".png"), "label": 1})
        return samples

    if dataset == "autosplice":
        base_dir = _ROOT / "data" / "AutoSplice" / "extracted" / "AutoSplice"
        mask_dir = base_dir / "Mask"
        forged = sorted(p for p in (base_dir / "Forged_JPEG90").iterdir()
                        if p.suffix.lower() == ".jpg" and "_" in p.stem
                        and (mask_dir / (p.stem.split("_")[0] + "_mask.png")).is_file())
        pick = random.sample(forged, min(PER_TYPE, len(forged)))
        for p in pick:
            samples.append({"type": "autosplice_jpeg90", "img": p,
                            "mask": mask_dir / (p.stem.split("_")[0] + "_mask.png"), "label": 1})
        return samples

    for t in TYPES:
        tamper_dir = STFD / t / "tamper"
        mask_dir = STFD / t / "masks"
        imgs = sorted(p for p in tamper_dir.iterdir()
                      if p.suffix.lower() in (".png", ".jpg", ".jpeg")
                      and (mask_dir / p.name).is_file())
        if not imgs:
            continue
        pick = random.sample(imgs, min(PER_TYPE, len(imgs)))
        for p in pick:
            samples.append({"type": t, "img": p, "mask": mask_dir / p.name, "label": 1})
    return samples


def collect_clean(dataset: str) -> list[dict]:
    if dataset == "columbia":
        random.seed(SEED + 1)
        auth = _ROOT / "data" / "Columbia" / "extracted" / "4cam_auth" / "4cam_auth"
        imgs = sorted(p for p in auth.iterdir() if p.suffix.lower() == ".tif")
        pick = random.sample(imgs, min(PER_TYPE // 2, len(imgs)))
        return [{"type": "columbia_auth", "img": p, "mask": None, "label": 0} for p in pick]

    if dataset == "grip":
        random.seed(SEED + 1)
        imgs = sorted((_ROOT / "data" / "GRIP_CMFD" / "extracted" / "CMFDdb_grip" / "images").glob("IMG_*_trim.png"))
        pick = random.sample(imgs, min(PER_TYPE // 2, len(imgs)))
        return [{"type": "grip_original", "img": p, "mask": None, "label": 0} for p in pick]

    if dataset == "autosplice":
        random.seed(SEED + 1)
        imgs = sorted((_ROOT / "data" / "AutoSplice" / "extracted" / "AutoSplice" / "Authentic").glob("*.jpg"))
        pick = random.sample(imgs, min(PER_TYPE // 2, len(imgs)))
        return [{"type": "autosplice_auth", "img": p, "mask": None, "label": 0} for p in pick]

    items = []
    for c in CLEAN:
        if c.is_dir():
            # GRIP_CMFD 结构：cases/c01_xxx/original.jpg
            for sub in c.iterdir():
                for o in sub.rglob("original*"):
                    if o.suffix.lower() in (".png", ".jpg", ".jpeg"):
                        items.append(o)
                        break
                else:
                    continue
                break
        elif c.is_file():
            items.append(c)
    return [{"type": "clean", "img": p, "mask": None, "label": 0} for p in items]


def iou(pred: np.ndarray, gt: np.ndarray) -> float:
    p = (pred > 127)
    g = (gt > 127)
    inter = np.logical_and(p, g).sum()
    union = np.logical_or(p, g).sum()
    if union == 0:
        return 0.0
    return float(inter) / float(union)


def main() -> None:
    from forensics.kernels import base

    kernel_name = sys.argv[1] if len(sys.argv) > 1 else "ui_unet"
    dataset = sys.argv[2] if len(sys.argv) > 2 else "stfd"
    kernel = base.get_provider(kernel_name)
    if kernel is None:
        print(f"[ERROR] 未知内核 {kernel_name}")
        sys.exit(1)
    if not kernel.available():
        print(f"[ERROR] {kernel_name} 不可用")
        sys.exit(1)

    samples = collect_samples(dataset)
    cleans = collect_clean(dataset)
    print(f"篡改样本 {len(samples)} 张 / 干净样本 {len(cleans)} 张")

    per_type: dict[str, dict] = {}
    ious: list[float] = []
    t0 = time.time()

    for i, s in enumerate(samples):
        r = kernel.analyze(str(s["img"]))
        score = r.get("score")
        detected = r["status"] == "ok" and score and score > 0
        iou_val = None
        if r["status"] == "ok" and r.get("mask_path") and s["mask"]:
            with Image.open(r["mask_path"]) as im:
                pm = np.asarray(im.convert("L"))
            with Image.open(s["mask"]) as im:
                gm = np.asarray(im.convert("L"))
            if pm.shape != gm.shape:
                gm = np.asarray(Image.fromarray(gm).resize((pm.shape[1], pm.shape[0])))
            iou_val = iou(pm, gm)
            ious.append(iou_val)
        st = per_type.setdefault(s["type"], {"n": 0, "detected": 0, "iou_sum": 0.0, "iou_n": 0})
        st["n"] += 1
        st["detected"] += int(detected)
        if iou_val is not None:
            st["iou_sum"] += iou_val
            st["iou_n"] += 1
        if (i + 1) % 20 == 0:
            print(f"  篡改 {i+1}/{len(samples)}  耗时 {time.time()-t0:.0f}s")

    fp = 0
    for c in cleans:
        r = kernel.analyze(str(c["img"]))
        score = r.get("score") or 0
        if r["status"] == "ok" and score > 0:
            fp += 1
            print(f"  [误报] {c['img'].name}  score={score}")

    total = len(samples)
    det = sum(v["detected"] for v in per_type.values())
    report = {
        "kernel": kernel_name,
        "dataset": dataset,
        "n_tampered": total,
        "n_clean": len(cleans),
        "recall_overall": round(det / total, 4) if total else 0,
        "fpr_clean": round(fp / len(cleans), 4) if cleans else 0,
        "iou_mean": round(float(np.mean(ious)), 4) if ious else None,
        "iou_median": round(float(np.median(ious)), 4) if ious else None,
        "per_type": {
            k: {"n": v["n"],
                "recall": round(v["detected"] / v["n"], 4) if v["n"] else 0,
                "iou_mean": round(v["iou_sum"] / v["iou_n"], 4) if v["iou_n"] else None}
            for k, v in per_type.items()
        },
        "elapsed_s": round(time.time() - t0, 1),
    }
    out = _ROOT / "outputs" / f"stfd_eval_{dataset}_{kernel_name}_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n===== 汇总 =====")
    print(f"检出率(篡改): {report['recall_overall']*100:.1f}%  ({det}/{total})")
    print(f"误报率(干净): {report['fpr_clean']*100:.1f}%  ({fp}/{len(cleans)})")
    if ious:
        print(f"像素级 IoU: 均值 {report['iou_mean']:.4f} / 中位 {report['iou_median']:.4f}")
    print("按类型:")
    for k, v in report["per_type"].items():
        print(f"  {k:14s} 检出 {v['recall']*100:5.1f}%  IoU {v['iou_mean']}")
    print(f"报告: {out}")


if __name__ == "__main__":
    main()
