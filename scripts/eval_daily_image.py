"""日常图片检测能力包 · 三数据集复现评测（PR #72）。

用途：把 docs/日常图片检测_能力包_20260917.md 里的数字变成**可复现**结果 ——
      任何人按文档第二节拿到数据后，跑本脚本即可复核。

用法（在仓库根目录执行）：

    python scripts/eval_daily_image.py --dataset grip      --data <GRIP 根目录>
    python scripts/eval_daily_image.py --dataset autosplice --data <AutoSplice 根目录>
    python scripts/eval_daily_image.py --dataset columbia  --data <Columbia png 目录>

常用参数：
    --per-class N   每类抽样张数（默认 50；等距抽样，避免取前 N 张的序偏置）
    --kernel NAME   评测内核（默认 daily_image；可用 auto / traditional / open_vmunet 做对照）
    --threshold T   判读阈值（默认 45）
    --limit M       只跑前 M 张（调试用）

数据集获取方式（URL / 体积 / SHA256 / 许可）见文档第二节；数据一律不入库（data/ 已 gitignore）。
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import analysis  # noqa: E402


# ---------------------------------------------------------------- 数据集适配
def build_grip(root: Path) -> list[dict]:
    """GRIP CMFD：images/IMG_Cxx_yyy.png（真实）+ forged_images/TP_Cxx_yyy_copy.png（同图复制）。

    结构说明见该数据集 README：80 组真实/篡改一一对应，另有 _trim/_alpha 变体不参与评测。
    """
    img_dir, forged_dir = root / "images", root / "forged_images"
    ids = []
    for p in forged_dir.glob("*_copy.png"):
        m = re.match(r"TP_(C\d+_\d+)_copy", p.stem)
        if m:
            ids.append(m.group(1))
    tasks = []
    for i in sorted(set(ids)):
        orig, forged = img_dir / f"IMG_{i}.png", forged_dir / f"TP_{i}_copy.png"
        mask = forged_dir / f"TP_{i}_gt.png"
        if not orig.is_file() or not forged.is_file():
            continue
        tasks.append({"id": i, "group": "authentic", "label": 0, "path": str(orig), "mask": None})
        tasks.append({"id": i, "group": "forged", "label": 1, "path": str(forged),
                      "mask": str(mask) if mask.is_file() else None})
    return tasks


def build_autosplice(root: Path) -> list[dict]:
    """AutoSplice：Authentic/{id}.jpg（真实）+ Forged_JPEG75/{id}_0.jpg（扩散重绘）+ Mask/。

    只取 JPEG75 一档（仓库内约定：三档质量中取 75 作为评测档），按 id 一一配对。
    """
    forged: dict[str, list[Path]] = {}
    for p in (root / "Forged_JPEG75").glob("*.jpg"):
        forged.setdefault(re.sub(r"_\d+$", "", p.stem), []).append(p)
    tasks = []
    for i in sorted(forged):
        a = root / "Authentic" / f"{i}.jpg"
        m = root / "Mask" / f"{i}_mask.png"
        if not a.is_file():
            continue
        tasks.append({"id": i, "group": "authentic", "label": 0, "path": str(a), "mask": None})
        tasks.append({"id": i, "group": "forged_jpeg75", "label": 1,
                      "path": str(sorted(forged[i])[0]),
                      "mask": str(m) if m.is_file() else None})
    return tasks


def build_columbia(root: Path) -> list[dict]:
    """Columbia（已转 PNG 版）：auth/*.png（真实）+ splc/*.png（拼接）。

    官方原图是未压缩 TIFF（PIL 解码会触发 libtiff 原生崩溃），需先转 PNG；
    splc_mask/ 为拼接区二值掩膜（由官方 edgemask 的绿色像素导出，非官方原始标注）。
    """
    auth, splc, mask = root / "auth", root / "splc", root / "splc_mask"
    tasks = []
    for p in sorted(auth.glob("*.png")):
        tasks.append({"id": p.stem, "group": "authentic", "label": 0, "path": str(p), "mask": None})
    for p in sorted(splc.glob("*.png")):
        m = mask / f"{p.stem}_mask.png"
        tasks.append({"id": p.stem, "group": "spliced", "label": 1, "path": str(p),
                      "mask": str(m) if m.is_file() else None})
    return tasks


ADAPTERS = {"grip": build_grip, "autosplice": build_autosplice, "columbia": build_columbia}


# ---------------------------------------------------------------- 工具
def sample_balanced(tasks: list[dict], per_class: int) -> list[dict]:
    """每类等距抽样，避免「取前 N 张」的序偏置。"""
    out = []
    for lb in (1, 0):
        sub = [t for t in tasks if t["label"] == lb]
        if not sub:
            continue
        idx = np.linspace(0, len(sub) - 1, min(per_class, len(sub))).round().astype(int)
        out.extend(sub[i] for i in idx)
    return out


def metrics(rows: list[dict], key: str, th: float) -> tuple[float, float, float]:
    pos = [r for r in rows if r["label"] == 1]
    neg = [r for r in rows if r["label"] == 0]
    tp = sum(1 for r in pos if (r.get(key) or 0) >= th)
    fp = sum(1 for r in neg if (r.get(key) or 0) >= th)
    rec = tp / len(pos) * 100 if pos else 0.0
    fpr = fp / len(neg) * 100 if neg else 0.0
    acc = (tp + len(neg) - fp) / len(rows) * 100 if rows else 0.0
    return rec, fpr, acc


def auc(rows: list[dict], key: str) -> float:
    v = sorted([(r.get(key) or 0.0, r["label"]) for r in rows])
    ranks, i = {}, 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and v[j + 1][0] == v[i][0]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[k] = avg
        i = j + 1
    n1 = sum(1 for _, lb in v if lb == 1)
    n0 = len(v) - n1
    if not n1 or not n0:
        return float("nan")
    rsum = sum(ranks[k] for k, (_, lb) in enumerate(v) if lb == 1)
    return (rsum - n1 * (n1 + 1) / 2) / (n1 * n0)


def _pctl(sorted_vals: list[float], p: float) -> float:
    """线性插值分位数（p ∈ [0,1]）。"""
    if not sorted_vals:
        return float("nan")
    k = (len(sorted_vals) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def _latency_stats(vals: list[float]) -> dict:
    """单张耗时统计（秒）：first/min/mean/p95/max/total。"""
    if not vals:
        return {}
    sv = sorted(vals)
    return {
        "n": len(vals),
        "first_s": round(vals[0], 2),
        "min_s": round(sv[0], 2),
        "mean_s": round(sum(vals) / len(vals), 2),
        "p95_s": round(_pctl(sv, 0.95), 2),
        "max_s": round(sv[-1], 2),
        "total_s": round(sum(vals), 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="日常图片检测能力包 · 三数据集复现评测")
    ap.add_argument("--dataset", required=True, choices=sorted(ADAPTERS))
    ap.add_argument("--data", required=True, help="数据集根目录（见文档第二节）")
    ap.add_argument("--per-class", type=int, default=50)
    ap.add_argument("--kernel", default="daily_image")
    ap.add_argument("--threshold", type=float, default=45.0)
    ap.add_argument("--limit", type=int, default=0, help="只跑前 M 张（调试）")
    args = ap.parse_args()

    root = Path(args.data)
    if not root.is_dir():
        print(f"数据目录不存在：{root}")
        return 2

    tasks = ADAPTERS[args.dataset](root)
    if not tasks:
        print(f"{args.dataset}：未在 {root} 下找到可用样本（检查目录结构是否与文档一致）")
        return 2
    picked = sample_balanced(tasks, args.per_class)
    if args.limit:
        picked = picked[: args.limit]
    n_pos = sum(1 for t in picked if t["label"] == 1)

    print(f"数据集 {args.dataset}｜可用 {len(tasks)} 张 → 抽样 {len(picked)} 张"
          f"（正 {n_pos} / 负 {len(picked) - n_pos}）｜内核 {args.kernel}｜阈值 {args.threshold:g}")
    print("-" * 78)

    # 预热一次（吸收首图冷加载：权重 + 首次推理），后续单张耗时按热态记录
    # —— 与 scripts/bench_first_load.py 的口径一致（冷启动单测见该脚本）。
    print("预热（首图冷加载，不计入单张耗时）...", flush=True)
    _warm0 = time.time()
    r0 = analysis.run_analysis(picked[0]["path"], kernel=args.kernel)
    print(f"  首图（冷）{time.time() - _warm0:.2f}s  {r0.get('error') or r0['final'].get('status', '')}")

    rows, t0, per_lat = [], time.time(), []
    for n, t in enumerate(picked, 1):
        ct0 = time.perf_counter()
        r = analysis.run_analysis(t["path"], kernel=args.kernel)
        lat = time.perf_counter() - ct0
        if "error" in r:
            print(f"  [{n}] {t['id']} 跳过：{r['error']}")
            continue
        f, d, tr = r["final"], r["deep"], r["traditional"]
        rows.append({"id": t["id"], "label": t["label"],
                     "final": f.get("score"), "deep": d.get("score"),
                     "trad": tr.get("score"),
                     "conflict": bool(f.get("evidence_conflict"))})
        per_lat.append(lat)
        if n % 20 == 0:
            print(f"  {n}/{len(picked)}  {time.time() - t0:.0f}s", flush=True)

    if not rows:
        print("无有效结果")
        return 1

    print("-" * 78)
    print(f"{'口径':<14}{'准确率':>9}{'检出率':>9}{'误报率':>9}{'AUC':>9}")
    for label, key in (("深度单通道", "deep"), ("传统单通道", "trad"), ("融合结论", "final")):
        rec, fpr, acc = metrics(rows, key, args.threshold)
        print(f"{label:<14}{acc:>8.1f}%{rec:>8.1f}%{fpr:>8.1f}%{auc(rows, key):>9.3f}")

    nc = sum(1 for r in rows if r["conflict"])
    print(f"\n证据冲突（深度<15 且传统>=40）：{nc} 张"
          f"（其中篡改 {sum(1 for r in rows if r['conflict'] and r['label'] == 1)} / "
          f"真实 {sum(1 for r in rows if r['conflict'] and r['label'] == 0)}）")

    # 单张耗时（热态，已排除首图冷加载）
    ls = _latency_stats(per_lat)
    if ls:
        print(f"\n单张耗时（热态，n={ls['n']}）：mean {ls['mean_s']}s｜p95 {ls['p95_s']}s"
              f"｜min {ls['min_s']}s｜max {ls['max_s']}s｜合计 {ls['total_s']}s")

    print(f"\n阈值扫描（融合结论）：")
    best = None
    for th in (1, 5, 10, 20, 30, 40, 45, 50, 60, 70, 80):
        rec, fpr, acc = metrics(rows, "final", th)
        print(f"  >={th:>3}: 准确率 {acc:5.1f}%  检出率 {rec:5.1f}%  误报率 {fpr:5.1f}%")
        if best is None or acc > best[1]:
            best = (th, acc, rec, fpr)
    print(f"\n最佳阈值 >={best[0]} → 准确率 {best[1]:.1f}%（检出 {best[2]:.1f}% 误报 {best[3]:.1f}%）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
