"""采集 ui_unet 在 STFD 上的**预测掩膜**，用于 Q3 类型分类器的分布对齐训练。

为什么需要这个脚本
    Q3 类型分类器原先用 STFD 的真值掩膜训练，但线上推理喂进去的是内核预测的块级掩膜，
    两者形态不一致，导致线上五类全部塌向同一类。本脚本用真实推理路径产出掩膜，
    使训练分布与推理分布一致。

用法（仓库根目录）：
    .venv-gpu12\\Scripts\\python.exe scripts\\collect_pred_masks_ui_unet.py --per-class 20 --out <目录>

产出：
    <out>/masks/<类>/<文件名>.png   预测掩膜
    <out>/manifest.jsonl            {label, tamper, mask, score, elapsed_ms}
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from forensics.kernels.base import get_provider  # noqa: E402

STFD_ROOT = ROOT / "data" / "STFD" / "extracted" / "STFD_ICASSP2023"
STFD_TO_LABEL = {
    "1_Copy-move": "copy_move",
    "2_Splicing": "splice",
    "3_Removal": "inpaint",
    "4_Insertion": "insertion",
    "5_Replacement": "replacement",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-class", type=int, default=20, help="每类采集张数上限")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--skip-detected-limit", type=int, default=0,
                    help="每类最多保留多少张“被检出”的样本（0 表示不限制）")
    args = ap.parse_args()

    out = Path(args.out)
    (out / "masks").mkdir(parents=True, exist_ok=True)
    manifest = out / "manifest.jsonl"

    prov = get_provider("ui_unet")
    if prov is None or not prov.available():
        print("[ERROR] ui_unet 不可用，请确认 weights/ui_unet.pt 存在")
        return 1

    done = set()
    if manifest.is_file():
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    done.add(json.loads(line)["tamper"])
                except Exception:  # noqa: BLE001
                    pass
        print(f"[i] 断点续采：已有 {len(done)} 条记录")

    t0 = time.time()
    n_total = n_det = n_err = 0
    with manifest.open("a", encoding="utf-8") as fh:
        for cat, label in STFD_TO_LABEL.items():
            tdir = STFD_ROOT / cat / "tamper"
            if not tdir.is_dir():
                print(f"[!] 缺目录 {tdir}")
                continue
            files = sorted(tdir.glob("*.png"))
            step = max(1, len(files) // args.per_class)
            picked = files[::step][: args.per_class]
            kept = 0
            for p in picked:
                if str(p) in done:
                    continue
                if args.skip_detected_limit and kept >= args.skip_detected_limit:
                    break
                n_total += 1
                t_img = time.time()
                try:
                    res = prov.analyze(str(p))
                except Exception as exc:  # noqa: BLE001
                    n_err += 1
                    print(f"  [!] {cat}/{p.name} 异常：{exc}")
                    continue
                dt = time.time() - t_img
                if dt > 1.0:
                    print(f"  [慢] {cat}/{p.name} 耗时 {dt:.2f}s（内核内 {res.get('elapsed_ms')}ms）",
                          flush=True)
                if res.get("status") != "ok":
                    n_err += 1
                    continue
                score = res.get("score")
                detected = bool(score) and float(score) > 0
                # 2026-09-28：只保存"被检出"样本的产物。
                #   优先取逐像素概率图（heatmap_path）：块级掩膜最多十几个矩形块，
                #   形状特征接近为零，无法支撑类型判别。
                #   未检出样本在线上根本走不到类型判别，只在清单里留分数用于统计。
                dst = None
                if detected:
                    src = res.get("heatmap_path") or res.get("mask_path")
                    if src and Path(src).is_file():
                        dst = out / "masks" / cat / f"{p.stem}.png"
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)
                rec = {"label": label, "tamper": str(p),
                       "mask": str(dst) if dst else None,
                       "artifact": ("heatmap" if res.get("heatmap_path") else "mask") if dst else None,
                       "score": score, "elapsed_ms": res.get("elapsed_ms")}
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()
                if res.get("score", 0) and float(res["score"]) > 0:
                    n_det += 1
                    kept += 1
                if n_total % 50 == 0:
                    el2 = time.time() - t0
                    print(f"  [进度] 累计 {n_total} 张，检出 {n_det} 张，"
                          f"用时 {el2:.0f}s，均 {el2 / n_total:.3f}s/张", flush=True)
            el = time.time() - t0
            print(f"[{cat}] 已处理 {n_total} 张，命中 {n_det} 张，累计 {el:.0f}s "
                  f"（均 {el / max(1, n_total):.2f}s/张）", flush=True)

    el = time.time() - t0
    print(f"\n完成：处理 {n_total} 张，检出 {n_det} 张，失败 {n_err} 张，耗时 {el:.0f}s")
    print(f"清单：{manifest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
