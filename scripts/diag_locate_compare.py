# -*- coding: utf-8 -*-
"""A · 定位诊断：两个定位源与真实改动区的重合度

背景
----
#183 之后，UI 域真实改图的 final 来自传统分（deep 恒 0），
但报告里的热力图/掩膜来自深度通道。两者可能根本不是一回事。
#159 记录：掩膜覆盖改动区 0.12%、精度 1.69%。

要回答的问题
------------
① 深度掩膜能不能指向改动区？（现状）
② 传统通道自己的 heatmap 能不能指向改动区？（未测过）
   用两个指标：局部 SNR（区内均值 / 区外均值）与 IoU。
   SNR ≈ 1 说明就算分数涨了，位置信息也没有。

边界：只读跑分，不改代码、不改判据。
"""
from __future__ import annotations

import json
import os
import sys

import cv2
import numpy as np

REPO = r"F:\项目测试\clone\VeriLens-Forensics"
if REPO not in sys.path:
    sys.path.insert(0, REPO)
os.environ["UI_UNET_WEIGHT_PATH"] = r"F:\项目测试\VeriLens运行版\weights\ui_unet.pt"

import argparse
_ap = argparse.ArgumentParser()
_ap.add_argument("--data", required=True, help="素材目录（含 before_source / after_tampered / clean_control）")
_ap.add_argument("--out", default="outputs")
_args = _ap.parse_args()
D = _args.data
OUT = _args.out
os.makedirs(OUT, exist_ok=True)

from app.services import analysis as ana  # noqa: E402
from forensics.traditional import run_traditional  # noqa: E402


def read_bgr(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


def read_gray(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def gt_mask(a, b, thr=12, min_area=200):
    if a.shape != b.shape:
        b = cv2.resize(b, (a.shape[1], a.shape[0]))
    d = np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2)
    m = (d > thr).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    out = np.zeros_like(m)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= min_area:
            out[lab == i] = 1
    return out.astype(bool)


def iou(pred, gt):
    pred = pred.astype(bool)
    gt = gt.astype(bool)
    if not pred.any() or not gt.any():
        return 0.0, 0.0, 0.0
    inter = (pred & gt).sum()
    return inter / max(1, (pred | gt).sum()), inter / max(1, gt.sum()), inter / max(1, pred.sum())


def norm(h):
    h = h.astype(np.float32)
    return h / 255.0 if h.max() > 1.0 else h


def snr(heat, gt):
    h = norm(heat)
    inside = float(h[gt].mean()) if gt.any() else 0.0
    outside = float(h[~gt].mean()) if (~gt).any() else 0.0
    return (inside / outside if outside > 1e-9 else 0.0), inside, outside


def topk_mask(h, pct):
    h = norm(h)
    return h >= np.percentile(h, 100 - pct)


def imgs(d):
    p = os.path.join(D, d)
    return sorted(f for f in os.listdir(p) if f.lower().endswith((".jpg", ".jpeg", ".png")))


def main():
    print("=" * 96)
    print("A · 定位诊断（12 对真实改图）")
    print("=" * 96)

    rows = []
    ana.run_analysis(os.path.join(D, "clean_control", imgs("clean_control")[0]), kernel="ui_unet")

    for i, fa in enumerate(imgs("after_tampered"), 1):
        stem = os.path.splitext(fa)[0].replace("_改", "")
        fb = stem + os.path.splitext(fa)[1]
        pa = os.path.join(D, "after_tampered", fa)
        pb = os.path.join(D, "before_source", fb)

        gt = gt_mask(read_bgr(pa), read_bgr(pb))

        r = ana.run_analysis(pa, kernel="ui_unet")
        fin = r.get("final") or {}
        mp = (r.get("deep") or {}).get("mask_path")
        dmask = np.zeros(gt.shape, bool)
        if mp and os.path.isfile(mp):
            m = read_gray(mp)
            if m is not None:
                if m.shape != gt.shape:
                    m = cv2.resize(m, (gt.shape[1], gt.shape[0]), interpolation=cv2.INTER_NEAREST)
                dmask = m > 127
        d_iou, d_cov, d_prec = iou(dmask, gt)

        trad = run_traditional(pa)
        heat = trad.get("heatmap")
        if heat is None:
            t_snr = t_in = t_out = 0.0
            t_iou50 = t_iou1 = 0.0
        else:
            if heat.shape != gt.shape:
                heat = cv2.resize(heat, (gt.shape[1], gt.shape[0]))
            t_snr, t_in, t_out = snr(heat, gt)
            t_iou50 = iou(norm(heat) >= 0.5, gt)[0]
            t_iou1 = iou(topk_mask(heat, 1.0), gt)[0]

        rows.append({"idx": i, "file": fb, "final": float(fin.get("score") or 0),
                     "trad_score": float(trad.get("score") or 0),
                     "gt_pct": float(gt.sum()) / gt.size * 100,
                     "deep_area_pct": float(dmask.sum()) / gt.size * 100,
                     "deep_iou": d_iou, "deep_cov": d_cov, "deep_prec": d_prec,
                     "trad_snr": t_snr, "trad_in": t_in, "trad_out": t_out,
                     "trad_iou_at50": t_iou50, "trad_iou_top1": t_iou1})

        print("%2d %-22s final %5.1f  GT %5.2f%%" % (i, fb[:22], rows[-1]["final"], rows[-1]["gt_pct"]))
        print("     深度掩膜 面积 %5.2f%%  IoU %.4f  覆盖 %.4f  精度 %.4f"
              % (rows[-1]["deep_area_pct"], d_iou, d_cov, d_prec))
        print("     传统热图 区内 %.3f / 区外 %.3f → SNR %5.2f ｜ IoU@0.5 %.4f ｜ IoU@top1%% %.4f"
              % (t_in, t_out, t_snr, t_iou50, t_iou1))

    print()
    print("=" * 96)
    print("%-26s %12s %12s" % ("12 张均值", "深度掩膜", "传统热图"))
    print("-" * 96)
    print("%-26s %12.4f %12.4f" % ("IoU vs GT", np.mean([x["deep_iou"] for x in rows]),
                                   np.mean([x["trad_iou_at50"] for x in rows])))
    print("%-26s %12.4f %12s" % ("GT 覆盖率（召回）", np.mean([x["deep_cov"] for x in rows]), "—"))
    print("%-26s %12.4f %12s" % ("精度", np.mean([x["deep_prec"] for x in rows]), "—"))
    print("%-26s %12s %12.2f" % ("区内/区外 SNR", "—", np.mean([x["trad_snr"] for x in rows])))
    print()
    print("深度掩膜面积均值 %.2f%% ｜ 真实改动区均值 %.2f%%"
          % (np.mean([x["deep_area_pct"] for x in rows]), np.mean([x["gt_pct"] for x in rows])))
    print("传统热图 SNR：最小 %.2f 最大 %.2f ｜ SNR>2 的 %d/12 张"
          % (min(x["trad_snr"] for x in rows), max(x["trad_snr"] for x in rows),
             sum(1 for x in rows if x["trad_snr"] > 2)))

    with open(os.path.join(OUT, "locate_compare.json"), "w", encoding="utf-8") as f:
        json.dump({"meta": {"gt_thr": 12, "gt_min_area": 200}, "rows": rows}, f, ensure_ascii=False, indent=1)
    print("\n明细:", os.path.join(OUT, "locate_compare.json"))


main()
