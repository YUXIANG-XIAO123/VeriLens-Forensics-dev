# -*- coding: utf-8 -*-
"""B · 深度内核 4.7% 高误报的根因探查

对象：128 张干净截图里 final>=45 的 6 张（deep 99.5~99.8 → final 70.0）
对照：同批 deep==0 的 6 张干净图

比什么
------
① 图的物理特征：尺寸、长宽比、edge_density
② 深度内核内部：tiles_hit / tiles_total / tail_max（4×4 切块，T=0.95，K=2）
③ 掩膜几何：面积占比、纵向位置分布（上/中/下三段各占多少）、横向跨度
④ 传统三线索均值（ELA / noise / ghost / edge）

想验证的假设：误报来自「长截图里整块都是文字 → 块内响应被文字边缘拉高 → tail99 过线」。
边界：只读，不改代码、不改判据。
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
_ap.add_argument("--report", default="outputs/fp_budget.json",
                 help="eval_clean_fp_budget.py 输出的逐张 JSON")
_ap.add_argument("--out", default="outputs")
_args = _ap.parse_args()
OUT = _args.out
os.makedirs(OUT, exist_ok=True)

from app.services import analysis as ana  # noqa: E402
from forensics.traditional import run_traditional  # noqa: E402

SRC = _args.report


def read_bgr(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


def read_gray(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def edge_density(gray):
    g = cv2.GaussianBlur(gray, (3, 3), 0)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    return float((mag > 60).mean() * 100)


def band_profile(mask):
    """纵向三段（上/中/下）各占掩膜像素的比例"""
    h = mask.shape[0]
    if mask.sum() == 0:
        return 0.0, 0.0, 0.0
    t = mask[: h // 3].sum() / mask.sum() * 100
    m = mask[h // 3: h * 2 // 3].sum() / mask.sum() * 100
    b = mask[h * 2 // 3:].sum() / mask.sum() * 100
    return t, m, b


def probe(row):
    p = row["path"]
    img = read_bgr(p)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]

    r = ana.run_analysis(p, kernel="ui_unet")
    deep = r.get("deep") or {}
    meta = deep.get("meta") or {}
    mp = deep.get("mask_path")
    mask = np.zeros((h, w), bool)
    if mp and os.path.isfile(mp):
        m = read_gray(mp)
        if m is not None:
            if m.shape != (h, w):
                m = cv2.resize(m, (w, h), interpolation=cv2.INTER_NEAREST)
            mask = m > 127

    t, mid, b = band_profile(mask)
    tr = run_traditional(p)
    m_ = tr.get("maps") or {}
    means = {}
    for k in ("ela", "noise", "ghost", "edge"):
        v = m_.get(k)
        means[k] = float(np.asarray(v).mean()) if v is not None else 0.0

    return {
        "file": row["file"], "set": row["set"],
        "w": w, "h": h, "aspect": round(h / w, 2),
        "final": row["final"], "deep": row["deep"], "trad": row["trad"],
        "tiles_hit": meta.get("tiles_hit"), "tiles_total": meta.get("tiles_total"),
        "tail_max": meta.get("tail_max"),
        "mask_pct": round(float(mask.sum()) / mask.size * 100, 3),
        "mask_top": round(t, 1), "mask_mid": round(mid, 1), "mask_bot": round(b, 1),
        "edge_density": round(edge_density(gray), 2),
        "ela": round(means["ela"], 1), "noise": round(means["noise"], 1),
        "ghost": round(means["ghost"], 1), "edge_clue": round(means["edge"], 1),
    }


def main():
    d = json.load(open(SRC, encoding="utf-8"))
    rows = d["rows"]
    fps = [x for x in rows if x["final"] >= 45]
    ok = [x for x in rows if x["deep"] == 0 and x["final"] == 0]
    # 对照取 6 张，跨样本集
    seen, ctrl = set(), []
    for x in ok:
        if x["set"] not in seen or len(ctrl) < 6:
            if x["set"] in seen and sum(1 for c in ctrl if c["set"] == x["set"]) >= 2:
                continue
            ctrl.append(x)
            seen.add(x["set"])
        if len(ctrl) >= 6:
            break
    ctrl = ctrl[:6]

    print("=" * 100)
    print("B · 深度内核高误报根因（误报 %d 张 vs 对照 %d 张）" % (len(fps), len(ctrl)))
    print("=" * 100)

    A = [probe(x) for x in fps]
    B = [probe(x) for x in ctrl]

    hdr = "%-30s %5s %6s %5s %5s %6s %6s %6s %6s %6s %6s"
    print(hdr % ("文件", "宽", "高", "比例", "final", "tiles", "tail", "掩膜%", "edge密", "ela", "ghost"))
    print("-" * 100)
    for tag, arr in (("误报", A), ("对照", B)):
        print("[%s]" % tag)
        for x in arr:
            print("%-30s %5d %6d %5.2f %5.0f %3s/%-2s %6s %6.3f %6.2f %6.1f %6.1f"
                  % (x["file"][:30], x["w"], x["h"], x["aspect"], x["final"],
                     x["tiles_hit"], x["tiles_total"],
                     ("%.4f" % x["tail_max"]) if x["tail_max"] is not None else "—",
                     x["mask_pct"], x["edge_density"], x["ela"], x["ghost"]))
        print()

    def avg(arr, k):
        v = [x[k] for x in arr if x[k] is not None]
        return sum(v) / len(v) if v else 0

    print("=" * 100)
    print("%-16s %14s %14s" % ("均值", "误报组", "对照组"))
    print("-" * 100)
    for k, fmt in (("h", "%14.0f"), ("aspect", "%14.2f"), ("mask_pct", "%14.3f"),
                   ("edge_density", "%14.2f"), ("ela", "%14.1f"),
                   ("ghost", "%14.1f"), ("noise", "%14.1f")):
        print("%-16s " % k + fmt % avg(A, k) + " " + fmt % avg(B, k))
    print("%-16s %14s %14s" % ("掩膜 上/中/下", "%.0f/%.0f/%.0f" % (avg(A, "mask_top"), avg(A, "mask_mid"), avg(A, "mask_bot")),
                               "%.0f/%.0f/%.0f" % (avg(B, "mask_top"), avg(B, "mask_mid"), avg(B, "mask_bot"))))
    print()
    print("误报组 tiles_hit 分布:", [x["tiles_hit"] for x in A])
    print("误报组 tail_max 分布:", ["%.4f" % x["tail_max"] if x["tail_max"] else "—" for x in A])
    print("误报组 长宽比 >=2（长截图）:", sum(1 for x in A if x["aspect"] >= 2), "/", len(A))
    print("对照组 长宽比 >=2（长截图）:", sum(1 for x in B if x["aspect"] >= 2), "/", len(B))

    with open(os.path.join(OUT, "fp_root.json"), "w", encoding="utf-8") as f:
        json.dump({"fp": A, "ctrl": B}, f, ensure_ascii=False, indent=1)
    print("\n明细:", os.path.join(OUT, "fp_root.json"))


main()
