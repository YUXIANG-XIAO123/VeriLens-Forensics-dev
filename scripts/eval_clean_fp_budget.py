# -*- coding: utf-8 -*-
"""干净图误报预算：量 25 / 40 / 45 三条线上的分布。

背景
----
#183（2026-10-28）在 D13 域门控下恢复了契约 §6 的「同向性保护」：
`deep < 15 且 trad >= 40 → final = 传统分`。
干净图的 deep 通常也是 0，所以只要传统分摸到 40，final 就会跳到传统分。
#183 报的「#109 负样本 60 张假阳性 4/60 不变」统计的是 >=45 线，
25 线那一段没有数据。本脚本补这一段。

口径（#166 四件套）
------------------
- 权重：`ui_unet.pt`（SHA256 前缀 ca23f8475c87），经 `UI_UNET_WEIGHT_PATH` 指定
- 内核：`kernel="ui_unet"`，走完整链路 `app.services.analysis.run_analysis`
- 判据：分档线 12 / 25 / 45 / 70；同向性保护 = deep<15 且 trad>=40
- 数据：由 `--data 名称=目录` 逐组指定，文件名含「篡改」的自动排除

用法
----
    python scripts/eval_clean_fp_budget.py \
        --data "#109 采集 60=F:/项目测试/周子健的图片数据" \
        --data "测试图片=F:/项目测试/测试图片" \
        --report outputs/fp_budget.json

只读：不改代码、不改判据、不写生产产物（热力图等落在系统默认输出目录）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

EXTS = (".jpg", ".jpeg", ".png")


def collect(specs):
    items = []
    for name, root in specs:
        if not os.path.isdir(root):
            print("  [跳过] %s（目录不存在）：%s" % (name, root))
            continue
        n = 0
        for dp, _, fn in os.walk(root):
            for f in fn:
                if not f.lower().endswith(EXTS) or "篡改" in f:
                    continue
                items.append((name, os.path.join(dp, f)))
                n += 1
        print("  [收集] %-16s %3d 张  %s" % (name, n, root))
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", action="append", default=[],
                    metavar="名称=目录", help="可重复；文件名含「篡改」的自动排除")
    ap.add_argument("--report", default="outputs/fp_budget.json")
    args = ap.parse_args()

    specs = []
    for d in args.data:
        if "=" not in d:
            raise SystemExit("--data 需要 `名称=目录` 形式：%s" % d)
        k, v = d.split("=", 1)
        specs.append((k.strip(), v.strip()))
    if not specs:
        raise SystemExit("至少给一个 --data")

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from app.services import analysis as ana  # noqa: E402

    print("收集干净图：")
    items = collect(specs)
    if not items:
        raise SystemExit("没有可跑样本")
    print("合计 %d 张\n" % len(items))

    rows = []
    t0 = time.time()
    ana.run_analysis(items[0][1], kernel="ui_unet")  # 预热，避免首张含模型加载
    for i, (setname, p) in enumerate(items, 1):
        r = ana.run_analysis(p, kernel="ui_unet")
        fin = r.get("final") or {}
        rows.append({
            "set": setname,
            "file": os.path.basename(p),
            "deep": float((r.get("deep") or {}).get("score") or 0),
            "trad": float((r.get("traditional") or {}).get("score") or 0),
            "final": float(fin.get("score") or 0),
            "conflict": bool(fin.get("evidence_conflict")),
        })
        if i % 20 == 0:
            print("  %d/%d  %.0fs" % (i, len(items), time.time() - t0))

    print("跑完 %d 张，%.0fs\n" % (len(rows), time.time() - t0))

    names = []
    for s, _ in items:
        if s not in names:
            names.append(s)

    def agg(name=None):
        s = rows if name is None else [x for x in rows if x["set"] == name]
        if not s:
            return None
        return {"n": len(s),
                "max_final": max(x["final"] for x in s),
                "max_trad": max(x["trad"] for x in s),
                "ge25": sum(1 for x in s if x["final"] >= 25),
                "ge40": sum(1 for x in s if x["final"] >= 40),
                "ge45": sum(1 for x in s if x["final"] >= 45),
                "ge70": sum(1 for x in s if x["final"] >= 70),
                "conflict": sum(1 for x in s if x["conflict"])}

    print("%-18s %4s %9s %9s %5s %5s %5s %5s %6s"
          % ("样本集", "n", "最高final", "最高trad", ">=25", ">=40", ">=45", ">=70", "冲突"))
    print("-" * 84)
    for name in names + ["合计"]:
        st = agg(None if name == "合计" else name)
        if st:
            print("%-18s %4d %9.1f %9.1f %5d %5d %5d %5d %6d"
                  % (name, st["n"], st["max_final"], st["max_trad"],
                     st["ge25"], st["ge40"], st["ge45"], st["ge70"], st["conflict"]))

    hot = sorted([x for x in rows if x["final"] >= 25], key=lambda y: -y["final"])
    print("\n=== final >= 25 的逐张（界面上会显示成轻度 / 中 / 高）===")
    for x in hot:
        print("  %5.1f  deep %5.1f  trad %5.1f  %s  %s"
              % (x["final"], x["deep"], x["trad"],
                 "冲突" if x["conflict"] else "  ", x["file"][:60]))
    if not hot:
        print("  无")

    trad = sorted(x["trad"] for x in rows)
    if trad:
        import statistics
        print("\n=== trad 分布（同向性保护触发线 40）===")
        print("  p50=%.1f  p90=%.1f  p95=%.1f  p99=%.1f  max=%.1f"
              % (statistics.median(trad),
                 trad[int(len(trad) * 0.90) - 1], trad[int(len(trad) * 0.95) - 1],
                 trad[int(len(trad) * 0.99) - 1], trad[-1]))

    os.makedirs(os.path.dirname(os.path.abspath(args.report)) or ".", exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump({"meta": {"kernel": "ui_unet", "thresholds": [12, 25, 45, 70],
                            "conflict": {"deep_max": 15, "trad_min": 40}},
                   "rows": rows}, f, ensure_ascii=False, indent=1)
    print("\n明细：%s" % args.report)


if __name__ == "__main__":
    main()
