"""内核适配层：统一的"检测内核"插槽（契约 v1 §2-§3）。

设计要点：
- 三个内核（teacher_dfstunet / open_vmunet / traditional）实现同一抽象接口
- 上层（编排/融合/前端）只依赖 get_provider / analyze 的统一返回 dict
- 任何内核失败都返回 status="failed" + 中文 message，绝不抛异常（Fail Gracefully）
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

_REGISTRY: dict[str, type["KernelAdapter"]] = {}
# 默认内核优先级（get_provider() 无参时按此顺序取第一个 available）。
# daily_image（日常图片检测能力包）放在**末位**：它的 available() 只要有一个通道可用即为真，
# 放在前面会改变无参调用的默认行为，故仅作为可选项列出、不参与默认选择。
# dfst（老师 DFST-UNet 真实权重）保守放在 traditional 之前、**不占**默认深度位：
#   是否让它成为默认深度内核属开放问题（文档 §9 Q6），需 Owner 确认后再前置。
# default_pipeline（「默认选项」两级流水线，2026-11-17）放在最前：它是产品语义上的
#   首选模式（先 Swin-B 判 AI 生成，未命中再转 DFST），且只在两个子内核都可用时才 available，
#   不会在缺权重的环境里抢占默认。
_PRIORITY = ("default_pipeline", "teacher_dfstunet", "open_vmunet", "doc_unet", "ui_unet",
             "dfst", "traditional", "daily_image", "daily_photo_dfst", "ai_generated")


class KernelAdapter(ABC):
    """定位内核统一适配接口。实现类必须设置 provider 与 label。"""

    provider: str = "base"
    label: str = ""

    # 2026-09-19 Owner：内核成熟度声明（由内核自己声明，不由编排层猜）。
    #   "stable"       已在目标域上有实测指标（含负样本验证）
    #   "experimental" 可用但泛化未完成 / 尚未做负样本验证
    #   用于结果页与报告页的「解释状态」——experimental 的内核结果会被标注为实验性。
    maturity: str = "experimental"

    # 建议使用该内核的图像域（供 domain_match 判定）。空串表示不参与。
    domain: str = ""

    # Issue #84（并入 #75）：适用域声明——由内核自己声明「适用什么 / 不适用什么」，
    #   经 list_providers() → /api/kernels 下发给前端展示；
    #   前端不得再硬编码 provider → 适用说明的映射表。
    #   空串 = 未登记适用范围（前端如实显示「未登记适用范围」，不猜测）。
    scope_note: str = ""

    @abstractmethod
    def available(self) -> bool:
        """检查权重/依赖是否就绪（启动时调用，供前端展示可用内核）。"""

    @abstractmethod
    def analyze(self, image_path: str) -> dict:
        """返回统一 schema dict：
        {provider, status: ok|degraded|failed, message, score(0-100)|None,
         mask_path|None, heatmap_path|None, overlay_path|None,
         type_hint|None, elapsed_ms, meta}
        内部捕获所有异常，失败时 status="failed" + 中文 message。
        """


def register(cls: type["KernelAdapter"]) -> type["KernelAdapter"]:
    """注册内核类（provider 属性作为键）。"""
    _REGISTRY[cls.provider] = cls
    return cls


def get_provider(name: Optional[str] = None) -> Optional[KernelAdapter]:
    """按名取内核；name 为 None 时按优先级取第一个 available 的内核，
    兜底返回 traditional（始终可用）。"""
    if name:
        cls = _REGISTRY.get(name)
        return cls() if cls else None
    for key in _PRIORITY:
        cls = _REGISTRY.get(key)
        if cls:
            inst = cls()
            if inst.available():
                return inst
    cls = _REGISTRY.get("traditional")
    return cls() if cls else None


def list_providers() -> list[dict]:
    """[{provider, label, available, scope_note}]，供前端内核选择与状态展示。

    scope_note（Issue #84 / #75）：内核自述的适用域声明；前端据此显示
    「该内核适用什么」，不再维护本地硬编码映射表。
    """
    out = []
    for key in _PRIORITY:
        cls = _REGISTRY.get(key)
        if cls:
            inst = cls()
            out.append({"provider": key, "label": cls.label, "available": inst.available(),
                        "scope_note": cls.scope_note})
    return out
