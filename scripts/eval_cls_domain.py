"""域分类器评估脚本（Issue #106 任务 1③）。

加载 cls_domain.pt，在验证集上输出准确率与 4x4 混淆矩阵（行=真实，列=预测，
顺序 ui / doc / photo / splice），与 docs/域自动识别_20260919.md 的口径一致。

用法（.venv-gpu12）：
    .venv-gpu12/Scripts/python.exe scripts/eval_cls_domain.py
    # 可选：--weight weights/cls_domain.pt
    #       --val outputs/domain_split/val_list.json  --split outputs/domain_split/split_manifest.json
    #       --report outputs/cls_domain_eval.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import torch
import torchvision.transforms as T
from PIL import Image
from torch.utils.data import DataLoader, Dataset

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
from forensics.traditional.io_utils import read_image_bgr  # 中文路径安全（cv2.imread 在 Windows 中文路径下静默失败）
CLASSES = ["ui", "doc", "photo", "splice"]
SIZE = 224


class ValDS(Dataset):
    def __init__(self, items: list[tuple[Path, int]]):
        self.items = items
        # 注意：新版 torchvision 的 Resize 不接受 ndarray，统一走 PIL + ToTensor
        self.tf = T.Compose([
            T.Resize((SIZE, SIZE)),
            T.ToTensor(),
            T.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225]),
        ])

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, i):
        path, label = self.items[i]
        img = read_image_bgr(str(path))
        img = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        return self.tf(img), label


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weight", default="weights/cls_domain.pt")
    ap.add_argument("--val", default="data/manifest/domain_val_list.json")
    ap.add_argument("--split", default="outputs/domain_split/split_manifest.json")
    ap.add_argument("--report", default="outputs/cls_domain_eval.json")
    args = ap.parse_args()

    wpath = _ROOT / args.weight
    if not wpath.exists():
        print(f"[ERROR] 权重不存在 {wpath}（先跑 train_cls_domain.py 或配置内部分发）")
        sys.exit(1)
    ck = torch.load(wpath, map_location="cpu", weights_only=False)
    classes = ck.get("classes", CLASSES)
    size = ck.get("size", SIZE)

    # 用 split_manifest 的 source_dirs 解析文件名 → 完整路径
    split = json.loads((_ROOT / args.split).read_text(encoding="utf-8"))
    val_list = json.loads((_ROOT / args.val).read_text(encoding="utf-8"))
    items: list[tuple[Path, int]] = []
    for cls in classes:
        idx = classes.index(cls)
        names = val_list.get(cls, [])
        by_name = {}
        for d in split["source_dirs"][cls]:
            for p in Path(d).rglob("*"):
                if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
                    by_name[p.name] = p
        for name in names:
            if name in by_name:
                items.append((by_name[name], idx))
            else:
                print(f"[WARN] {cls}/{name} 找不到文件，跳过")
    print(f"验证样本 {len(items)} 张  classes={classes}")
    if not items:
        sys.exit(1)

    import torchvision.models as models
    model = models.mobilenet_v3_small(weights=None)
    model.classifier[3] = torch.nn.Linear(
        model.classifier[3].in_features, len(classes))
    model.load_state_dict(ck["model"])
    model.eval()

    dev = "cuda" if torch.cuda.is_available() else "cpu"
    model = model.to(dev)
    dl = DataLoader(ValDS(items), batch_size=16, num_workers=0)

    cm = np.zeros((len(classes), len(classes)), dtype=int)
    for xb, yb in dl:
        xb = xb.to(dev)
        with torch.no_grad():
            pred = model(xb).argmax(1).cpu().numpy()
        for t, p in zip(yb.numpy(), pred):
            cm[t, p] += 1

    n = cm.sum()
    acc = np.trace(cm) / n
    print(f"\n验证准确率: {acc:.4f}  ({int(np.trace(cm))}/{int(n)})")
    print("混淆矩阵（行=真实 列=预测）")
    print("        " + "  ".join(f"{c:>8}" for c in classes))
    for i, c in enumerate(classes):
        print(f"{c:>8}  " + "  ".join(f"{cm[i, j]:>8d}" for j in range(len(classes))))

    report = {
        "weight": str(args.weight),
        "accuracy": round(float(acc), 4),
        "n_val": int(n),
        "classes": classes,
        "confusion_matrix": {
            "order": classes, "rows_true": classes, "cols_pred": classes,
            "matrix": cm.tolist(),
        },
    }
    out = _ROOT / args.report
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告 {out}")


if __name__ == "__main__":
    main()
