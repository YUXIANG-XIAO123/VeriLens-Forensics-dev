"""内核包：import 本包即完成三个内核的注册（契约 v1 §4）。

用法：
    from forensics.kernels import get_provider, list_providers
    kernel = get_provider("traditional")   # 或 get_provider() 取默认可用内核
    result = kernel.analyze("path/to/image.png")
"""
from . import (  # noqa: F401
    provider_daily_image,
    provider_doc_unet,
    provider_open,
    provider_teacher,
    provider_traditional,
)
from .base import KernelAdapter, get_provider, list_providers, register  # noqa: F401

__all__ = [
    "KernelAdapter",
    "get_provider",
    "list_providers",
    "register",
    "provider_teacher",
    "provider_open",
    "provider_doc_unet",
    "provider_traditional",
    "provider_daily_image",
]
