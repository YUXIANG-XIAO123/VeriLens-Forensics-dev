"""深度内核模型加载与预处理（Issue #5）。

职责：
- 权重路径解析：环境变量 VMUNET_WEIGHT_PATH > forensics/config_local.py > 默认路径
- 就绪探测：权重文件存在 且 torch 可导入（不实际加载模型）
- 模型加载：VM-UNetV2（懒加载 torch 与 vendored 架构，缺依赖时给出中文说明）
- 预处理：PIL 读图 → resize 256×256 → 归一化 → tensor
- 推理：sigmoid 输出 → 0-1 概率图（score_from_map 的 S；0/1 掩码仅可视化）

模型权重一律不入库（.gitignore 已拦 *.pth/*.pt）；架构代码见 kernels/vmunet/。
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import numpy as np

MODEL_INPUT_SIZE = 256
# 与服务端 config_deep_model.py 的 vmunetv2 预处理保持一致（legacy_minmax）
PREPROCESS_MEAN = 148.429
PREPROCESS_STD = 25.748
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_WEIGHT = _PROJECT_ROOT / "weights" / "vmunet_v2.pth"
_ENV_WEIGHT = "VMUNET_WEIGHT_PATH"

# key 匹配阈值（与服务端 config_deep_model.py 的 min_key_match_ratio 一致）
MIN_KEY_MATCH_RATIO = 0.85
_PTFLOP_KEY_MARKERS = ("total_ops", "total_params")

# 推理配置版本（缓存 key 组成部分，Issue #24 / 契约 §13）。
# 只要影响推理输出的配置发生变化（预处理参数、输入尺寸、阈值、模型定义），
# 必须递增此版本号，使旧缓存自动失效。改这两处时同步递增：
#   - MODEL_INPUT_SIZE / PREPROCESS_MEAN / PREPROCESS_STD 变化
#   - MIN_KEY_MATCH_RATIO 变化 / vendored 模型结构变化
INFERENCE_CONFIG_VERSION = "v1"


def _filter_checkpoint_keys(state: dict) -> dict:
    """过滤训练时 ptflops 误存的元数据键（*.total_ops / *.total_params）。"""
    return {k: v for k, v in state.items() if not any(m in k for m in _PTFLOP_KEY_MARKERS)}


def get_weight_path() -> str:
    """按优先级返回权重路径：环境变量 → config_local.py → 默认路径。"""
    env = os.environ.get(_ENV_WEIGHT, "").strip()
    if env:
        return env
    local = _local_config_weight()
    if local:
        return local
    return str(_DEFAULT_WEIGHT)


def _local_config_weight() -> str | None:
    """读取本地配置（不入库）里的权重路径。"""
    try:
        from forensics import config_local  # type: ignore  # 本地配置，不入库

        return getattr(config_local, "OPEN_WEIGHT_PATH", None)
    except Exception:
        return None


def weight_file_exists() -> bool:
    return Path(get_weight_path()).is_file()


def torch_available() -> bool:
    try:
        import torch  # noqa: F401

        return True
    except Exception:
        return False


def mamba_available() -> bool:
    """检测 selective_scan 是否可导入（vendor vmamba.py 用裸 except 静默吞错，
    这里主动探测，缺依赖时给出明确结论而非运行时 NameError）。"""
    try:
        from mamba_ssm.ops.selective_scan_interface import selective_scan_fn  # noqa: F401

        return True
    except Exception:
        pass
    try:
        from selective_scan import selective_scan_fn  # noqa: F401

        return True
    except Exception:
        return False


def get_device() -> str:
    """返回推理设备：有 CUDA 用 cuda，否则 cpu。"""
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def _compute_matched_ratio(total_keys: int, missing_count: int, unexpected_count: int) -> float:
    """权重 key 匹配度：missing 与 unexpected 同时惩罚（取较差一侧）。

    避免「missing=0 而 unexpected 很多」时仍得 1.0（历史曾出现 unexpected=208）。
    """
    hit = total_keys - missing_count
    ratio_missing = hit / max(total_keys, 1)
    ratio_extra = hit / max(hit + unexpected_count, 1)
    return min(ratio_missing, ratio_extra)


def is_ready() -> bool:
    """深度内核是否可用（权重就绪 且 torch、mamba/selective_scan 可导入）。"""
    return weight_file_exists() and torch_available() and mamba_available()


# 进程级模型缓存（R12 模型预加载，Issue #23）：load_model 首次加载后复用
_model_cache: dict = {"model": None, "load_info": None}
# 加载锁（Issue #107）：预热线程与首请求并发时串行化，避免双重 torch.load
_model_load_lock = threading.Lock()


def _load_model_fresh(weight_path: str | None = None):
    """实际加载模型（不含缓存；供 load_model 内部调用与测试注入计数）。"""
    import torch  # noqa: F401

    from forensics.kernels.vmunet.vmunet_v2 import VMUNetV2

    path = weight_path or get_weight_path()
    if not Path(path).is_file():
        raise FileNotFoundError(f"权重文件不存在：{path}")

    model = VMUNetV2(
        input_channels=3,
        num_classes=1,
        depths=[2, 2, 9, 2],
        depths_decoder=[2, 2, 2, 1],
        drop_path_rate=0.2,
        deep_supervision=True,
    )
    state = torch.load(path, map_location="cpu")
    # 兼容训练 checkpoint 的 {'model': ...} 与裸 state_dict
    state = state.get("model", state)
    # 过滤训练时混入的 ptflops 元数据键（total_ops/total_params）
    state = _filter_checkpoint_keys(state)

    result = model.load_state_dict(state, strict=False)
    model.eval()
    model.to(get_device())

    total_keys = len(model.state_dict().keys())
    missing_count = len(result.missing_keys)
    unexpected_count = len(result.unexpected_keys)
    matched_ratio = _compute_matched_ratio(total_keys, missing_count, unexpected_count)
    load_info = {
        "missing_count": missing_count,
        "unexpected_count": unexpected_count,
        "missing_keys": list(result.missing_keys)[:10],
        "unexpected_keys": list(result.unexpected_keys)[:10],
        "matched_ratio": round(float(matched_ratio), 4),
    }
    return model, load_info


def load_model(weight_path: str | None = None):
    """懒加载单例：首次调用实际加载，后续复用缓存（R12 模型预加载，Issue #23）。

    返回 (model, load_info)。load_info 记录 key 匹配情况：
    {missing_count, unexpected_count, missing_keys(样本), unexpected_keys(样本), matched_ratio}
    matched_ratio = 命中键数 / 模型键数；低于 MIN_KEY_MATCH_RATIO 时上层应降级 degraded。

    并发安全（Issue #107）：预热线程与首请求同时触发时由 _model_load_lock 串行化，
    仅一方实际 torch.load，另一方阻塞后命中缓存。
    """
    if _model_cache["model"] is not None:
        return _model_cache["model"], _model_cache["load_info"]
    with _model_load_lock:
        # 双重检查：持锁后若已有结果（预热线程刚完成），直接复用
        if _model_cache["model"] is not None:
            return _model_cache["model"], _model_cache["load_info"]
        model, load_info = _load_model_fresh(weight_path)
        _model_cache["model"] = model
        _model_cache["load_info"] = load_info
        return model, load_info


def warmup() -> dict:
    """预热：把模型加载进进程内存（R12 模型预加载，Issue #23）。

    失败不抛异常，返回 {status, message}，便于启动钩子安全调用。
    """
    try:
        _, load_info = load_model()
        return {
            "status": "ok",
            "message": "深度内核模型已预加载",
            "device": get_device(),
            "matched_ratio": load_info.get("matched_ratio"),
        }
    except Exception as exc:
        return {"status": "failed", "message": f"深度内核预加载失败：{exc}"}


def reset_model_cache() -> None:
    """清空模型缓存（供测试或显式重载）。"""
    _model_cache["model"] = None
    _model_cache["load_info"] = None


def preprocess(image_path: str):
    """读图 → resize 256×256 → legacy_minmax 归一化 → [1,3,256,256] tensor。

    与服务端一致的预处理：(img - mean) / std，再 min-max 归一到 [0,255]。
    """
    import torch
    from PIL import Image

    img = Image.open(image_path).convert("RGB").resize((MODEL_INPUT_SIZE, MODEL_INPUT_SIZE))
    arr = np.asarray(img, dtype=np.float32)
    arr = (arr - PREPROCESS_MEAN) / PREPROCESS_STD
    arr = (arr - arr.min()) / (arr.max() - arr.min() + 1e-8) * 255.0
    return torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0)


def infer(model, tensor) -> np.ndarray:
    """模型前向 → [256,256] sigmoid 概率图（0-1，numpy float32）。

    概率图作为 score_from_map 的 S（契约 §12.2）；0/1 掩码仅用于可视化，由上层二值化。
    """
    import torch

    device = next(model.parameters()).device
    tensor = tensor.to(device)
    with torch.no_grad():
        pred = model(tensor)  # [1,1,256,256] sigmoid
    return pred[0, 0].float().cpu().numpy()
