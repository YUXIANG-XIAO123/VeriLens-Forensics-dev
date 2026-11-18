"""内核包：import 本包即完成各内核的注册（契约 v1 §4）。

用法：
    from forensics.kernels import get_provider, list_providers
    kernel = get_provider("traditional")   # 或 get_provider() 取默认可用内核
    result = kernel.analyze("path/to/image.png")

已注册内核（10 个）：
    teacher_dfstunet  老师 DFST-UNet（空壳，Gear 2）
    dfst              老师 DFST-UNet（Swin-Unet + 高频分支，真实权重接入）
    open_vmunet       开源深度（VM-UNetV2，自然照片域）
    doc_unet          自研深度（文档 / 票据域）
    ui_unet           自研深度（UI 截图域）★ Issue #66 路径 3
    traditional       传统四线索（拼接域；已升级「局部异常」口径）
    daily_image       能力包（open_vmunet + traditional 融合）
    daily_photo_dfst  能力包（仅 DFST-UNet 深度，日常照片专项）
    ai_generated      AI 生成图鉴别（整图判定，不定位）
    default_pipeline  默认选项（Swin-B 先判 AI 生成，未命中再转 DFST 定位）
"""
from . import (  # noqa: F401
    provider_ai_gen,
    provider_daily_image,
    provider_daily_photo_dfst,
    provider_default_pipeline,
    provider_dfst,
    provider_doc_unet,
    provider_open,
    provider_teacher,
    provider_traditional,
    provider_ui_unet,
)
from .base import KernelAdapter, get_provider, list_providers, register  # noqa: F401

__all__ = [
    "KernelAdapter",
    "get_provider",
    "list_providers",
    "register",
    "provider_teacher",
    "provider_dfst",
    "provider_open",
    "provider_doc_unet",
    "provider_ui_unet",
    "provider_traditional",
    "provider_daily_image",
    "provider_daily_photo_dfst",
    "provider_ai_gen",
    "provider_default_pipeline",
]
