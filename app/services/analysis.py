"""分析编排服务（W6）：双通道（传统 + 深度）→ 融合结论（契约 §6 / §11.3 / §13）。

职责边界（编排层只做编排）：
- 调用 provider（各自负责预处理/推理/产物落盘）→ 交 `forensics.fusion.fuse()` 出最终结论；
  不重写聚合公式（§12.1）、不自行加权（§6）、不伪造 `source`（§13.3）。
- 深度通道挂**超时**（默认 60s，§11.3）：超时按 `failed` 交给融合层回退传统，结果 `source="fallback"`。
- **像素上限**（默认 4000×4000，§11.3）：超限直接拒绝，避免拖死本地 CPU 推理。

本模块不 import flask，便于 pytest 直接单测（`tests/test_analyze_api.py`）。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout

from forensics.fusion import fuse
from forensics.kernels import get_provider, list_providers

DEEP_PROVIDER = "open_vmunet"
TRAD_PROVIDER = "traditional"
DEEP_TIMEOUT_SEC = 60.0          # 契约 §11.3：深度推理超时上限（默认 60s）
MAX_PIXELS = 4000 * 4000         # 契约 §11.3：像素上限（默认 ≤4000×4000）
VALID_KERNELS = ("auto", "open_vmunet", "traditional")


def _failed(provider: str, message: str, elapsed_ms: int = 0) -> dict:
    """构造与契约 §2 schema 一致的失败结果（provider 失败口径一致，供融合层回退）。"""
    return {
        "provider": provider,
        "status": "failed",
        "message": message,
        "score": None,
        "mask_path": None,
        "heatmap_path": None,
        "overlay_path": None,
        "type_hint": None,
        "elapsed_ms": elapsed_ms,
        "source": None,          # §13.4：失败统一取 None
        "meta": {},
    }


def check_image_size(image_path: str) -> tuple[bool, str]:
    """像素上限校验（契约 §11.3）。返回 (是否通过, 中文消息)。"""
    try:
        from PIL import Image

        with Image.open(image_path) as im:
            width, height = im.size
    except Exception:
        return False, "无法读取图片（文件损坏或格式不支持）"
    if width * height > MAX_PIXELS:
        return False, (
            f"图片过大（{width}×{height}），超过 {MAX_PIXELS // 10000} 万像素上限，"
            "请先压缩后再分析"
        )
    return True, "ok"


def run_traditional(image_path: str) -> dict:
    """传统通道（契约 §4：无权重依赖，始终可用，作为 Fail Gracefully 兜底）。"""
    provider = get_provider(TRAD_PROVIDER)
    if provider is None:
        return _failed(TRAD_PROVIDER, "传统内核未注册（traditional）")
    return provider.analyze(image_path)


def run_deep(image_path: str, timeout: float = DEEP_TIMEOUT_SEC) -> dict:
    """深度通道 + 超时保护（契约 §11.3）。

    超时 / 异常 → 返回 failed dict（由融合层按 §6 规则 2 回退传统，最终 `source="fallback"`）。
    说明：超时后工作线程无法强制中断，本函数立即返回失败结果、不再等待（页面不转圈死等）。
    """
    provider = get_provider(DEEP_PROVIDER)
    if provider is None:
        return _failed(DEEP_PROVIDER, f"深度内核未注册（{DEEP_PROVIDER}）")

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="deep-infer")
    try:
        future = executor.submit(provider.analyze, image_path)
        return future.result(timeout=timeout)
    except FuturesTimeout:
        return _failed(
            DEEP_PROVIDER,
            f"深度推理超时（>{timeout:g}s），已回退传统线索",
            elapsed_ms=int(timeout * 1000),
        )
    except Exception as exc:  # provider 已 fail-gracefully，此处兜底第三方异常
        return _failed(DEEP_PROVIDER, f"深度通道异常：{exc}")
    finally:
        executor.shutdown(wait=False)


def run_analysis(image_path: str, kernel: str = "auto",
                 deep_timeout: float = DEEP_TIMEOUT_SEC) -> dict:
    """编排一次分析：像素校验 → 双通道 → 融合（契约 §6）。

    参数：
        image_path: 已落盘的图片路径（存证文件）
        kernel: "auto"（默认，传统 + 深度融合，双内核可切换）
                / "traditional"（仅传统，不尝试深度 → 结果 `source="fallback"`）
                / "open_vmunet"（显式指定深度内核 + 传统）
        deep_timeout: 深度通道超时秒数（§11.3，默认 60）

    返回：
        成功 → {"final": <fuse 输出>, "traditional": {...}, "deep": {...}, "kernel": kernel}
        失败 → {"error": <中文消息>}（图片不可读 / 超像素上限 / 内核名非法）
    """
    if kernel not in VALID_KERNELS:
        return {"error": f"未知内核：{kernel}（可选 {', '.join(VALID_KERNELS)}）"}

    ok, msg = check_image_size(image_path)
    if not ok:
        return {"error": msg}

    trad = run_traditional(image_path)
    # traditional 模式：显式「不尝试深度通道」→ 传空 dict，融合层按 §13.2 置 source="fallback"
    deep: dict = {} if kernel == "traditional" else run_deep(image_path, timeout=deep_timeout)
    final = fuse(deep, trad)
    return {"final": final, "traditional": trad, "deep": deep, "kernel": kernel}


def kernels_status() -> list[dict]:
    """可用内核清单 [{provider, label, available}]（契约 §3，供前端展示内核可用性）。"""
    return list_providers()
