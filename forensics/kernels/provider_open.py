"""开源深度内核（契约 v1 §4）：VM-UNetV2 等开源篡改定位模型。

状态：占位 —— available() 恒 False，返回"未就绪"提示。
由 Issue #5（周子健）实现真实接入：权重加载、预处理、推理、mask 输出。
权重文件一律不入库（.gitignore），路径走本地配置。
"""
from __future__ import annotations

from .base import KernelAdapter, register


@register
class OpenVMUNet(KernelAdapter):
    provider = "open_vmunet"
    label = "开源深度内核（VM-UNetV2）"

    def available(self) -> bool:
        # TODO(#5)：探测权重/环境就绪后返回 True
        return False

    def analyze(self, image_path: str) -> dict:
        return {
            "provider": self.provider,
            "status": "failed",
            "message": "深度内核未就绪：权重/环境未配置（见 Issue #5）。系统已自动使用传统取证内核。",
            "score": None,
            "mask_path": None,
            "heatmap_path": None,
            "overlay_path": None,
            "type_hint": None,
            "elapsed_ms": 0,
            "meta": {},
        }
