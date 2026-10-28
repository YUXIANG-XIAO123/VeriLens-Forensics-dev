"""Issue #159 · 真实样本实测：合成 vs 真实的检出差距。

用途（Issue #159 验收）：
  - 对 #158 交付的 12 对（原图 / PS 改价）+ 3 张未篡改对照，逐张跑全链路
    `app.services.analysis.run_analysis(kernel="ui_unet")`，记录 kernel_used / deep /
    traditional / final / 档位 / 是否检出（阈值 45）。
  - 用「篡改前后差分区域」作伪 GT（#158 未提供像素级 GT 掩膜），量化：
      · 改动区占图面积比例
      · 掩膜对改动区的覆盖率（模型响应是否落在改动区）
      · 掩膜精度（掩膜中落在改动区的比例）
  - 汇总后与合成样本既有数据（STFD 120）对照，给出差距来源分析。

边界（Issue #159 原文）：
  - 不改模型、不调阈值、不换样本；检出率低照写
  - 不改生产代码；本脚本只读调用，产物落 outputs/

用法：
    .venv-gpu12\\Scripts\\python.exe scripts\\eval_real_vs_synth.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

THRESHOLD = 45.0
BANDS = [(12, "低"), (25, "轻度"), (45, "中"), (70, "高"), (10 ** 9, "严重")]


def band_of(score: float) -> str:
    for limit, name in BANDS:
        if score <= limit:
            return name
    return "严重"


def read_bgr(path: str) -> np.ndarray:
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)


def diff_mask(a: np.ndarray, b: np.ndarray, thr: int = 12) -> np.ndarray:
    """篡改前后差分 → 伪 GT 改动区（任一通道差异 > thr 视为改动）。"""
    if a.shape != b.shape:
        b = cv2.resize(b, (a.shape[1], a.shape[0]))
    d = np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2)
    return (d > thr).astype(np.uint8)


def mask_metrics(pred_path: str | None, gt: np.ndarray) -> dict:
    if not pred_path or not Path(pred_path).is_file():
        return {"cover": None, "prec": None}
    m = cv2.imdecode(np.fromfile(pred_path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if m is None:
        return {"cover": None, "prec": None}
    if m.shape != gt.shape:
        m = cv2.resize(m, (gt.shape[1], gt.shape[0]), interpolation=cv2.INTER_NEAREST)
    mb = m > 0
    gb = gt > 0
    inter = np.logical_and(mb, gb).sum()
    return {
        "cover": round(float(inter / gb.sum()), 4) if gb.sum() else 0.0,
        "prec": round(float(inter / mb.sum()), 4) if mb.sum() else 0.0,
    }


def run_one(path: str) -> dict:
    from app.services import analysis

    r = analysis.run_analysis(path, kernel="ui_unet")
    if "error" in r:
        return {"error": r["error"]}
    deep = r.get("deep") or {}
    trad = r.get("traditional") or {}
    final = r.get("final") or {}
    return {
        "kernel_used": r.get("kernel_used"),
        "deep": deep.get("score"),
        "trad": trad.get("score"),
        "final": final.get("score"),
        "band": band_of(float(final.get("score") or 0)),
        "detected": float(final.get("score") or 0) >= THRESHOLD,
        "mask_path": deep.get("mask_path"),
        "mask_block_path": (deep.get("meta") or {}).get("mask_block_path"),
        "source": deep.get("source"),
    }


def main() -> int:
    base = Path(r"D:\study1\项目\图片素材")
    src_dir = base / "篡改图片但未篡改"
    tgt_dir = base / "已被篡改图片"
    clean_dir = base / "未篡改"

    originals = sorted(p for p in src_dir.glob("*.jpg"))
    pairs = []
    for o in originals:
        t = tgt_dir / (o.stem + "_改.jpg")
        if t.is_file():
            pairs.append((o, t))
    print("配对成功：%d / %d" % (len(pairs), len(originals)))
    if not pairs:
        print("[ERROR] 未找到 <原名>_改.jpg，检查 #158 交付是否就位")
        return 2

    rows = []
    t0 = time.time()
    for i, (before, after) in enumerate(pairs, 1):
        rb = run_one(str(before))
        ra = run_one(str(after))
        gt = diff_mask(read_bgr(str(before)), read_bgr(str(after)))
        mm = mask_metrics(ra.get("mask_path"), gt)
        rows.append({
            "id": i, "file": before.name,
            "area_frac": round(float(gt.sum()) / gt.size, 5),
            "before": {k: rb.get(k) for k in ("deep", "trad", "final", "band", "detected")},
            "after": {k: ra.get(k) for k in ("kernel_used", "deep", "trad", "final", "band", "detected", "source")},
            "mask_cover": mm["cover"], "mask_prec": mm["prec"],
        })
        print("  [%02d] %-46s before=%s after=%s detected=%s" % (
            i, before.stem[:46], rb.get("final"), ra.get("final"), ra.get("detected")), flush=True)

    clean_rows = []
    for c in sorted(clean_dir.glob("*.jpg")):
        rc = run_one(str(c))
        clean_rows.append({"file": c.name, **{k: rc.get(k) for k in ("deep", "trad", "final", "band", "detected")}})
        print("  [clean] %-40s final=%s" % (c.stem[:40], rc.get("final")), flush=True)

    def agg(items, key):
        v = [float(x[key]) for x in items if x.get(key) is not None]
        return (round(float(np.mean(v)), 1), round(float(max(v)), 1)) if v else (None, None)

    after = [r["after"] for r in rows]
    before = [r["before"] for r in rows]
    det = sum(1 for r in after if r["detected"])
    report = {
        "issue": 159,
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "threshold": THRESHOLD,
        "n_pairs": len(rows),
        "n_clean": len(clean_rows),
        "tampered": {
            "detected": det, "recall": round(det / len(rows), 4),
            "final_mean": agg(after, "final")[0], "final_max": agg(after, "final")[1],
            "deep_mean": agg(after, "deep")[0], "deep_max": agg(after, "deep")[1],
            "trad_mean": agg(after, "trad")[0], "trad_max": agg(after, "trad")[1],
        },
        "originals": {
            "final_mean": agg(before, "final")[0], "final_max": agg(before, "final")[1],
            "detected": sum(1 for r in before if r["detected"]),
        },
        "clean": {
            "final_mean": agg(clean_rows, "final")[0], "final_max": agg(clean_rows, "final")[1],
            "detected": sum(1 for r in clean_rows if r["detected"]),
        },
        "area_frac_mean": round(float(np.mean([r["area_frac"] for r in rows])), 5),
        "mask_cover_mean": round(float(np.mean([r["mask_cover"] for r in rows if r["mask_cover"] is not None])), 4),
        "mask_prec_mean": round(float(np.mean([r["mask_prec"] for r in rows if r["mask_prec"] is not None])), 4),
        "elapsed_s": round(time.time() - t0, 1),
        "pairs": rows,
        "clean_rows": clean_rows,
    }

    out = _ROOT / "outputs" / "real_vs_synth_159.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n检出 %d/%d = %.0f%%｜篡改均分 %s｜改前均分 %s｜干净均分 %s" % (
        det, len(rows), det / len(rows) * 100,
        report["tampered"]["final_mean"], report["originals"]["final_mean"],
        report["clean"]["final_mean"]))
    print("改动区占图面积 均值 %.3f%%｜掩膜覆盖改动区 均值 %.1f%%｜掩膜精度 均值 %.1f%%" % (
        report["area_frac_mean"] * 100, (report["mask_cover_mean"] or 0) * 100,
        (report["mask_prec_mean"] or 0) * 100))
    print("报告：", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
