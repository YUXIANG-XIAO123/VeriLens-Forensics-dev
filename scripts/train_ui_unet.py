r"""UI 截图域内核（ui_unet）训练脚本（Issue #106 任务 2①）。

口径与 docs/UI截图域内核_20260917.md 一致：
  - 自研轻量 UNet（base=24，约 1.08M 参数，结构见 provider_ui_unet._build_model）
  - 块级训练：4x4 网格、overlap 20%、每块 256x256
  - 逐像素监督：块内真值掩码二值化后缩放到 256x256 作为 target
    （模型输出逐像素概率，provider 推理时取 tail99 + 连通聚合）
  - 配对退化增广：clean 与 forged 共用同一组 JPEG 参数（堵死"处理史"捷径）

数据：STFD 篡改对（tamper + masks 同名配对）。
  说明：原口径训练集为 46 张用户真实截图 + 301 张 App Store 截图（_tmp_ui6/7），
  该数据不在本仓库；本脚本用仓库可用的 STFD 配对数据复现"流程"，
  指标与原文档 94% 不直接可比（数据分布不同），差异须如实记录。

产出：weights/ui_unet_stfd.pt —— 注意 provider 用 load_state_dict(torch.load(...)) 直接加载，
因此保存的是【裸 state_dict】，不是带 model/classes 键的 dict。

★ 默认输出名带 stfd 后缀，且目标文件已存在时拒绝写入（防止误跑覆盖生产权重
  weights/ui_unet.pt，该事故见 Issue #106 补充八 / #118 收口记录）。
  确需覆盖请显式加 --force，并用 --out 指到想写的文件。

用法（.venv-gpu12）：
    .venv-gpu12\Scripts\python.exe scripts\train_ui_unet.py
    # 可选：--epochs 12 --bs 8 --lr 1e-3 --per-type 60
    #       --data data/STFD/extracted/STFD_ICASSP2023 --out weights/ui_unet_stfd.pt
    # 覆盖已存在的输出：追加 --force
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, Dataset

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
from forensics.traditional.io_utils import read_image_bgr, read_image_gray  # 中文路径安全（cv2.imread 在 Windows 中文路径下静默失败）

MODEL_BASE = 24
INPUT_SIZE = 256
GRID = 4
OVERLAP = 0.2
TYPES = ["1_Copy-move", "2_Splicing", "3_Removal", "4_Insertion", "5_Replacement"]


def build_model(base: int = MODEL_BASE) -> nn.Module:
    """与 provider_ui_unet._build_model 完全同构（1.08M 参数）。"""
    class ConvBN(nn.Sequential):
        def __init__(self, i, o):
            super().__init__(nn.Conv2d(i, o, 3, padding=1, bias=False),
                             nn.BatchNorm2d(o), nn.ReLU(inplace=True))

    class UNet(nn.Module):
        def __init__(self):
            super().__init__()
            b = base
            self.d1 = nn.Sequential(ConvBN(3, b), ConvBN(b, b))
            self.d2 = nn.Sequential(ConvBN(b, b * 2), ConvBN(b * 2, b * 2))
            self.d3 = nn.Sequential(ConvBN(b * 2, b * 4), ConvBN(b * 4, b * 4))
            self.d4 = nn.Sequential(ConvBN(b * 4, b * 8), ConvBN(b * 8, b * 8))
            self.pool = nn.MaxPool2d(2)
            self.up3 = nn.ConvTranspose2d(b * 8, b * 4, 2, stride=2)
            self.c3 = nn.Sequential(ConvBN(b * 8, b * 4), ConvBN(b * 4, b * 4))
            self.up2 = nn.ConvTranspose2d(b * 4, b * 2, 2, stride=2)
            self.c2 = nn.Sequential(ConvBN(b * 4, b * 2), ConvBN(b * 2, b * 2))
            self.up1 = nn.ConvTranspose2d(b * 2, b, 2, stride=2)
            self.c1 = nn.Sequential(ConvBN(b * 2, b), ConvBN(b, b))
            self.out = nn.Conv2d(b, 1, 1)

        def forward(self, x):
            x1 = self.d1(x)
            x2 = self.d2(self.pool(x1))
            x3 = self.d3(self.pool(x2))
            x4 = self.d4(self.pool(x3))
            y = self.c3(torch.cat([self.up3(x4), x3], 1))
            y = self.c2(torch.cat([self.up2(y), x2], 1))
            y = self.c1(torch.cat([self.up1(y), x1], 1))
            return self.out(y)

    return UNet()


def tile_boxes(w: int, h: int):
    """与 provider 的 4x4 + overlap 20% 划分一致，返回 [(x0,y0,x1,y1), ...]。"""
    tw, th = w / GRID, h / GRID
    ox, oy = tw * OVERLAP, th * OVERLAP
    out = []
    for i in range(GRID):
        for j in range(GRID):
            x0 = int(max(0, j * tw - ox)); x1 = int(min(w, (j + 1) * tw + ox))
            y0 = int(max(0, i * th - oy)); y1 = int(min(h, (i + 1) * th + oy))
            out.append((x0, y0, x1, y1))
    return out


def jpeg_roundtrip(img: np.ndarray, q: int) -> np.ndarray:
    """配对退化增广的公共 JPEG 往返：同一组参数同时作用于 clean 与 forged。"""
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), int(q)])
    if not ok:
        return img
    return cv2.imdecode(np.frombuffer(buf, np.uint8), cv2.IMREAD_COLOR)


class TileDataset(Dataset):
    """块级样本：(tile_img, tile_mask_256)。target 是块内真值掩码二值化并缩放到 256x256，
    与模型逐像素概率输出对齐（BCEWithLogitsLoss 逐像素监督）。"""

    def __init__(self, pairs: list[tuple[Path, Path]], seed: int = 42):
        self.samples: list[tuple[np.ndarray, np.ndarray]] = []
        self.qlist: list[int] = []
        rng = np.random.RandomState(seed)
        for img_p, mask_p in pairs:
            try:
                img = read_image_bgr(str(img_p))
                mask = read_image_gray(str(mask_p))
            except ValueError:
                continue
            mask = (mask > 127).astype(np.uint8)
            h, w = img.shape[:2]
            q = int(rng.choice([85, 90, 95]))
            img = jpeg_roundtrip(img, q)
            for (x0, y0, x1, y1) in tile_boxes(w, h):
                tile = cv2.resize(img[y0:y1, x0:x1], (INPUT_SIZE, INPUT_SIZE),
                                  interpolation=cv2.INTER_AREA)
                m = cv2.resize(mask[y0:y1, x0:x1], (INPUT_SIZE, INPUT_SIZE),
                               interpolation=cv2.INTER_NEAREST)
                self.samples.append((tile, (m > 0).astype(np.float32)))
                self.qlist.append(q)

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, i):
        tile, mask256 = self.samples[i]
        x = torch.from_numpy(tile.astype(np.float32) / 255.0).permute(2, 0, 1)
        y = torch.from_numpy(mask256)[None, :, :]
        return x, y


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/STFD/extracted/STFD_ICASSP2023")
    ap.add_argument("--per-type", type=int, default=60, help="每类取多少对（控制训练时长）")
    ap.add_argument("--epochs", type=int, default=12)
    ap.add_argument("--bs", type=int, default=8)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--out", default="weights/ui_unet_stfd.pt",
                    help="输出权重路径（默认带 stfd 后缀，避免覆盖生产权重 ui_unet.pt）")
    ap.add_argument("--force", action="store_true", help="允许覆盖已存在的输出文件")
    args = ap.parse_args()

    out_path = _ROOT / args.out
    if out_path.exists() and not args.force:
        print(f"[ERROR] 输出已存在，拒绝覆盖：{out_path}")
        print("        训练会覆盖同名权重。确认要覆盖请加 --force，或换一个 --out。")
        sys.exit(2)

    base = _ROOT / args.data
    pairs: list[tuple[Path, Path]] = []
    for t in TYPES:
        td, md = base / t / "tamper", base / t / "masks"
        if not td.exists():
            continue
        found = 0
        for p in sorted(td.iterdir()):
            if p.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                continue
            if (md / p.name).exists():
                pairs.append((p, md / p.name))
                found += 1
                if found >= args.per_type:
                    break
    print(f"训练对 {len(pairs)} 组（5 类各 ≤{args.per_type}），块级样本展开后约 "
          f"{len(pairs) * GRID * GRID} 块")
    if len(pairs) < 20:
        print("[ERROR] STFD 数据不足，先准备 data/STFD")
        sys.exit(1)

    ds = TileDataset(pairs)
    dl = DataLoader(ds, batch_size=args.bs, shuffle=True, num_workers=0)

    dev = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"device={dev}  input={INPUT_SIZE}  grid={GRID}  overlap={OVERLAP}")
    model = build_model().to(dev)
    print(f"参数规模 {sum(p.numel() for p in model.parameters()) / 1e6:.2f} M")
    opt = torch.optim.Adam(model.parameters(), lr=args.lr, weight_decay=1e-4)
    crit = nn.BCEWithLogitsLoss()

    t0 = time.time()
    for ep in range(1, args.epochs + 1):
        model.train()
        tot, n = 0.0, 0
        for xb, yb in dl:
            xb, yb = xb.to(dev), yb.to(dev)
            opt.zero_grad()
            logits = model(xb)
            loss = crit(logits, yb)
            loss.backward()
            opt.step()
            tot += loss.item() * len(yb)
            n += len(yb)
        print(f"epoch {ep:02d}  loss={tot / n:.4f}  elapsed={time.time() - t0:.0f}s")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    # provider 直接 load_state_dict(torch.load(...))，必须存裸 state_dict
    torch.save(model.state_dict(), out_path)
    print(f"\n保存 {out_path} (size={out_path.stat().st_size / 1e6:.2f} MB)")
    print("下一步：scripts/eval_ui_unet.py 复跑检出/误报口径")


if __name__ == "__main__":
    main()
