"""DFST-UNet 推理运行时（实验室双域 Swin-Unet · 自然照片域的深度通道）。

为什么模型定义不在仓库里
------------------------
DFST-UNet 属实验室未发表成果。仓库只保存「怎么用」，不保存模型定义与权重：

- 模型定义：环境变量 `VERILENS_DFST_CODE`，或 `forensics/config_local.py::DFST_MODEL_CODE`，
            指向 `fusion_su_modify.py`（也接受它所在的目录）
- 权重：    环境变量 `VERILENS_DFST_WEIGHT`，或 `config_local.py::DFST_WEIGHT_PATH`，
            默认 `weights/dfst_natural.pth`（`.gitignore` 已拦 `*.pth`）

两者任一缺失 → `is_ready()` 为 False，`analyze()` 返回 failed 并说明原因，
不影响其他内核；内核清单里 `daily_image` 会自动回退到开源 VM-UNet。

输入输出口径（与实验室训练一致）
--------------------------------
- 原图按面积插值缩放到 224×224（模型固定尺寸，硬约束）
- 第二路高频通道：逐通道 FFT → 挖掉中心 60×60 低频块 → 反变换取幅值
- 两路均以 /255 归一化，不减均值
- 输出 224×224 的逐像素篡改概率（0-1）

标定值（来源见 docs/深度内核跨域_DFST-UNet_20261116.md）
------------------------------------------------------
- 二值化阈值 0.7：Columbia 24 张拼接上 F1 0.842 / IoU 0.816，误报 1/24
- 阳性面积护栏 0.55：**只兜「整图判红」**，不是精度修正。
  依据（2026-11-16 实测，Columbia 24 拼接 + 24 真实）：
    真拼接阳性面积 0.18–0.48（中位 0.31），最大一张真实图误报 0.41，
    两者在面积、外接框、填充率上完全重叠 —— 没有能区分「大面积真改动」与
    「大面积误报」的几何判据，因此**不设低阈值护栏**（早先设想的 20% 会把
    一半真拼接一起判掉）。0.55 高于实测真阳性上界 0.48，仅拦截「过半图判红」的
    病态输出（CASIAv2 微调版在截图域即为此类，阳性 68–77%）。
"""
from __future__ import annotations

import importlib.util
import os
import sys
import threading
from pathlib import Path

import numpy as np

INPUT_SIZE = 224            # 模型固定输入尺寸（超出会被缩放，小字改动会被稀释）
HF_SPAN = 30                # 高频通道：挖掉的中心低频块半边长（像素）
SCORE_THRESHOLD = 0.7       # 掩膜二值化阈值（Columbia 标定）
AREA_GUARDRAIL = 0.55       # 阳性面积上限：只拦「整图判红」，不参与精度修正
MIN_KEY_MATCH_RATIO = 0.85  # 权重 key 匹配度下限（低于则降级 degraded）

# 推理配置版本（缓存 key 组成部分）：预处理 / 输入尺寸 / 阈值 / 结构任一变化须递增
INFERENCE_CONFIG_VERSION = "dfst-v1"

_ENV_CODE = "VERILENS_DFST_CODE"
_ENV_WEIGHT = "VERILENS_DFST_WEIGHT"
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_WEIGHT = _PROJECT_ROOT / "weights" / "dfst_natural.pth"

_MODEL_KWARGS = dict(
    img_size=INPUT_SIZE, patch_size=4, in_chans=3, num_classes=1, embed_dim=96,
    depths=[2, 2, 2, 2], num_heads=[3, 6, 12, 24], window_size=7, mlp_ratio=4.,
    qkv_bias=True, qk_scale=None, drop_rate=0., drop_path_rate=0.1, ape=False,
    patch_norm=True, use_checkpoint=False,
)

_cache: dict = {"model": None, "load_info": None}
_load_lock = threading.Lock()


# ------------------------------------------------------------------ 路径解析
def _local_config(name: str):
    """读取不入库的本地配置（forensics/config_local.py）；缺失返回 None。"""
    try:
        from forensics import config_local  # type: ignore  # 本地配置，不入库

        return getattr(config_local, name, None)
    except Exception:
        return None


def code_path() -> Path | None:
    """DFST 模型定义文件路径；未配置或不存在时返回 None。"""
    raw = os.environ.get(_ENV_CODE) or _local_config("DFST_MODEL_CODE")
    if not raw:
        return None
    p = Path(str(raw)).expanduser()
    if p.is_dir():
        p = p / "fusion_su_modify.py"
    return p if p.is_file() else None


def weight_path() -> str:
    """DFST 权重路径：环境变量 → 本地配置 → 默认 weights/dfst_natural.pth。"""
    raw = os.environ.get(_ENV_WEIGHT) or _local_config("DFST_WEIGHT_PATH")
    if raw:
        return str(Path(str(raw)).expanduser())
    return str(_DEFAULT_WEIGHT)


def readiness() -> tuple[bool, str]:
    """(是否就绪, 中文说明)。不就绪时说明缺哪一样，供 provider 原样返回。"""
    if code_path() is None:
        return False, (
            "DFST 模型定义未就绪：请设置环境变量 VERILENS_DFST_CODE "
            "或 forensics/config_local.py::DFST_MODEL_CODE（指向 fusion_su_modify.py）"
        )
    wp = weight_path()
    if not Path(wp).is_file():
        return False, f"DFST 权重未就绪：{wp}（设置 VERILENS_DFST_WEIGHT 或放入 weights/）"
    try:
        import torch  # noqa: F401
    except Exception:
        return False, "DFST 未就绪：未安装 PyTorch"
    return True, "ok"


def is_ready() -> bool:
    return readiness()[0]


def device() -> str:
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def weight_fingerprint() -> str:
    """权重指纹（文件名 + 大小 + mtime），用于结果缓存 key。"""
    p = Path(weight_path())
    if not p.is_file():
        return "no-weight"
    st = p.stat()
    return f"{p.name}-{st.st_size}-{int(st.st_mtime)}"


# ------------------------------------------------------------------ 模型加载
def _load_definition():
    """按文件路径加载模型定义（实验室代码不在仓库内，用 spec 直接加载）。"""
    path = code_path()
    if path is None:
        raise FileNotFoundError("DFST 模型定义未找到（VERILENS_DFST_CODE）")
    spec = importlib.util.spec_from_file_location("verilens_dfst_model", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 DFST 模型定义：{path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["verilens_dfst_model"] = mod
    spec.loader.exec_module(mod)
    return mod


def _compute_matched_ratio(total_keys: int, missing: int, unexpected: int) -> float:
    hit = total_keys - missing
    return min(hit / max(total_keys, 1), hit / max(hit + unexpected, 1))


def _load_fresh():
    import torch

    mod = _load_definition()
    model = mod.SwinTransformerSys(**_MODEL_KWARGS)

    ck = torch.load(weight_path(), map_location="cpu", weights_only=False)
    state = ck.get("model", ck) if isinstance(ck, dict) else ck
    # 权重保存时带 DataParallel 的 module.swin_unet. 前缀；训练脚本另有 ptflops 元数据键
    state = {
        k.replace("module.swin_unet.", ""): v
        for k, v in state.items()
        if "total_ops" not in k and "total_params" not in k
    }
    result = model.load_state_dict(state, strict=False)
    model.eval().to(device())

    total = len(model.state_dict())
    missing, unexpected = len(result.missing_keys), len(result.unexpected_keys)
    info = {
        "missing_count": missing,
        "unexpected_count": unexpected,
        "missing_keys": list(result.missing_keys)[:10],
        "unexpected_keys": list(result.unexpected_keys)[:10],
        "matched_ratio": round(_compute_matched_ratio(total, missing, unexpected), 4),
    }
    return model, info


def load_model():
    """懒加载单例（进程内复用）；并发首调用由锁串行化。"""
    if _cache["model"] is not None:
        return _cache["model"], _cache["load_info"]
    with _load_lock:
        if _cache["model"] is not None:
            return _cache["model"], _cache["load_info"]
        model, info = _load_fresh()
        _cache["model"], _cache["load_info"] = model, info
        return model, info


def reset_model_cache() -> None:
    _cache["model"], _cache["load_info"] = None, None


# ------------------------------------------------------------------ 预处理
def _read_rgb(image_path: str) -> np.ndarray:
    """读图为 RGB uint8；中文路径用 imdecode（cv2.imread 在 Windows 下会静默失败）。"""
    import cv2

    buf = np.fromfile(str(image_path), dtype=np.uint8)
    bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"图片无法解码：{image_path}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def _high_information(channel: np.ndarray, span: int = HF_SPAN) -> np.ndarray:
    """单通道高频图：FFT → 挖掉中心低频块 → 反变换取幅值。"""
    f = np.fft.fftshift(np.fft.fft2(channel))
    r, c = channel.shape
    cr, cc = r // 2, c // 2
    f[cr - span:cr + span, cc - span:cc + span] = 0
    return np.abs(np.fft.ifft2(np.fft.ifftshift(f)))


def _high_freq_rgb(img: np.ndarray, span: int = HF_SPAN) -> np.ndarray:
    import cv2

    r, g, b = cv2.split(img)
    return cv2.merge((_high_information(r, span), _high_information(g, span),
                      _high_information(b, span)))


def preprocess(image_path: str):
    """读图 → 224×224 → (RGB 张量, 高频张量)，两者均为 [1,3,224,224] float32。"""
    import cv2
    import torch

    img = _read_rgb(image_path)
    im = cv2.resize(img, (INPUT_SIZE, INPUT_SIZE), interpolation=cv2.INTER_AREA).astype(np.float32)
    x = torch.from_numpy(im / 255.0).permute(2, 0, 1).unsqueeze(0)
    hf = torch.from_numpy(_high_freq_rgb(im.copy()).astype(np.float32) / 255.0)
    hf = hf.permute(2, 0, 1).unsqueeze(0)
    return x, hf


def predict(image_path: str, model=None) -> np.ndarray:
    """推理 → 224×224 篡改概率图（0-1 float32）。

    注意模型 forward 返回 **已 squeeze 掉通道维** 的 (B, H, W)（末尾有 sigmoid），
    不是 (B, 1, H, W)；取 batch 维后须再 squeeze 一次，否则会把首行当成整图。
    """
    import torch

    model = model or load_model()[0]
    x, hf = preprocess(image_path)
    dev = device()
    x, hf = x.to(dev), hf.to(dev)
    with torch.inference_mode():
        out = model(x, hf)
    if isinstance(out, (tuple, list)):      # 新版若返回 (pred, aux...) 取第一项
        out = out[0]
    prob = np.squeeze(out.detach().float().cpu().numpy())
    if prob.ndim != 2:
        raise ValueError(f"DFST 输出维度异常：{prob.shape}（期望 H×W）")
    return np.clip(prob, 0.0, 1.0)
