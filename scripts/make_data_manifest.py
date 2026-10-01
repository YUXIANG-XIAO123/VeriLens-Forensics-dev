"""生成数据清单：来源信息、结构计数、固定测试集划分。

设计约束：
- 不复制、不内嵌任何第三方图像内容，只记录相对路径、类别与校验值。
- 输出写入 data/manifest/，该目录为 .gitignore 的显式豁免项。
- 固定测试集划分使用确定性抽样，任何人按同一算法可复现同一批样本。

用法：
    python scripts/make_data_manifest.py            # 生成全部清单
    python scripts/make_data_manifest.py --verify   # 校验本地数据与清单是否一致
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "manifest"

# 固定测试集：每类抽 24 张（等间隔，按文件名排序后取；算法确定即可复现）
PER_CATEGORY = 24

STFD_ROOT = DATA / "STFD" / "extracted" / "STFD_ICASSP2023"
STFD_CATEGORIES = ["1_Copy-move", "2_Splicing", "3_Removal", "4_Insertion", "5_Replacement"]

SOURCES = {
    "STFD": {
        "local_dir": "data/STFD",
        "full_name": "STFD (Screenshot Text Forgery Dataset)",
        "paper": "Yu et al., Learning to Locate the Text Forgery in Smartphone Screenshots, ICASSP 2023",
        "download_url": "https://huggingface.co/datasets/Zegkim/STFD",
        "project_page": "https://github.com/ZeqinYu/STFL-Net",
        "contact": "kimjyu@foxmail.com",
        "license_note": (
            "学术研究用途。数据集 Readme 明确请求不要再分发其中图像，"
            "因此本仓库只入库清单与校验值，不包含任何图像。"
        ),
        "archive": "STFD_ICASSP2023.zip",
        "archive_sha256": "6159a6611caaf71f40acf181b404af5a5dd0547f3d2d8d819bb640e3fb5de18c",
        "structure": "{类别}/tamper/*.png 与 {类别}/masks/*.png，同名一一对应",
    },
    "AutoSplice": {
        "local_dir": "data/AutoSplice",
        "full_name": "AutoSplice: A Text-prompt Manipulated Image Dataset for Media Forensics",
        "paper": "Jia et al., CVPR 2023 Workshop on Media Forensics",
        "download_url": (
            "https://openaccess.thecvf.com/content/CVPR2023W/WMF/papers/"
            "Jia_AutoSplice_A_Text-Prompt_Manipulated_Image_Dataset_for_Media_Forensics_CVPRW_2023_paper.pdf"
        ),
        "contact": "autosplice.dataset@gmail.com",
        "license_note": "仅限学术研究，教育机构可非商业使用；不随仓库分发图像。",
        "structure": "Authentic/ 与 Forged_JPEG100|90|75/ 及 Mask/、Caption/",
    },
    "Columbia": {
        "local_dir": "data/Columbia",
        "full_name": "Columbia DVMM authentic / spliced image dataset (4cam)",
        "paper": "Hsu & Chang, Detecting Image Splicing Using Geometry Invariants And Camera Characteristics Consistency, ICME 2006",
        "download_url": "http://www.ee.columbia.edu/dvmm/trustfoto/",
        "contact": "yfhsu@ee.columbia.edu, sfchang@ee.columbia.edu",
        "license_note": "Readme 未附许可条款，仅要求引用 ICME 2006 论文；不随仓库分发图像。",
        "structure": "4cam_auth/ 与 4cam_splc/ 及 edgemask 目录",
    },
    "GRIP_CMFD": {
        "local_dir": "data/GRIP_CMFD",
        "full_name": "GRIP CMFD database (copy-move forgery detection)",
        "paper": "Image Processing Research Group, University Federico II of Naples",
        "download_url": "http://www.grip.unina.it/",
        "contact": "-",
        "license_note": (
            "仅限信息与非营利目的，许可声明未授权其他任何用途；不随仓库分发图像。"
        ),
        "structure": "forged_images/ 与 TP_*_gt.png 掩膜",
    },
}


def sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def equidistant(items: list, n: int) -> list:
    """按等间隔抽样，确定且与随机种子无关。"""
    if len(items) <= n:
        return list(items)
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


def dir_count(p: Path) -> int:
    return sum(1 for _ in p.rglob("*") if _.is_file()) if p.is_dir() else 0


def build_sources() -> dict:
    datasets = {}
    for key, meta in SOURCES.items():
        local = ROOT / meta["local_dir"]
        entry = {k: v for k, v in meta.items() if k != "local_dir"}
        entry["local_path"] = meta["local_dir"]
        entry["present_locally"] = local.is_dir()
        entry["file_count"] = dir_count(local)
        entry["tracked_in_repo"] = False

        if key == "STFD" and STFD_ROOT.is_dir():
            cats = {}
            total = 0
            for cat in STFD_CATEGORIES:
                t = len(list((STFD_ROOT / cat / "tamper").glob("*.png")))
                m = len(list((STFD_ROOT / cat / "masks").glob("*.png")))
                cats[cat] = {"tamper": t, "masks": m, "paired": t == m}
                total += t
            entry["categories"] = cats
            entry["tampered_total"] = total
        datasets[key] = entry

    return {
        "schema": "verilens-data-manifest/1",
        "note": "本清单只记录来源、结构与校验值，不含任何图像内容。",
        "datasets": datasets,
    }


def build_stfd_testset() -> dict:
    if not STFD_ROOT.is_dir():
        return {"error": f"STFD 目录不存在：{STFD_ROOT}"}

    categories = {}
    for cat in STFD_CATEGORIES:
        tamper_dir = STFD_ROOT / cat / "tamper"
        mask_dir = STFD_ROOT / cat / "masks"
        names = sorted(p.name for p in tamper_dir.glob("*.png"))
        picked = equidistant(names, PER_CATEGORY)
        items = []
        for name in picked:
            t = tamper_dir / name
            m = mask_dir / name
            items.append({
                "tamper": f"{cat}/tamper/{name}",
                "mask": f"{cat}/masks/{name}" if m.is_file() else None,
                "sha256_tamper": sha256_of(t),
                "sha256_mask": sha256_of(m) if m.is_file() else None,
            })
        categories[cat] = {"available": len(names), "selected": len(items), "items": items}

    return {
        "schema": "verilens-testset/1",
        "dataset": "STFD",
        "purpose": "篡改类型判别（Q3）的固定测试集定义；只固定样本，不分发图像。",
        "root": "data/STFD/extracted/STFD_ICASSP2023",
        "sampling": {
            "method": "equidistant_by_sorted_filename",
            "per_category": PER_CATEGORY,
            "deterministic": True,
        },
        "rebuild_hint": "按 sampling 所述算法对同名目录重跑 make_data_manifest.py 即可得到同一批样本",
        "categories": categories,
    }


def verify() -> int:
    """校验本地数据与已入库清单是否一致。"""
    mismatch = 0
    sources_path = OUT / "sources.json"
    testset_path = OUT / "testset_stfd.json"
    if not sources_path.is_file() or not testset_path.is_file():
        print("清单不存在，请先运行不带 --verify 的生成模式")
        return 2

    sources = json.loads(sources_path.read_text(encoding="utf-8"))
    for key, entry in sources["datasets"].items():
        local = ROOT / entry["local_path"]
        if not local.is_dir():
            print(f"[缺] {key:12} 本地目录不存在，需先按 download_url 获取")
            mismatch += 1
            continue
        n = dir_count(local)
        flag = "OK " if n == entry["file_count"] else "差异"
        print(f"[{flag}] {key:12} 本地 {n} 文件 / 清单 {entry['file_count']}")
        if n != entry["file_count"]:
            mismatch += 1

    ts = json.loads(testset_path.read_text(encoding="utf-8"))
    bad = 0
    checked = 0
    for cat, info in ts["categories"].items():
        for it in info["items"]:
            f = STFD_ROOT / it["tamper"]
            if not f.is_file():
                bad += 1
                continue
            checked += 1
            if sha256_of(f) != it["sha256_tamper"]:
                bad += 1
    print(f"[{'OK ' if bad == 0 else '差异'}] STFD 固定测试集 校验 {checked} 张，不一致 {bad} 张")
    return 0 if (mismatch == 0 and bad == 0) else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify", action="store_true", help="校验本地数据与清单一致性")
    args = ap.parse_args()

    if args.verify:
        return verify()

    OUT.mkdir(parents=True, exist_ok=True)
    sources = build_sources()
    (OUT / "sources.json").write_text(
        json.dumps(sources, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    ts = build_stfd_testset()
    (OUT / "testset_stfd.json").write_text(
        json.dumps(ts, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    total = sum(d["file_count"] for d in sources["datasets"].values())
    print(f"已写入 data/manifest/sources.json（{len(sources['datasets'])} 个数据集，本地共 {total} 文件）")
    if "categories" in ts:
        s = sum(c["selected"] for c in ts["categories"].values())
        print(f"已写入 data/manifest/testset_stfd.json（固定测试集 {s} 张，含逐文件 SHA256）")
    else:
        print(f"STFD 不可用：{ts.get('error')}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
