"""域分类器数据集划分脚本（Issue #106 任务 1①）。

从四个域（ui / doc / photo / splice）的已有数据抽样 → 按类均衡 → train/val 切分，
记录随机种子，产出可入库的 manifest（仅文件名列表，原始图不入库）。

用法（.venv-gpu12，需 opencv-python-headless）：
    .venv-gpu12/Scripts/python.exe scripts/split_domain_dataset.py
    # 可选：--per-class 34 --val-ratio 0.2 --seed 42
    #       --ui-dir / --doc-dir / --photo-dir / --splice-dir 覆盖默认数据路径
    #       --out 输出目录（默认 outputs/domain_split）

默认数据源（本机现状，见 docs/域自动识别_20260919.md 的数据口径说明）：
    ui      data/STFD/extracted/STFD_ICASSP2023/*/tamper/   （手机截图，3932 张）
    doc     D:/study1/项目/测试图片/VeriLens_文档域数据集_20260917/SROIE_未篡改_抽样
    photo   data/Columbia/extracted/4cam_auth/4cam_auth/     （184 张 .tif）
    splice  data/Columbia/extracted/4cam_splc/4cam_splc/     （181 张 .tif）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
from forensics.traditional.io_utils import read_image_bgr  # 中文路径安全（cv2.imread 在 Windows 中文路径下静默失败）

IMG_EXTS = (".jpg", ".jpeg", ".png", ".tif", ".tiff")


def read_img(path: Path) -> np.ndarray:
    """通用读图（.tif/.png/.jpg），读失败返回 None。"""
    try:
        return read_image_bgr(str(path))
    except ValueError:
        return None


def is_mask_file(p: Path) -> bool:
    """Columbia 目录下混有 *_edgemask.jpg（拼接边界标注），不是自然图，剔除。"""
    return "edgemask" in p.name.lower()


def collect_images(dirs: list[Path], skip_mask: bool = False) -> list[Path]:
    """收集目录下所有可读图片（递归）。skip_mask 时剔除 Columbia 的 edgemask 标注文件。"""
    out: list[Path] = []
    for d in dirs:
        if not d.exists():
            continue
        for p in sorted(d.rglob("*")):
            if p.suffix.lower() not in IMG_EXTS:
                continue
            if skip_mask and is_mask_file(p):
                continue
            if read_img(p) is None:
                continue
            out.append(p)
    return out


def sha1_short(p: Path) -> str:
    return hashlib.sha1(p.name.encode("utf-8")).hexdigest()[:12]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-class", type=int, default=34)
    ap.add_argument("--val-ratio", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--ui-dir", default="data/STFD/extracted/STFD_ICASSP2023")
    ap.add_argument("--doc-dir", default=r"D:\study1\项目\测试图片\VeriLens_文档域数据集_20260917\SROIE_未篡改_抽样")
    ap.add_argument("--photo-dir", default="data/Columbia/extracted/4cam_auth/4cam_auth")
    ap.add_argument("--splice-dir", default="data/Columbia/extracted/4cam_splc/4cam_splc")
    ap.add_argument("--out", default="outputs/domain_split")
    args = ap.parse_args()

    sources = {
        "ui": [_ROOT / args.ui_dir],
        "doc": [Path(args.doc_dir)],
        "photo": [_ROOT / args.photo_dir],
        "splice": [_ROOT / args.splice_dir],
    }

    rng = random.Random(args.seed)
    manifest: dict = {
        "seed": args.seed,
        "per_class": args.per_class,
        "val_ratio": args.val_ratio,
        "classes": ["ui", "doc", "photo", "splice"],
        "source_dirs": {k: [str(x) for x in v] for k, v in sources.items()},
        "split": {},
    }
    total = 0
    for cls in manifest["classes"]:
        pool = collect_images(sources[cls], skip_mask=(cls in ("photo", "splice")))
        if not pool:
            print(f"[ERROR] 域 {cls} 无可用图像：{sources[cls]}")
            sys.exit(1)
        rng.shuffle(pool)
        pick = pool[: min(args.per_class, len(pool))]
        n_val = max(1, int(round(len(pick) * args.val_ratio)))
        # 确定性切分：先 shuffle 再前 n_val 为 val（同 seed 可复现）
        val = pick[:n_val]
        train = pick[n_val:]
        manifest["split"][cls] = {
            "pool_size": len(pool),
            "used": len(pick),
            "train": [p.name for p in train],
            "val": [p.name for p in val],
            "val_sha1": {p.name: sha1_short(p) for p in val},
        }
        total += len(pick)
        print(f"[{cls}] pool={len(pool)} used={len(pick)} train={len(train)} val={n_val}")

    out_dir = _ROOT / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "split_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    # 验证集清单单独一份（入库用，仅文件名）
    val_list = {cls: info["val"] for cls, info in manifest["split"].items()}
    (out_dir / "val_list.json").write_text(
        json.dumps(val_list, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n总样本 {total} 张（train/val 见 {out_dir}/split_manifest.json）")
    print(f"验证集清单 {out_dir}/val_list.json")


if __name__ == "__main__":
    main()
