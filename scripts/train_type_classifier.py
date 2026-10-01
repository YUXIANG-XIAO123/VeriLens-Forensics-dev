"""Q3 类型分类器训练与评测。

数据：STFD（data/STFD/extracted/STFD_ICASSP2023/<类>/{tamper,masks}）
划分：测试集取自 data/manifest/testset_stfd.json（五类各 24 张，逐文件 SHA256 已固定），
      其余为训练集；脚本内不得重新随机划分。
产物：weights/type_clf.json（标准化参数 + 逻辑回归系数 + 特征名）
      docs/Q3类型判别_跑分表_<日期>.md（逐类混淆矩阵与精度召回）

用法（仓库根目录）：
    python scripts/train_type_classifier.py
    python scripts/train_type_classifier.py --limit 200      # 冒烟

线上条件训练（2026-09-28 新增，推荐）
    先采集内核预测产物：
        python scripts/collect_pred_masks_ui_unet.py --per-class 100000 --out <目录>
    再按线上分布训练与评测：
        python scripts/train_type_classifier.py --manifest <目录>/manifest.jsonl

    两种模式的区别：默认模式用 STFD 官方标注掩膜，属于"理想条件"；
    --manifest 模式用内核真实产出的逐像素概率图，与线上推理完全一致。
    分类器最终要服务线上，因此后者才是可用于对外口径的版本。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import date
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forensics.traditional.io_utils import read_image_bgr, read_image_gray  # noqa: E402
from forensics.type_classifier import FEATURE_NAMES, extract_features  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
STFD_ROOT = ROOT / "data" / "STFD" / "extracted" / "STFD_ICASSP2023"
TESTSET = ROOT / "data" / "manifest" / "testset_stfd.json"
MODEL_OUT = ROOT / "weights" / "type_clf.json"

STFD_TO_LABEL = {
    "1_Copy-move": "copy_move",
    "2_Splicing": "splice",
    "3_Removal": "inpaint",
    "4_Insertion": "insertion",
    "5_Replacement": "replacement",
}


def _load_pair(tamper: Path, mask: Path) -> tuple[np.ndarray, np.ndarray] | None:
    """读图对。必须走 io_utils：cv2.imread 在 Windows 上读不了中文路径，
    而本仓库路径含中文，直接 imread 会静默失败并导致特征提取全空。"""
    try:
        rgb = read_image_bgr(str(tamper), cv2.IMREAD_COLOR)
        m = read_image_gray(str(mask))
    except ValueError:
        return None
    rgb = cv2.cvtColor(rgb, cv2.COLOR_BGR2RGB)
    if m.shape[:2] != rgb.shape[:2]:
        m = cv2.resize(m, (rgb.shape[1], rgb.shape[0]), interpolation=cv2.INTER_NEAREST)
    return rgb, m


def _testset_names() -> set[str]:
    if not TESTSET.is_file():
        raise SystemExit(f"固定测试集清单不存在：{TESTSET}")
    data = json.loads(TESTSET.read_text(encoding="utf-8"))
    names = set()
    for info in data["categories"].values():
        for it in info["items"]:
            names.add(Path(it["tamper"]).name)
    return names


def build_index() -> tuple[list, list]:
    held = _testset_names()
    train, test = [], []
    for cat, label in STFD_TO_LABEL.items():
        tdir, mdir = STFD_ROOT / cat / "tamper", STFD_ROOT / cat / "masks"
        for tamper in sorted(tdir.glob("*.png")):
            mask = mdir / tamper.name
            if not mask.is_file():
                continue
            item = (label, tamper, mask)
            (test if tamper.name in held else train).append(item)
    return train, test


def _stratified(items, per_class: int | None):
    """按类别分层取前 N 张。直接取前 N 张会落到单类，冒烟训练无法拟合。"""
    if per_class is None:
        return items
    by: dict[str, list] = {}
    for it in items:
        by.setdefault(it[0], []).append(it)
    out = []
    for label in sorted(by):
        out.extend(by[label][:per_class])
    return out


def featurize(items, limit: int | None = None, tag: str = ""):
    X, y, names = [], [], []
    subset = items if limit is None else items[:limit]
    t0 = time.time()
    for i, (label, tamper, mask) in enumerate(subset, 1):
        pair = _load_pair(tamper, mask)
        if pair is None:
            continue
        rgb, m = pair
        X.append(extract_features(m, rgb))
        y.append(label)
        names.append(tamper.name)
        if i % 200 == 0:
            print(f"  [{tag}] {i}/{len(subset)} 已提取，耗时 {time.time() - t0:.0f}s", flush=True)
    return np.asarray(X, dtype=np.float64), np.asarray(y), names


def _split_by_name(name: str, test_ratio: int) -> bool:
    """确定性划分：按文件名 SHA1 取模。不依赖随机种子，重跑结果一致。"""
    h = hashlib.sha1(Path(name).stem.encode("utf-8")).hexdigest()
    return int(h[:8], 16) % 100 < test_ratio


def build_index_from_manifest(manifest: Path, test_ratio: int):
    """从采集清单构建索引，只保留被内核检出的样本。

    未检出的样本（score == 0）在线上根本走不到类型判别，纳入训练只会引入空掩膜噪声。
    实测内核分为双峰：未检出恒为 0，检出的都 >= 95，因此"检出"与"过闸门"等价。
    """
    train, test = [], []
    kept = skipped = 0
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if not r.get("score") or float(r["score"]) <= 0:
            skipped += 1
            continue
        item = (r["label"], Path(r["tamper"]), Path(r["mask"]), r.get("artifact", "mask"))
        (test if _split_by_name(Path(r["tamper"]).name, test_ratio) else train).append(item)
        kept += 1
    print(f"[i] 清单共 {kept + skipped} 条，检出可用 {kept} 条，未检出跳过 {skipped} 条", flush=True)
    return train, test


def featurize_prob(items, prob_thresh: int, tag: str = ""):
    """从内核产出的概率图提特征：按阈值二值化后再调用与线上相同的特征函数。

    线上路径（type_classifier.classify）用 PROB_THRESH=0.5 二值化，
    此处阈值以 0-255 表示，需与之一致（0.5 * 255 = 127）。
    """
    X, y, names = [], [], []
    t0 = time.time()
    for i, (label, tamper, art, kind) in enumerate(items, 1):
        try:
            rgb = read_image_bgr(str(tamper), cv2.IMREAD_COLOR)
            m = read_image_gray(str(art))
        except ValueError:
            continue
        rgb = cv2.cvtColor(rgb, cv2.COLOR_BGR2RGB)
        if m.shape[:2] != rgb.shape[:2]:
            m = cv2.resize(m, (rgb.shape[1], rgb.shape[0]), interpolation=cv2.INTER_NEAREST)
        if kind != "heatmap":
            # 块级掩码已是二值图，仅做一次二值化归一
            m = (m > 127).astype(np.uint8) * 255
        else:
            m = (m >= prob_thresh).astype(np.uint8) * 255
        X.append(extract_features(m, rgb))
        y.append(label)
        names.append(Path(tamper).name)
        if i % 200 == 0:
            print(f"  [{tag}] {i}/{len(items)} 已提取，耗时 {time.time() - t0:.0f}s", flush=True)
    return np.asarray(X, dtype=np.float64), np.asarray(y), names


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="每类最多 N 张（冒烟用，按类别分层取样）")
    ap.add_argument("--manifest", type=str, default=None,
                    help="采集清单 manifest.jsonl：按线上条件训练（用内核预测概率图）")
    ap.add_argument("--prob-thresh", type=int, default=127, help="概率图二值化阈值（0-255）")
    ap.add_argument("--test-ratio", type=int, default=30, help="线上条件模式测试集占比（%%）")
    args = ap.parse_args()

    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import classification_report, confusion_matrix
    from sklearn.preprocessing import StandardScaler

    live = args.manifest is not None
    if live:
        man = Path(args.manifest)
        if not man.is_file():
            raise SystemExit(f"采集清单不存在：{man}")
        train, test = build_index_from_manifest(man, args.test_ratio)
        if not train or not test:
            raise SystemExit("训练或测试样本为空，请检查采集清单")
        print(f"线上条件：训练集 {len(train)} 张 / 测试集 {len(test)} 张"
              f"（按文件名 SHA1 取模 {args.test_ratio}% 确定性划分）", flush=True)
        print("提取训练特征…", flush=True)
        Xtr, ytr, _ = featurize_prob(train, args.prob_thresh, "train")
        print("提取测试特征…", flush=True)
        Xte, yte, _ = featurize_prob(test, args.prob_thresh, "test")
        source_line = f"- 训练/测试数据：STFD + ui_unet 预测概率图（阈值 {args.prob_thresh}/255）\n"
        split_line = f"- 划分方式：文件名 SHA1 取模 {args.test_ratio}%（确定性，可重跑）\n"
        trained_on = "STFD (ICASSP 2023) + ui_unet 预测概率图（线上条件）"
        testset_desc = f"文件名 SHA1 取模 {args.test_ratio}%"
        out_name = f"Q3类型判别_跑分表_线上条件_{date.today():%Y%m%d}.md"
        caveat = ("- 本表在**内核真实产出的逐像素概率图**上评测，与线上推理路径一致，"
                  "可作为对外口径依据。\n"
                  "- 仅使用被内核检出的样本：未检出时线上根本不会进入类型判别。\n")
    else:
        if not STFD_ROOT.is_dir():
            raise SystemExit(f"STFD 未就绪：{STFD_ROOT}")
        train, test = build_index()
        print(f"训练集 {len(train)} 张 / 测试集 {len(test)} 张（测试集来自固定清单）", flush=True)
        print("提取训练特征…", flush=True)
        Xtr, ytr, _ = featurize(_stratified(train, args.limit), None, "train")
        print("提取测试特征…", flush=True)
        Xte, yte, _ = featurize(test, None, "test")
        source_line = "- 训练/测试数据：STFD 官方标注掩膜（理想条件）\n"
        split_line = "- 划分方式：data/manifest/testset_stfd.json 固定清单\n"
        trained_on = "STFD (ICASSP 2023)"
        testset_desc = "data/manifest/testset_stfd.json"
        out_name = f"Q3类型判别_跑分表_{date.today():%Y%m%d}.md"
        caveat = ("- 本表在 STFD **官方标注掩膜**上评测，属理想条件。\n"
                  "- 线上推理使用内核预测产物，分布不一致，实际表现应低于本表；"
                  "对外口径应以线上条件跑分表为准。\n")

    if Xtr.size == 0 or Xte.size == 0:
        raise SystemExit("特征提取为空，请检查数据路径")

    scaler = StandardScaler().fit(Xtr)
    clf = LogisticRegression(max_iter=2000, class_weight="balanced")
    clf.fit(scaler.transform(Xtr), ytr)

    pred = clf.predict(scaler.transform(Xte))
    labels = sorted(set(ytr))
    cm = confusion_matrix(yte, pred, labels=labels)
    print("\n=== 测试集混淆矩阵（行=真值，列=预测）===")
    print("labels:", labels)
    print(cm)
    print("\n=== 逐类指标 ===")
    report = classification_report(yte, pred, labels=labels, zero_division=0, digits=3)
    print(report, flush=True)

    MODEL_OUT.parent.mkdir(parents=True, exist_ok=True)
    MODEL_OUT.write_text(json.dumps({
        "features": list(FEATURE_NAMES),
        "mean": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(),
        "coef": clf.coef_.tolist(),
        "intercept": clf.intercept_.tolist(),
        "classes": list(clf.classes_),
        "trained_on": trained_on,
        "testset": testset_desc,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n模型已导出：{MODEL_OUT}")

    out_md = ROOT / "docs" / out_name
    out_md.write_text(
        "# Q3 类型判别跑分表\n\n"
        f"- 训练数据来源：{trained_on}\n"
        f"{source_line}"
        f"{split_line}"
        f"- 训练集 {len(Xtr)} 张 / 测试集 {len(Xte)} 张\n"
        f"- 类别顺序：{labels}\n\n"
        "## 混淆矩阵（行=真值，列=预测）\n\n```\n"
        + str(cm) + "\n```\n\n"
        "## 逐类指标\n\n```\n" + report + "```\n\n"
        "## 说明\n\n"
        + caveat +
        "- 逐类门槛（精度 >= 0.80 且支持样本 >= 20）达标者才写入 "
        "`forensics/type_classifier.py` 的 `OPEN_TYPES`。\n",
        encoding="utf-8")
    print(f"跑分表已写入：{out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
