"""老师 DFST-UNet 内核（契约 v1 §4）：Gear 2 优先路径。

状态：占位 —— 权重未拿到/未配置时 available() 恒 False。
拿到老师权重+模型定义后，由 Issue #5（周子健，Owner 肖宇翔定接口）实现接入。
⚠️ 未发表论文代码与权重一律不入库（.gitignore），路径走本地 config_local.py。
"""
from __future__ import annotations

from .base import KernelAdapter, register


@register
class TeacherDFSTuner(KernelAdapter):
    provider = "teacher_dfstunet"
    label = "老师 DFST-UNet（自研 SOTA，Gear 2）"
    # Issue #84/#75：如实声明——未启用即无适用域实测数据
    scope_note = "研究内核（未启用）：权重未接入，暂无适用域实测数据"

    def available(self) -> bool:
        # TODO(#5 + Gear2)：本地权重配置就绪后返回 True
        return False

    def analyze(self, image_path: str) -> dict:
        return {
            "provider": self.provider,
            "status": "failed",
            "message": "DFST-UNet 内核未配置（权重待老师提供，属 Gear 2 升级项）。系统已自动使用其他可用内核。",
            "score": None,
            "mask_path": None,
            "heatmap_path": None,
            "overlay_path": None,
            "type_hint": None,
            "elapsed_ms": 0,
            "meta": {},
        }
