"""域分类器训练脚本（Issue #106 任务 1②）。

MobileNetV3-small（ImageNet 预训练）→ 换 4 类头（ui / doc / photo / splice），
224x224 输入，随机缩放裁剪 / 水平翻转 / 色彩抖动增强，按类加权采样处理不均衡。
默认 24 epoch。产出 checkpoint 到 weights/cls_domain.pt（权重不入库，走内部分发）。

依赖 split_domain_dataset.py 产出的 split_manifest.json（含源目录，可解析回完整路径）。

用法（.venv-gpu12）：
    .venv-gpu12/Scripts/python.exe scripts/split_domain_dataset.py
    .venv-gpu12/Scripts/python.exe scripts/train_cls_domain.py
    # 可选：--epochs 24 --bs 8 --lr 1e-3 --split outputs/domain_split/split_manifest.json
    #       --out weights/cls_domain.pt
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn as nn
from PIL import Image
from torch.utils.data import DataLoader, Dataset, WeightedRandomSampler
from torchvision import transforms

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
from forensics.traditional.io_utils import read_image_bgr  # 中文路径安全（cv2.imread 在 Windows 中文路径下静默失败）
CLASSES = ["ui", "doc", "photo", "splice"]
SIZE = 224


class DomainDataset(Dataset):
    def __init__(self, items: list[tuple[Path, int]], train: bool):
        self.items = items  # (path, class_idx)
        # 注意：新版 torchvision 的 Resize 不接受 ndarray，统一走 PIL + ToTensor
        self.tf = transforms.Compose([
            transforms.Resize((SIZE, SIZE)),
            transforms.RandomHorizontalFlip(p=0.5) if train else transforms.Lambda(lambda x: x),
            transforms.ColorJitter(0.3, 0.3, 0.3, 0.2) if train else transforms.Lambda(lambda x: x),
            transforms.ToTensor(),
            transforms.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225]),
        ])

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, i):
        path, label = self.items[i]
        img = read_image_bgr(str(path))
        img = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        return self.tf(img), label


def build_model() -> nn.Module:
    import torchvision.models as models
    m = models.mobilenet_v3_small(weights="IMAGENET1K_V1")
    in_f = m.classifier[3].in_features
    m.classifier[3] = nn.Linear(in_f, len(CLASSES))
    return m


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="outputs/domain_split/split_manifest.json")
    ap.add_argument("--epochs", type=int, default=24)
    ap.add_argument("--bs", type=int, default=8)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--out", default="weights/cls_domain_split.pt",
                    help="输出权重路径（默认带 split 后缀，避免覆盖生产权重 cls_domain.pt）")
    ap.add_argument("--force", action="store_true", help="允许覆盖已存在的输出文件")
    args = ap.parse_args()

    # 防覆盖（#106 补充 / #164 同款）：一次误跑即覆盖生产权重 cls_domain.pt，
    # 会直接影响域识别全链路（domain_guess 4 类）。
    out_path = _ROOT / args.out
    if out_path.exists() and not args.force:
        print(f"[ERROR] 输出已存在，拒绝覆盖：{out_path}")
        print("        训练会覆盖同名权重。确认要覆盖请加 --force，或换一个 --out。")
        sys.exit(2)

    ck_split = json.loads((_ROOT / args.split).read_text(encoding="utf-8"))
    train_items: list[tuple[Path, int]] = []
    for cls in CLASSES:
        idx = CLASSES.index(cls)
        info = ck_split["split"][cls]
        src_dirs = ck_split["source_dirs"][cls]
        # 在源目录里按文件名找回完整路径
        by_name = {}
        for d in src_dirs:
            for p in Path(d).rglob("*"):
                if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
                    by_name[p.name] = p
        for name in info["train"]:
            if name in by_name:
                train_items.append((by_name[name], idx))
    print(f"训练样本 {len(train_items)} 张（4 类）")
    if len(train_items) < len(CLASSES) * 4:
        print("[ERROR] 训练样本过少，先跑 split_domain_dataset.py")
        sys.exit(1)

    ds = DomainDataset(train_items, train=True)
    # 按类加权采样，处理类间不均衡
    labels = [l for _, l in ds.items]
    cls_count = np.bincount(labels, minlength=len(CLASSES))
    cls_w = 1.0 / cls_count.astype(float)
    sample_w = [cls_w[l] for l in labels]
    sampler = WeightedRandomSampler(sample_w, num_samples=len(ds), replacement=True)
    dl = DataLoader(ds, batch_size=args.bs, sampler=sampler, num_workers=0)

    dev = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"device={dev}  classes={CLASSES}  size={SIZE}")
    model = build_model().to(dev)
    opt = torch.optim.Adam(model.parameters(), lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=args.epochs)
    crit = nn.CrossEntropyLoss()

    t0 = time.time()
    for ep in range(1, args.epochs + 1):
        model.train()
        tot, hit, n = 0.0, 0, 0
        for xb, yb in dl:
            xb, yb = xb.to(dev), yb.to(dev)
            opt.zero_grad()
            logits = model(xb)
            loss = crit(logits, yb)
            loss.backward()
            opt.step()
            tot += loss.item() * len(yb)
            hit += (logits.argmax(1) == yb).sum().item()
            n += len(yb)
        sched.step()
        print(f"epoch {ep:02d}  loss={tot / n:.4f}  acc={hit / n:.3f}  "
              f"elapsed={time.time() - t0:.0f}s")

    model.eval()
    out_path = _ROOT / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    torch.save({
        "model": model.state_dict(),
        "classes": CLASSES,
        "size": SIZE,
        "arch": "mobilenet_v3_small",
        "seed_note": ck_split.get("seed"),
        "n_train": len(train_items),
    }, out_path)
    print(f"\n保存 {out_path}  (size={out_path.stat().st_size / 1e6:.1f} MB)")
    print("下一步：scripts/eval_cls_domain.py --val outputs/domain_split/val_list.json")


if __name__ == "__main__":
    main()
