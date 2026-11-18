"""DFST-UNet 深度内核：Swin-Unet + 高频分支 + 改跳跃连接（老师提供，未发表）。

权重：`weights/dfst_unet.pth`（不入库）
路径优先级：环境变量 `DFST_WEIGHT_PATH` > `forensics/config_local.py` 的 `DFST_WEIGHT_PATH`
          > 默认 `weights/dfst_unet.pth`

结构依据（勿替换为同目录其他变体）：
- checkpoint 无 `Bayar_conv` / `SRM_conv`，故**不是** `_bayer` / `_srm` 变体；
- 有 `hf_patch_embed` / `hf_layers` / `hf_norm` / `attention_96|192|384|768`，即 DFST 结构；
- 键前缀 `module.swin_unet.`（DataParallel 保存），共 365 键，`strict=False` 下应 0 缺失。

前向是**两个输入**：`x` = RGB 原图 /255；`y` = 高频图 /255（由本 provider 用 FFT 理想高通算出，
训练口径 `img_hf(span=30)`）。输出为 0–1 概率图，直接送 `score_from_map`，勿先二值化。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import numpy as np

from ..utils import score_from_map
from .base import KernelAdapter, register

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_WEIGHT = _PROJECT_ROOT / "weights" / "dfst_unet.pth"
_ENV_WEIGHT = "DFST_WEIGHT_PATH"

INPUT_SIZE = 224
HF_SPAN = 30
INFERENCE_CONFIG_VERSION = "v1"   # 改预处理 / HF 口径 / 输入尺寸必须递增

_MODEL_CACHE: dict = {}
_LOCK = threading.Lock()


def get_weight_path() -> str:
    env = os.environ.get(_ENV_WEIGHT, "").strip()
    if env:
        return env
    try:
        from forensics import config_local  # type: ignore  # 本地配置，不入库

        p = getattr(config_local, "DFST_WEIGHT_PATH", None)
        if p:
            return p
    except Exception:
        pass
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
    """与训练一致的 SwinTransformerSys。

    ⚠️ depths 取 **[2, 2, 2, 2]**，不是 `config.py` 里的 `[2, 2, 6, 2]`：
    训练实际用 `configs/swin_tiny_patch4_window7_224_lite.yaml`（DEPTHS [2,2,2,2]）覆盖了
    config.py 默认值。实测 `[2,2,6,2]` 会多出 174 个未初始化键（stage2 的 blocks.2-5），
    `[2,2,2,2]` 才能 423/423 全键命中（missing=0 / unexpected=0）。
    `depths_decoder` 在本类里未被使用（解码层深度取自 `depths`），保留 YAML 值以记录口径。
    """
    import torch.nn as nn

    from .dfst.swin_transformer_sys import SwinTransformerSys

    return SwinTransformerSys(
        img_size=INPUT_SIZE, patch_size=4, in_chans=3, num_classes=1,
        embed_dim=96, depths=[2, 2, 2, 2], depths_decoder=[2, 2, 2, 1],
        num_heads=[3, 6, 12, 24], window_size=7, mlp_ratio=4.,
        qkv_bias=True, qk_scale=None, drop_rate=0., attn_drop_rate=0.,
        drop_path_rate=0.1, norm_layer=nn.LayerNorm, ape=False,
        patch_norm=True, use_checkpoint=False, final_upsample="expand_first",
    )


def _high_pass_ideal(img_rgb_u8: np.ndarray, span: int = HF_SPAN) -> np.ndarray:
    """训练口径 `img_hf()`：FFT 后把中心 (2*span)×(2*span) 方块置零。返回 0-255 量级 float32。"""
    chans = []
    for c in range(3):
        f = np.fft.fft2(img_rgb_u8[:, :, c].astype(np.float32))
        fs = np.fft.fftshift(f)
        r, cc = img_rgb_u8.shape[0] // 2, img_rgb_u8.shape[1] // 2
        fs[r - span:r + span, cc - span:cc + span] = 0
        chans.append(np.abs(np.fft.ifft2(np.fft.ifftshift(fs))))
    return np.stack(chans, axis=-1).astype(np.float32)


def load_model():
    """加载并缓存模型（权重指纹变化时自动重载）。返回 (model, load_info)。"""
    import torch

    wp = Path(get_weight_path())
    st = wp.stat()
    fp = f"{wp.name}-{st.st_size}-{int(st.st_mtime)}"
    with _LOCK:
        if _MODEL_CACHE.get("fingerprint") == fp and _MODEL_CACHE.get("model") is not None:
            return _MODEL_CACHE["model"], _MODEL_CACHE["load_info"]

        dev = "cuda" if torch.cuda.is_available() else "cpu"
        model = _build_model()
        # 权重在 cuda:0 上保存，必须先落 CPU 再搬设备
        state = torch.load(str(wp), map_location="cpu")
        if not isinstance(state, dict):
            raise RuntimeError("checkpoint 结构异常：期望 dict")
        state = {k.replace("module.swin_unet.", "", 1): v
                 for k, v in state.items() if k.startswith("module.swin_unet.")}
        res = model.load_state_dict(state, strict=False)
        model.eval().to(dev)

        total = len(model.state_dict())
        miss, unexp = len(res.missing_keys), len(res.unexpected_keys)
        hit = total - miss
        # 与 model_loader._compute_matched_ratio 同口径：缺失与多余同时惩罚
        ratio = min(hit / max(total, 1), hit / max(hit + unexp, 1))
        load_info = {
            "matched_ratio": round(float(ratio), 4),
            "missing_count": miss,
            "unexpected_count": unexp,
            "missing_keys": list(res.missing_keys)[:10],
            "unexpected_keys": list(res.unexpected_keys)[:10],
        }
        _MODEL_CACHE.update({"model": model, "fingerprint": fp,
                             "device": dev, "load_info": load_info})
        return model, load_info


def _prepare(image_path: str):
    """PIL 读图（非 ASCII 路径安全）→ resize 224 → RGB uint8 + 高频图 tensor。"""
    import torch
    from PIL import Image

    with Image.open(image_path) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        small = rgb.resize((INPUT_SIZE, INPUT_SIZE), Image.BILINEAR)
    arr = np.asarray(small)                      # uint8 HxWx3（PIL 已是 RGB，勿再翻通道）
    hf = _high_pass_ideal(arr, HF_SPAN)          # float32 0-255 量级

    x = torch.from_numpy(arr.astype(np.float32) / 255.0).permute(2, 0, 1).unsqueeze(0)
    y = torch.from_numpy(hf / 255.0).permute(2, 0, 1).unsqueeze(0)
    return x, y, (w, h)


LOC_THRESH = 0.5          # 定位连通域阈值（与论文 F1 口径一致）
_MAX_REGIONS = 5
_MIN_REGION_RATIO = 0.002  # 小于 0.2% 面积的连通域视为噪点，不进入定位描述

_GRID_NAME = (
    ("左上", "上方中部", "右上"),
    ("左侧中部", "中央", "右侧中部"),
    ("左下", "下方中部", "右下"),
)


def locate_regions(prob: np.ndarray, thresh: float = LOC_THRESH) -> list[dict]:
    """把概率图二值化后取连通域，返回按面积降序的前 5 个可疑区域（224 网格坐标）。

    纯 numpy + 栈式洪泛：输入仅 224×224（最多 5 万像素），不值得为此引入 scipy。
    """
    binary = np.asarray(prob) >= thresh
    h, w = binary.shape
    seen = np.zeros((h, w), dtype=bool)
    min_area = max(1, int(round(_MIN_REGION_RATIO * h * w)))
    found: list[dict] = []
    for y0 in range(h):
        for x0 in range(w):
            if not binary[y0, x0] or seen[y0, x0]:
                continue
            stack = [(y0, x0)]
            seen[y0, x0] = True
            ys: list[int] = []
            xs: list[int] = []
            while stack:
                y, x = stack.pop()
                ys.append(y)
                xs.append(x)
                for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                    if 0 <= ny < h and 0 <= nx < w and binary[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
            if len(xs) < min_area:
                continue
            ys_a, xs_a = np.asarray(ys), np.asarray(xs)
            cx, cy = float(xs_a.mean()), float(ys_a.mean())
            found.append({
                "bbox_224": [int(xs_a.min()), int(ys_a.min()),
                             int(xs_a.max()) + 1, int(ys_a.max()) + 1],
                "center_224": [round(cx, 1), round(cy, 1)],
                "position": _GRID_NAME[min(2, int(cy * 3 / h))][min(2, int(cx * 3 / w))],
                "area_pct": round(len(xs) / (h * w) * 100, 2),
                "peak_prob": round(float(prob[ys_a, xs_a].max()), 4),
            })
    found.sort(key=lambda r: r["area_pct"], reverse=True)
    return found[:_MAX_REGIONS]


def region_text(regions: list[dict], prob: np.ndarray, size: tuple[int, int],
                thresh: float = LOC_THRESH) -> str:
    """把区域清单写成一句人话（供报告「改在哪」使用），并回填原图坐标。"""
    w, h = size
    if not regions:
        peak = float(np.max(prob)) if np.size(prob) else 0.0
        return (f"概率图未出现超过 {thresh:g} 的连通区域（峰值 {peak:.2f}），"
                "本次无法给出具体篡改位置。")
    ph, pw = prob.shape[:2]
    sx, sy = w / pw, h / ph
    marks = "①②③④⑤"
    parts = []
    for i, r in enumerate(regions):
        x0, y0, x1, y1 = r["bbox_224"]
        ox0, oy0 = int(round(x0 * sx)), int(round(y0 * sy))
        ox1, oy1 = int(round(x1 * sx)), int(round(y1 * sy))
        r["bbox_orig"] = [ox0, oy0, ox1, oy1]
        parts.append(
            f"{marks[i]}画面{r['position']}（约 {r['area_pct']:.2f}% 面积，"
            f"原图坐标 x {ox0}–{ox1}、y {oy0}–{oy1}，峰值 {r['peak_prob']:.2f}）"
        )
    head = f"检测到 {len(regions)} 处可疑区域：" if len(regions) > 1 else "检测到 1 处可疑区域："
    return (head + "；".join(parts)
            + f"。（按概率 ≥{thresh:g} 的连通域外接框定位，供人工复核，非篡改认定）")


@register
class DFSTUNet(KernelAdapter):
    provider = "dfst"
    maturity = "experimental"
    domain = "photo"          # 训练域以 CASIA/COVERAGE 等自然图为主，待文档化
    label = "DFST-UNet（Swin-Unet + 高频分支）· 研究内核"
    scope_note = "适用：自然图像局部篡改（待补实测边界）；不适用域未验证"

    def available(self) -> bool:
        return is_ready()

    def analyze(self, image_path: str) -> dict:
        t0 = time.time()
        if not weight_file_exists():
            return self._fail(
                f"DFST 内核未就绪：权重文件不存在（{get_weight_path()}）。"
                "请设置环境变量 DFST_WEIGHT_PATH 或放入 weights/dfst_unet.pth")
        if not torch_available():
            return self._fail("DFST 内核未就绪：未安装 PyTorch")

        try:
            import torch

            model, load_info = load_model()
            x, y, (w, h) = _prepare(image_path)
            dev = _MODEL_CACHE.get("device", "cpu")
            with torch.no_grad():
                prob = model(x.to(dev), y.to(dev))[0].float().cpu().numpy()

            out_dir = _PROJECT_ROOT / "outputs" / "masks"
            out_dir.mkdir(parents=True, exist_ok=True)
            from PIL import Image
            stem = Path(image_path).stem
            mask_path = out_dir / f"{stem}_dfst_mask.png"
            heatmap_path = out_dir / f"{stem}_dfst_heatmap.png"
            Image.fromarray(((prob >= 0.5) * 255).astype("uint8")).save(mask_path)
            Image.fromarray((np.clip(prob, 0, 1) * 255).astype("uint8")).save(heatmap_path)

            # 契约 §12.3：score 只走唯一聚合，直接传概率图（勿先二值化）
            score = score_from_map(prob.astype("float32"))
            # 2026-11-17：定位到「哪一块」—— 供结果页/报告直接回答「哪里被改了」
            regions = locate_regions(prob)
            loc_text = region_text(regions, prob, (w, h))
            degraded = load_info["matched_ratio"] < 0.99
            return {
                "provider": self.provider,
                "status": "degraded" if degraded else "ok",
                "message": ("DFST 分析完成（权重键匹配不足，结果可能不可靠）" if degraded
                            else "DFST 分析完成"),
                "score": round(float(score), 2),
                "mask_path": str(mask_path),
                "heatmap_path": str(heatmap_path),
                "overlay_path": None,
                "type_hint": "unknown",
                "elapsed_ms": int((time.time() - t0) * 1000),
                "source": "live",
                "meta": {
                    "device": dev,
                    "input_size": INPUT_SIZE,
                    "hf_span": HF_SPAN,
                    "peak_prob": round(float(np.quantile(prob, 0.99)), 4),
                    "tamper_ratio": round(float((prob >= 0.5).mean()), 4),
                    "regions": regions,
                    "region_text": loc_text,
                    "loc_threshold": LOC_THRESH,
                    "image_size": f"{w}x{h}",
                    "inference_config_version": INFERENCE_CONFIG_VERSION,
                    "trained_domain": "natural_photo",
                    "scope_note": self.scope_note,
                    "matched_ratio": load_info["matched_ratio"],
                    "missing_keys": load_info["missing_count"],
                    "unexpected_keys": load_info["unexpected_count"],
                },
            }
        except Exception as exc:   # Fail Gracefully
            return self._fail(f"DFST 内核分析失败：{exc}")

    def _fail(self, message: str) -> dict:
        return {
            "provider": self.provider, "status": "failed", "message": message,
            "score": None, "mask_path": None, "heatmap_path": None,
            "overlay_path": None, "type_hint": None,
            "elapsed_ms": 0, "source": None, "meta": {},
        }
