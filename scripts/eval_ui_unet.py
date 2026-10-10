r"""UI 内核（ui_unet）评估脚本（Issue #106 任务 2②）。

与线上口径完全一致：复用 provider 的 analyze()（4x4 + overlap 20% +
tail99 分块聚合 + T/K 连通判定），输出：
  - 检出率：篡改图 score > 0 的比例
  - 误报率：干净图 score > 0 的比例
  - 按数据来源（STFD 5 类 / 干净源）分层

⚠️ 域定位（务必与 docs/UI截图域内核_20260917.md 并列理解，勿只取其一）：
  - 本脚本默认用 STFD（自然照片域）数据跑，仅复现"训练→评估"流程，
    **不代表 ui_unet 在自然照片域上可用**。实测 STFD 篡改图 max_tail99 < 0.10，
    即使 T 降到 0.5 检出仍为 0 —— 聚合口径为 UI 截图域"文字级小块篡改"标定，
    换到自然照片域基本无响应，属能力边界内，符合预期。
  - 原文档的 94% 检出 / 0% 误报基于 UI 截图域数据（46 张用户真实截图 +
    301 张 App Store 截图，_tmp_ui6/7，**不入库**），故在本仓库**无法复跑**，
    两者不直接可比，复跑结果（STFD 域 0%/0%）与 94% 的差异须如实记录。

用法（.venv-gpu12）：
    .venv-gpu12\Scripts\python.exe scripts\eval_ui_unet.py
    # 可选：--weight weights/ui_unet.pt --per-type 20 --clean 10
    #       --data data/STFD/extracted/STFD_ICASSP2023
    #       --report outputs/ui_unet_eval.json
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

TYPES = ["1_Copy-move", "2_Splicing", "3_Removal", "4_Insertion", "5_Replacement"]
CLEAN_SOURCES = [
    # 干净截图负样本（跨 App，防误报）
    ("tests/fixtures/negative/chat_ui.png", "neg_chat_ui"),
    ("tests/fixtures/negative/textpage.png", "neg_textpage"),
    ("tests/fixtures/negative/receipt.png", "neg_receipt"),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weight", default="weights/ui_unet.pt")
    ap.add_argument("--data", default="data/STFD/extracted/STFD_ICASSP2023")
    ap.add_argument("--per-type", type=int, default=20)
    ap.add_argument("--clean", type=int, default=10, help="每类篡改抽 N 张，干净图取 min(该值, 可用)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--report", default="outputs/ui_unet_eval.json")
    args = ap.parse_args()

    wp = _ROOT / args.weight
    if not wp.exists():
        print(f"[ERROR] 权重不存在 {wp}（先跑 train_ui_unet.py 或配置内部分发）")
        sys.exit(1)

    import os
    os.environ["UI_UNET_WEIGHT_PATH"] = str(wp)
    from forensics.kernels.provider_ui_unet import UIUnet
    kernel = UIUnet()
    if not kernel.available():
        print("[ERROR] ui_unet 不可用（torch 缺失？）")
        sys.exit(1)

    random.seed(args.seed)
    base = _ROOT / args.data
    tampered: list[tuple[Path, str]] = []
    for t in TYPES:
        td = base / t / "tamper"
        if not td.exists():
            continue
        imgs = [p for p in sorted(td.iterdir())
                if p.suffix.lower() in (".png", ".jpg", ".jpeg")]
        pick = random.sample(imgs, min(args.per_type, len(imgs)))
        tampered.extend((p, t) for p in pick)

    clean: list[tuple[Path, str]] = []
    for path, tag in CLEAN_SOURCES:
        p = _ROOT / path
        if p.exists():
            clean.append((p, tag))
    # GRIP 原图也可作干净补充（相机域，测跨域误报）
    grip_orig = _ROOT / "tests/fixtures/cases/grip"
    if grip_orig.exists():
        for p in sorted(grip_orig.glob("*_original.png")):
            clean.append((p, "grip_original"))
    clean = clean[: args.clean]

    print(f"篡改 {len(tampered)} 张 / 干净 {len(clean)} 张")
    t0 = time.time()

    per_type: dict[str, dict] = {}
    hit_t = 0
    for p, t in tampered:
        r = kernel.analyze(str(p))
        score = (r.get("score") or 0) if r.get("status") == "ok" else -1
        d = per_type.setdefault(t, {"n": 0, "det": 0})
        d["n"] += 1
        if score > 0:
            d["det"] += 1
            hit_t += 1
            print(f"  [检出] {t} {p.name} score={score}")
        else:
            print(f"  [漏检] {t} {p.name} score={score}")

    fp = 0
    for p, tag in clean:
        r = kernel.analyze(str(p))
        score = (r.get("score") or 0) if r.get("status") == "ok" else -1
        if score > 0:
            fp += 1
            print(f"  [误报] {tag} {p.name} score={score}")

    n_t, n_c = len(tampered), len(clean)
    report = {
        "weight": str(args.weight),
        "n_tampered": n_t, "n_clean": n_c,
        "recall_overall": round(hit_t / n_t, 4) if n_t else 0,
        "fpr_clean": round(fp / n_c, 4) if n_c else 0,
        "per_type": {
            k: {"n": v["n"], "det": v["det"],
                "recall": round(v["det"] / v["n"], 4) if v["n"] else 0}
            for k, v in per_type.items()
        },
        "elapsed_s": round(time.time() - t0, 1),
    }
    out = _ROOT / args.report
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n===== 汇总 =====")
    print(f"检出率(篡改): {report['recall_overall'] * 100:.1f}%  ({hit_t}/{n_t})")
    print(f"误报率(干净): {report['fpr_clean'] * 100:.1f}%  ({fp}/{n_c})")
    for k, v in report["per_type"].items():
        print(f"  {k}: {v['recall'] * 100:.0f}%  ({v['det']}/{v['n']})")
    print(f"报告 {out}")


if __name__ == "__main__":
    main()
