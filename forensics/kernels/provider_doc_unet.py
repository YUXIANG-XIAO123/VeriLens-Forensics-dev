"""文档域适配内核（自研轻量 UNet，Issue #66）。

为什么需要它
------------
现有 `open_vmunet`（VM-UNetV2）训练域为**自然照片**。2026-09-17 的同源对照实验
（SROIE 未篡改 vs T-SROIE 篡改）显示：两组深度分分布几乎重合（mean 3.0 vs 2.7，
均 0 张 >= 45）-> **该域上零区分能力**。传统通道亦已确认方法论错配。

本内核改用**在文档域上重新训练**的轻量 UNet（1.08 M 参数）：
    训练数据 T-SROIE train（篡改图 + 掩码）+ SROIE 同 key 未篡改图（负样本）
    评估 T-SROIE test 360（未参与训练）-> Pixel-AUC 0.9495 / IoU 0.333 / F1 0.477

能力边界（README / 报告须如实转述）
-----------------------------------
- ✅ 适用：手机拍摄的**纸质文档/收据**类（训练域）
- ❓ 未验证：中文发票、扫描件、打印凭证
- ❌ 不适用：UI 截图（屏幕截图）—— 跨域实测 tail99 仅 21.8-37.5，低于篡改线

权重
----
`weights/doc_unet_tamper.pt`（约 4 MB）—— **不入库**，与 vmunet 同样单独分发。
环境变量 `DOC_UNET_WEIGHT_PATH` 可覆盖路径。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np

from ..utils import score_from_map
from .base import KernelAdapter, register

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_WEIGHT = _PROJECT_ROOT / "weights" / "doc_unet_tamper.pt"
_ENV_WEIGHT = "DOC_UNET_WEIGHT_PATH"

# 与训练时保持一致（改这里 = 与已训权重不兼容，须同步递增下面的版本号）
MODEL_BASE = 24
INPUT_SIZE = 256
INFERENCE_CONFIG_VERSION = "v1"

_MODEL_CACHE: dict = {}


def get_weight_path() -> str:
    env = os.environ.get(_ENV_WEIGHT, "").strip()
    if env:
        return env
    return str(_DEFAULT_WEIGHT)


def weight_file_exists() -> bool:
    return Path(get_weight_path()).is_file()


def torch_available() -> bool:
    try:
        import torch  # noqa: F401
        return True
    except Exception:
        return False


def is_ready() -> bool:
    return weight_file_exists() and torch_available()


def _build_model():
    """轻量 UNet（与训练脚本 unet_doc.py 的结构逐层一致）。"""
    import torch
    import torch.nn as nn

    class ConvBN(nn.Sequential):
        def __init__(self, i, o):
            super().__init__(nn.Conv2d(i, o, 3, padding=1, bias=False),
                             nn.BatchNorm2d(o), nn.ReLU(inplace=True))

    class UNet(nn.Module):
        def __init__(self, base=MODEL_BASE):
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


def load_model():
    """加载并缓存模型（权重指纹变化时自动重载）。"""
    import torch

    wp = Path(get_weight_path())
    st = wp.stat()
    fp = f"{wp.name}-{st.st_size}-{int(st.st_mtime)}"
    cached = _MODEL_CACHE.get("model")
    if cached is not None and _MODEL_CACHE.get("fingerprint") == fp:
        return cached

    dev = "cuda" if torch.cuda.is_available() else "cpu"
    model = _build_model()
    sd = torch.load(str(wp), map_location=dev)
    model.load_state_dict(sd)
    model.eval()
    model.to(dev)
    _MODEL_CACHE.update({"model": model, "fingerprint": fp, "device": dev})
    return model


def _save_u8(arr_u8: np.ndarray, dest: Path) -> None:
    """PIL 写盘（不依赖 cv2，规避非 ASCII 路径问题）。"""
    from PIL import Image
    Image.fromarray(arr_u8).save(dest)


@register
class DocUNet(KernelAdapter):
    provider = "doc_unet"
    maturity = "experimental"   # 2026-09-19 声明
    domain = "doc"
    label = "文档与票据"
    # Issue #84/#75：与 analyze meta 中的 scope_note 同源同文
    scope_note = "适用：手机拍摄的文档 / 收据；不适用：UI 截图"

    def available(self) -> bool:
        return is_ready()

    def note(self) -> str:
        """未就绪原因（供内核清单与「运行状态」页展示）；就绪时无补充。"""
        if is_ready():
            return ""
        if not weight_file_exists():
            return (f"权重未就绪：{get_weight_path()} 不存在"
                    "（设置 DOC_UNET_WEIGHT_PATH 或放入 weights/doc_unet_tamper.pt）")
        return "未安装 PyTorch"

    def analyze(self, image_path: str) -> dict:
        t0 = time.time()
        if not weight_file_exists():
            return self._fail(f"文档域内核未就绪：权重文件不存在（{get_weight_path()}）。"
                              "请设置环境变量 DOC_UNET_WEIGHT_PATH 或放入 weights/doc_unet_tamper.pt")
        if not torch_available():
            return self._fail("文档域内核未就绪：未安装 PyTorch")

        try:
            import torch
            import cv2  # 读图用 PIL 更稳，这里 cv2 仅做缩放

            # 读图走 PIL（cv2.imread 在非 ASCII 路径下会静默返回 None）
            from PIL import Image

            with Image.open(image_path) as im:
                rgb = im.convert("RGB")
                w, h = rgb.size
                small = rgb.resize((INPUT_SIZE, INPUT_SIZE), Image.BILINEAR)
            arr = np.asarray(small).astype(np.float32) / 255.0
            x = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0)

            model = load_model()
            dev = _MODEL_CACHE.get("device", "cpu")
            with torch.no_grad():
                prob = torch.sigmoid(model(x.to(dev)))[0, 0].cpu().numpy().astype("float32")

            # 产物落盘
            out_dir = _PROJECT_ROOT / "outputs" / "masks"
            out_dir.mkdir(parents=True, exist_ok=True)
            stem = Path(image_path).stem
            mask_path = out_dir / f"{stem}_docunet_mask.png"
            heatmap_path = out_dir / f"{stem}_docunet_heatmap.png"
            _save_u8((prob >= 0.5).astype(np.uint8) * 255, mask_path)
            _save_u8((np.clip(prob, 0, 1) * 255).astype(np.uint8), heatmap_path)

            # 契约 §12.3：score 走唯一聚合（S 用 sigmoid 概率图，勿先二值化）。
            # 用**默认口径**：实测（v2 权重，12+12 张）正/负 gap = 24.9；
            # 曾试「小目标预设 target_scale='small'」，gap 反而降到 18.7（见 scoring.py 记录），
            # 原因是小连通域过滤是必要保护，故生产路径不启用该预设。
            score = score_from_map(prob)
            peak = float(np.quantile(prob, 0.99))

            return {
                "provider": self.provider,
                "status": "ok",
                "message": "文档域适配内核分析完成（自研 UNet，训练域：拍摄类文档/收据）",
                "score": round(float(score), 2),
                "mask_path": str(mask_path),
                "heatmap_path": str(heatmap_path),
                "overlay_path": None,
                "type_hint": "unknown",
                "elapsed_ms": int((time.time() - t0) * 1000),
                "source": "live",
                "meta": {
                    "device": _MODEL_CACHE.get("device", "cpu"),
                    "input_size": INPUT_SIZE,
                    "peak_prob": round(peak, 4),
                    "tamper_ratio": round(float((prob >= 0.5).mean()), 4),
                    "image_size": f"{w}x{h}",
                    "inference_config_version": INFERENCE_CONFIG_VERSION,
                    "trained_domain": "captured_documents",
                    "scope_note": "适用：手机拍摄的文档 / 收据；不适用：UI 截图",
                },
            }
        except Exception as exc:  # Fail Gracefully
            return self._fail(f"文档域内核分析失败：{exc}")

    def _fail(self, message: str) -> dict:
        return {
            "provider": self.provider,
            "status": "failed",
            "message": message,
            "score": None,
            "mask_path": None,
            "heatmap_path": None,
            "overlay_path": None,
            "type_hint": None,
            "elapsed_ms": 0,
            "source": None,
            "meta": {},
        }
