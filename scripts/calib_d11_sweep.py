# -*- coding: utf-8 -*-
"""D11 融合权重与分档标定 —— 实验性阈值扫描（Issue #139）。

⚠️ 性质：**只读数据、只写 outputs/calib_d11/**。
   · 不改生产参数（fusion.W_DEEP / W_TRAD / 冲突阈值 / 分档线均不动）
   · 不改契约 §6 / §12.3 / §12.7.1
   · 结果供 #139 讨论与后续回写，不进入生产路径

数据（全量，默认）：
    data/Columbia/png/auth/*  183 张（label=0，干净）
    data/Columbia/png/splc/*  180 张（label=1，copy-move 拼接）

两条通道：
    deep = app.services.analysis.run_deep(path)["score"]        （open_vmunet）
    trad = forensics.traditional.run_traditional(path)["score"] （既有口径）

产出：
    outputs/calib_d11/rows_columbia.json   逐图 deep / trad / 各参数组下的 trad 分
    outputs/calib_d11/sweep.json           四组扫描结果（权重 / 冲突阈值 / 分档 / §12.3）

用法：
    .venv-gpu12\\Scripts\\python.exe scripts\\calib_d11_sweep.py --limit 4   # 先试跑计时
    .venv-gpu12\\Scripts\\python.exe scripts\\calib_d11_sweep.py              # 全量
    .venv-gpu12\\Scripts\\python.exe scripts\\calib_d11_sweep.py --report-only
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "scripts"))

from baseline_compare import auc, metrics  # noqa: E402  同一套 AUC / 指标定义（#157）

# §12.3 参数扫描网格（实验值，仅本次扫描使用）
ALPHAS = (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
R_REFS = (0.01, 0.02, 0.05, 0.10)
MIN_AREA_FRACS = (0.00002, 0.0001, 0.0005, 0.002)

# 分档线（契约 §6，只读引用，不修改）：(下界, 上界含端点, 档位名)
BAND_EDGES = ((0.0, 12.0, "<=12 低"), (12.0, 25.0, "12-25 轻度"), (25.0, 45.0, "25-45 中"),
              (45.0, 70.0, "45-70 高"), (70.0, float("inf"), ">70 严重"))

OUT_DIR = _ROOT / "outputs" / "calib_d11"


def _combo_key(alpha: float, r_ref: float, min_area_frac: float) -> str:
    return f"a{alpha:g}_r{r_ref:g}_m{min_area_frac:g}"


def _list_images(data_root: Path, limit: int) -> list[dict]:
    items = []
    for sub, label in (("auth", 0), ("splc", 1)):
        d = data_root / sub
        files = sorted(p for p in d.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".tif", ".tiff"))
        if limit:
            files = files[:limit]
        items += [{"id": f"{sub}/{p.name}", "path": str(p), "label": label} for p in files]
    return items


def collect(items: list[dict], out_path: Path, resume: bool) -> list[dict]:
    from app.services.analysis import run_deep
    from forensics.traditional import run_traditional
    from forensics.utils.scoring import score_from_map

    rows: list[dict] = []
    if resume and out_path.exists():
        rows = json.loads(out_path.read_text(encoding="utf-8")).get("rows", [])
        done = {r["id"] for r in rows}
        items = [it for it in items if it["id"] not in done]
        print(f"断点续跑：已有 {len(rows)} 条，本次补 {len(items)} 条")

    t0 = time.time()
    for i, it in enumerate(items, 1):
        tr = run_traditional(it["path"]) or {}
        heat = tr.get("heatmap")
        trad_scores = {}
        if heat is not None:
            for a in ALPHAS:
                for r in R_REFS:
                    for m in MIN_AREA_FRACS:
                        trad_scores[_combo_key(a, r, m)] = score_from_map(
                            heat, alpha=a, r_ref=r, min_area_frac=m)
        deep = run_deep(it["path"])
        rows.append({
            "id": it["id"],
            "label": it["label"],
            "deep": float(deep.get("score") or 0.0),
            "deep_status": deep.get("status"),
            "trad": float(tr.get("score") or 0.0),
            "trad_status": tr.get("status"),
            "trad_scores": trad_scores,
        })
        if i % 10 == 0 or i == len(items):
            out_path.write_text(json.dumps({"rows": rows}, ensure_ascii=False), encoding="utf-8")
            print(f"  {i}/{len(items)}  {time.time() - t0:.0f}s")
    out_path.write_text(json.dumps({"rows": rows}, ensure_ascii=False), encoding="utf-8")
    return rows


def _band_stats(scores: np.ndarray) -> dict:
    """按契约 §6 五档统计落点（0 分计入最低档，另单列 ==0）。"""
    out = {}
    for lo, hi, name in BAND_EDGES:
        hit = scores <= hi if lo <= 0 else (scores > lo) & (scores <= hi)
        out[name] = int(hit.sum())
    out["==0"] = int((scores == 0).sum())
    return out


def sweep(rows: list[dict]) -> dict:
    labels = np.asarray([r["label"] for r in rows], dtype=int)
    deep = np.asarray([r["deep"] for r in rows], dtype=float)
    trad = np.asarray([r["trad"] for r in rows], dtype=float)

    def _final(w: float, d: np.ndarray, t: np.ndarray) -> np.ndarray:
        return np.round(w * d + (1.0 - w) * t)

    # ① 权重扫描（w = deep 权重；不启用冲突覆盖）
    weights = []
    for w in np.round(np.arange(0.0, 1.0001, 0.05), 2):
        f = _final(float(w), deep, trad)
        m = metrics(labels, f, 45.0)
        weights.append({"w_deep": float(w), "auc": auc(labels, f),
                        "acc": m["acc"], "tpr": m["tpr"], "fpr": m["fpr"]})

    # ①b 权重扫描（启用契约 §6 冲突覆盖：deep<15 且 trad>=40 → final=trad）
    weights_override = []
    for w in np.round(np.arange(0.0, 1.0001, 0.05), 2):
        f = _final(float(w), deep, trad)
        f = np.where((deep < 15.0) & (trad >= 40.0), trad, f)
        m = metrics(labels, f, 45.0)
        weights_override.append({"w_deep": float(w), "auc": auc(labels, f),
                                 "acc": m["acc"], "tpr": m["tpr"], "fpr": m["fpr"]})

    # ② 冲突阈值扫描（w 固定 0.7，与生产一致）
    conflicts = []
    for dmax in (5.0, 10.0, 15.0, 20.0, 25.0):
        for tmin in (30.0, 35.0, 40.0, 45.0, 50.0, 55.0, 60.0):
            base = _final(0.7, deep, trad)
            f = np.where((deep < dmax) & (trad >= tmin), trad, base)
            m = metrics(labels, f, 45.0)
            conflicts.append({"deep_max": dmax, "trad_min": tmin,
                              "auc": auc(labels, f), "acc": m["acc"],
                              "tpr": m["tpr"], "fpr": m["fpr"],
                              "overridden": int(((deep < dmax) & (trad >= tmin)).sum())})

    # ③ 分档落点（生产口径：0.7/0.3 + 冲突覆盖）
    f_prod = _final(0.7, deep, trad)
    f_prod = np.where((deep < 15.0) & (trad >= 40.0), trad, f_prod)
    bands = {
        "final_prod": {"all": _band_stats(f_prod),
                       "clean": _band_stats(f_prod[labels == 0]),
                       "tampered": _band_stats(f_prod[labels == 1])},
        "deep": {"all": _band_stats(deep), "clean": _band_stats(deep[labels == 0]),
                 "tampered": _band_stats(deep[labels == 1])},
        "trad": {"all": _band_stats(trad), "clean": _band_stats(trad[labels == 0]),
                 "tampered": _band_stats(trad[labels == 1])},
    }

    # ④ §12.3 参数扫描（alpha / r_ref / min_area_frac）—— 用同一张热力图重算
    keys = [k for k in (rows[0].get("trad_scores") or {}) if k]
    params = []
    for k in keys:
        s = np.asarray([r["trad_scores"].get(k, 0.0) for r in rows], dtype=float)
        m = metrics(labels, s, 45.0)
        params.append({
            "combo": k, "auc": auc(labels, s),
            "acc": m["acc"], "tpr": m["tpr"], "fpr": m["fpr"],
            "mean_clean": float(s[labels == 0].mean()), "max_clean": float(s[labels == 0].max()),
            "mean_tampered": float(s[labels == 1].mean()),
            "r2_clean_ok": bool(s[labels == 0].mean() <= 15.0 and s[labels == 0].max() <= 25.0),
        })
    params.sort(key=lambda x: -x["auc"])

    return {
        "n": len(rows), "n_clean": int((labels == 0).sum()), "n_tampered": int((labels == 1).sum()),
        "baseline": {
            "deep": {"auc": auc(labels, deep), **metrics(labels, deep, 45.0),
                     "mean_clean": float(deep[labels == 0].mean()),
                     "mean_tampered": float(deep[labels == 1].mean())},
            "trad": {"auc": auc(labels, trad), **metrics(labels, trad, 45.0),
                     "mean_clean": float(trad[labels == 0].mean()),
                     "mean_tampered": float(trad[labels == 1].mean())},
            "final_prod": {"auc": auc(labels, f_prod), **metrics(labels, f_prod, 45.0)},
        },
        "weights": weights,
        "weights_with_override": weights_override,
        "conflicts": conflicts,
        "bands": bands,
        "scoring_params": params,
    }


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def report(res: dict) -> None:
    b = res["baseline"]
    print(f"\n样本 {res['n']}（干净 {res['n_clean']} / 篡改 {res['n_tampered']}）")
    print("\n== 基线（@45） ==")
    for name in ("deep", "trad", "final_prod"):
        v = b[name]
        print(f"  {name:11s} AUC={v['auc']:.3f} acc={_pct(v['acc'])} "
              f"tpr={_pct(v['tpr'])} fpr={_pct(v['fpr'])}")

    w = res["weights"]
    best = max(w, key=lambda x: x["acc"])
    print(f"\n== 权重扫描（不启用冲突覆盖） ==")
    for x in w:
        star = " ★" if x is best else ""
        print(f"  w_deep={x['w_deep']:.2f} AUC={x['auc']:.3f} acc={_pct(x['acc'])} "
              f"tpr={_pct(x['tpr'])} fpr={_pct(x['fpr'])}{star}")

    wo = res["weights_with_override"]
    best_o = max(wo, key=lambda x: x["acc"])
    print(f"\n== 权重扫描（启用冲突覆盖） == 最优 w_deep={best_o['w_deep']:.2f} "
          f"acc={_pct(best_o['acc'])}")

    c = res["conflicts"]
    bc = max(c, key=lambda x: (x["acc"], x["auc"]))
    print("\n== 冲突阈值扫描（w=0.7） ==")
    print(f"  最优 deep_max={bc['deep_max']:g} trad_min={bc['trad_min']:g} "
          f"AUC={bc['auc']:.3f} acc={_pct(bc['acc'])} tpr={_pct(bc['tpr'])} "
          f"fpr={_pct(bc['fpr'])} 覆盖 {bc['overridden']} 张")
    prod = next(x for x in c if x["deep_max"] == 15.0 and x["trad_min"] == 40.0)
    print(f"  生产现值 15/40：AUC={prod['auc']:.3f} acc={_pct(prod['acc'])} "
          f"tpr={_pct(prod['tpr'])} fpr={_pct(prod['fpr'])} 覆盖 {prod['overridden']} 张")

    print("\n== 分档落点（生产口径 final） ==")
    for k, v in res["bands"]["final_prod"].items():
        print(f"  {k:6s} " + "  ".join(f"{n}={c}" for n, c in v.items()))
    print(f"  （12–45 中档合计：{res['bands']['final_prod']['all']['12-25 轻度'] + res['bands']['final_prod']['all']['25-45 中']}）")

    print("\n== §12.3 参数扫描（按 AUC 排序，前 8） ==")
    for p in res["scoring_params"][:8]:
        print(f"  {p['combo']:28s} AUC={p['auc']:.3f} acc={_pct(p['acc'])} "
              f"tpr={_pct(p['tpr'])} fpr={_pct(p['fpr'])} "
              f"clean均={p['mean_clean']:.1f}/max={p['max_clean']:.0f} "
              f"tamper均={p['mean_tampered']:.1f} R2={'OK' if p['r2_clean_ok'] else '否'}")
    prod_p = next(p for p in res["scoring_params"] if p["combo"] == "a0.5_r0.05_m0.0005")
    print(f"  生产现值 alpha=0.5 r_ref=0.05 min_area=0.0005：AUC={prod_p['auc']:.3f} "
          f"acc={_pct(prod_p['acc'])} tpr={_pct(prod_p['tpr'])} fpr={_pct(prod_p['fpr'])}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", default="data/Columbia/png")
    ap.add_argument("--limit", type=int, default=0, help="每类最多几张（0=全部，仅用于试跑）")
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--report-only", action="store_true", help="只读既有 rows 重新出表")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows_path = out_dir / "rows_columbia.json"

    if args.report_only:
        rows = json.loads(rows_path.read_text(encoding="utf-8"))["rows"]
    else:
        items = _list_images(_ROOT / args.data_root, args.limit)
        print(f"图像 {len(items)} 张（干净 {sum(1 for x in items if x['label'] == 0)} / "
              f"篡改 {sum(1 for x in items if x['label'] == 1)}）")
        rows = collect(items, rows_path, resume=not args.limit)

    res = sweep(rows)
    (out_dir / "sweep.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    report(res)
    print(f"\n已写出：{rows_path} / {out_dir / 'sweep.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
