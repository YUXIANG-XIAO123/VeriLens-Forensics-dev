"""内核适配层：统一的"检测内核"插槽（契约 v1 §2-§3）。

设计要点：
- 各内核（open_vmunet / doc_unet / ui_unet / traditional / daily_image）实现同一抽象接口
- 上层（编排/融合/前端）只依赖 get_provider / analyze 的统一返回 dict
- 任何内核失败都返回 status="failed" + 中文 message，绝不抛异常（Fail Gracefully）

对外文本（note / scope_note）统一过 `redact_paths()`：本机绝对路径不外露，只留相对名。
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

_ROOT = Path(__file__).resolve().parents[2]   # 仓库根（用于把绝对路径换成相对名）

_WIN_ABS = re.compile(r"[A-Za-z]:[\\/][^\s\"'<>|，。；;、）)\]】]*")
_POSIX_ABS = re.compile(r"(?<![\w.])/(?:[\w.\-\u4e00-\u9fff]+/)+[\w.\-\u4e00-\u9fff]*")

_REGISTRY: dict[str, type["KernelAdapter"]] = {}
# 默认内核优先级（get_provider() 无参时按此顺序取第一个 available）。
# daily_image（日常图片检测能力包）放在**末位**：它的 available() 只要有一个通道可用即为真，
# 放在前面会改变无参调用的默认行为，故仅作为可选项列出、不参与默认选择。
_PRIORITY = ("open_vmunet", "doc_unet", "ui_unet", "traditional", "daily_image")
# 内核清单的展示顺序（list_providers 用）。与 _PRIORITY 分开：
#   _PRIORITY 决定「无参 get_provider() 取谁」，_LIST_ORDER 决定「界面上列谁、按什么序」。
# 清单里包含不作为用户入口的内部内核（selectable=False），
#   用途是让前端能把「深度通道实际用的是谁」显示成中文标签，而不是裸 provider 名。
# ai_generated（整图 AI 生成鉴别）排在可选项首位：与其它内核并列展示，不参与默认选择。
_LIST_ORDER = ("ai_generated", "dfst", "open_vmunet", "doc_unet", "ui_unet",
               "traditional", "daily_image")


def _root_variants(extra_roots=()) -> list[str]:
    """项目根的各种写法（正斜杠 / 反斜杠），便于把绝对路径整段替换掉。"""
    out: list[str] = []
    for raw in (str(_ROOT),) + tuple(str(r) for r in (extra_roots or ())):
        if not raw:
            continue
        for variant in (raw, raw.replace("\\", "/"), raw.replace("/", "\\")):
            if variant and variant not in out:
                out.append(variant)
    return out


def _last_segment(text: str) -> str:
    """取路径末段名（`…/weights/ui_unet.pt` → `ui_unet.pt`）。"""
    parts = [p for p in re.split(r"[\\/]+", text.rstrip("\\/")) if p]
    return parts[-1] if parts else ""


def redact_paths(text: str, extra_roots=()) -> str:
    """对外文本脱敏：把本机绝对路径换成相对名，不泄露部署目录。

    - 项目根（正 / 反斜杠两种写法）→ 整段去掉，只留后面的相对部分；
    - 其余盘符路径（`X:\\…`）与以 `/` 开头的多段路径 → 末段名。

    中文标点、括号、句读一概不动；非字符串 / 空串原样返回（幂等）。
    """
    if not isinstance(text, str) or not text:
        return text
    out = text
    for root in _root_variants(extra_roots):
        for sep in ("\\", "/"):
            out = out.replace(root + sep, "")
        out = out.replace(root, "")
    out = _WIN_ABS.sub(lambda m: _last_segment(m.group(0)), out)
    out = _POSIX_ABS.sub(lambda m: _last_segment(m.group(0)), out)
    return out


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

    # 是否作为用户可选入口出现在内核下拉里（2026-11-16）。
    #   False = 内部内核：只被能力包调用，不从下拉中单列，避免「两个同域内核该选哪个」。
    #   仍会出现在 list_providers() 的返回里（带 selectable=False），
    #   供前端把深度通道来源显示成中文标签。
    selectable: bool = True

    # Issue #84（并入 #75）：适用域声明——由内核自己声明「适用什么 / 不适用什么」，
    #   经 list_providers() → /api/kernels 下发给前端展示；
    #   前端不得再硬编码 provider → 适用说明的映射表。
    #   空串 = 未登记适用范围（前端如实显示「未登记适用范围」，不猜测）。
    scope_note: str = ""

    # F09（2026-12）：该内核是否吃「判读参数」（深度权重 / 冲突阈值 / 超时）。
    #   False = 整图判定类内核：前端据此把参数台置灰、文案改写为「不适用」，
    #   并且请求体不带 params（避免给出「调了参数其实没用」的假象）。
    #   缺省 True：未知内核按「参数有效」处理，保守但不会误伤。
    accepts_params: bool = True

    def note(self) -> str:
        """可用性补充说明（可选）。空串 = 无补充。

        用于 `available()` 为真但能力不完整的场景——例如能力包只跑通了其中一个通道。
        前端把这段文字追加在「（…）」里，避免只显示一个没有限定的「可用」。
        """
        return ""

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
    """[{provider, label, available, scope_note, note, selectable, accepts_params}]。

    scope_note（Issue #84 / #75）：内核自述的适用域声明；前端据此显示
    「该内核适用什么」，不再维护本地硬编码映射表。

    selectable（2026-11-16）：False = 内部内核，前端不得放进下拉；
    但仍下发标签，供结果页把「深度通道用的是谁」显示为中文。

    accepts_params（F09）：该内核是否吃判读参数。前端据此置灰参数台 / 不带 params ——
    能力边界由后端声明，前端不硬编码 provider 名单。

    note / scope_note 一律过 `redact_paths()`：本机绝对路径不外露。
    """
    out = []
    for key in _LIST_ORDER:
        cls = _REGISTRY.get(key)
        if cls:
            inst = cls()
            out.append({"provider": key, "label": cls.label, "available": inst.available(),
                        "scope_note": redact_paths(cls.scope_note),
                        "note": redact_paths(inst.note()),
                        "selectable": getattr(cls, "selectable", True),
                        "accepts_params": bool(getattr(cls, "accepts_params", True))})
    return out
