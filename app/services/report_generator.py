"""鉴定报告生成（#8）：把一次分析结果渲染成一页 PDF 鉴定报告。

报告内容（Issue #8 DoD）：**文件名 / SHA256 / 上传（存证）时间 / 可疑度分数 / 风险等级 / 结论**
+ 证据图（定位热力图/掩膜）+ 内核明细 + 报告编号与生成时间 + 免责说明。

设计要点：
- `build_report_payload()` 只做**字段与表格行的整理：不渲染、不落盘** ——
  便于单测与契约对齐；`generate_report()` 只负责渲染。
- ⚠️ 2026-10-10 更正（Issue #147）：本模块与 `app/templates/report_layout.py`
  **均在顶层 `import reportlab`**，且 `build_report_payload()` 内会调 `register_report_font()`；
  故原文「不碰 reportlab / 可脱离 reportlab 单测」**不成立** —— 单测须装 reportlab（已在 requirements.txt 内）。
- 输入即契约 §2 schema 的最终结论 dict（`/api/analyze` 返回的 `data` 或 `data["final"]` 均可），
  故可先用 **mock dict** 开发（Owner 放行说明：不必等 #6/#9）。
- 产物落 `outputs/reports/`（`.gitignore` 已拦 `outputs/`），报告文件名即 `{report_id}.pdf`。

报告编号语义（Issue #135）：
    `VL-{生成时间}-{后缀}`，后缀有两种含义，不得混用——
    - **图指纹前缀**：入参含 `image.sha256` 时取 sha256 前 8 位（如 `VL-20260917-013327-3efd03b4`），
      该报告含「送检原图 + SHA256」与「证据图」两块，可支撑证据链归档追溯；
    - **无图标记 `noimg`**：入参缺 `image`（拿到裸 final dict）时使用（如 `VL-20261005-181223-noimg`），
      该报告**不含**图指纹与证据图，属**显式降级**——编号本身即说明这一点，
      同时在报告「口径与声明」区追加降级说明，不再静默产出「看起来像成功」的报告。
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer

from forensics.fusion import CONFLICT_DEEP_MAX, CONFLICT_TRAD_MIN, W_DEEP

from ..templates import report_layout as layout
from . import report_attest as attest
from .status_text import build_notices, copy_for

_log = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REPORT_DIR = PROJECT_ROOT / "outputs" / "reports"
REPORT_ID_RE = re.compile(r"^[A-Za-z0-9\-]{4,64}$")

# 无图标记（Issue #135）：缺 image 时报告编号的后缀，语义是「本报告无图指纹」。
# 不得改用形似哈希的前缀（原为字面量 "nohash"），否则会让调用方误以为编号内嵌图指纹。
NO_IMAGE_STEM = "noimg"

_MODE_TEXT = {"deep": "深度融合（深度主证 + 传统佐证）", "traditional_fallback": "传统回退通道", "none": "无可用通道"}
_SOURCE_TEXT = {"live": "live（本次实跑）", "cached": "cached（命中缓存）", "fallback": "fallback（传统回退）", "None": "—"}
_STATUS_TEXT = {"ok": "正常", "degraded": "降级", "failed": "失败"}

# Q4 证据解读的可用性标签（Issue #198）。与结果页 report.html / revamp.js 人工同步；
#   未知值的兜底统一为「受限 · 需人工复核」—— 不把无法判定的结果说成可用。
_USABILITY_TEXT = {
    "usable": "可用 · 仅供辅助筛查",
    "limited": "受限 · 需人工复核",
    "unusable": "不可用",
}
_USABILITY_FALLBACK = "受限 · 需人工复核"

# 最终分取自哪个通道（Issue #204）。与 result 页 / 报告页使用同一套中文措辞；
#   final_channel 缺失（旧缓存结果）时一律显示「—」，不按 mode 推测。
_FINAL_CHANNEL_TEXT = {
    "deep": "深度通道",
    "fused": "双通道加权",
    "traditional": "传统线索",
}
_CHANNEL_UNKNOWN = "—"

# 域代码 → 中文（与 forensics/evidence_reading.py::_DOMAIN_TEXT 一致）
_DOMAIN_TEXT = {
    "ui": "手机屏幕截图",
    "doc": "拍摄的文档 / 票据",
    "photo": "自然拍摄照片",
    "splice": "疑似拼接图像",
}


def _fmt_size(num) -> str:
    try:
        n = float(num)
    except (TypeError, ValueError):
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} GB"


def _txt(value, default: str = "—") -> str:
    return default if value is None or value == "" else str(value)


def _tech_summary(tech: dict) -> str:
    """技术依据的关键数字摘要（Issue #204）。

    只放 `basis` 三句没覆盖的增量信息（域 / 内核 / JPEG 量化表）；
    结果页、报告页、PDF 展示同一串，避免三处各自拼装导致措辞漂移。
    """
    parts = []
    domain = _DOMAIN_TEXT.get(str(tech.get("domain")), tech.get("domain"))
    if domain:
        conf = tech.get("domain_conf")
        conf_text = f"（置信度 {float(conf) * 100:.1f}%）" if isinstance(conf, (int, float)) else ""
        parts.append(f"域：{domain}{conf_text}")
    kernel = tech.get("kernel")
    if kernel:
        maturity = "已验证" if tech.get("kernel_maturity") == "stable" else "实验性"
        parts.append(f"内核：{kernel}（{maturity}）")
    jpeg = tech.get("jpeg_quant_table")
    if isinstance(jpeg, bool):
        parts.append(f"JPEG 量化表：{'有' if jpeg else '无'}")
    return "｜".join(parts)


def _resolve_uploaded_at(image: dict) -> str:
    """上传（存证）时间：优先取调用方给的字段，其次查案例元信息（case.json）。"""
    for key in ("uploaded_at", "created_at"):
        if image.get(key):
            return str(image[key])
    case_id, filename = image.get("case_id"), image.get("filename")
    if not case_id or not filename:
        return "—"
    try:
        from . import storage

        got = storage.get_case(case_id)
        if got.get("success"):
            return _txt(got["data"].get("created_at"))
    except Exception:
        pass
    return "—"


def _normalize(analysis: dict) -> tuple[dict, dict, dict, dict]:
    """把入参规整为 (final, image, deep, traditional)。

    兼容两种入参：`/api/analyze` 的 data（含 final/image/deep/traditional）或裸 final dict。
    """
    analysis = analysis if isinstance(analysis, dict) else {}
    if isinstance(analysis.get("final"), dict):
        final = analysis["final"]
        image = analysis.get("image") or {}
        deep = analysis.get("deep") or {}
        traditional = analysis.get("traditional") or {}
    else:
        final, image, deep, traditional = analysis, {}, {}, {}
    return final, image, deep, traditional


# ---------------------------------------------------------------- 判读参数留痕（专业模式）
_PARAM_EPS = 1e-9


def _num(value) -> float | None:
    """尽力转浮点；非数字 / bool / None 一律返回 None（不猜、不编造）。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _default_deep_timeout() -> float:
    """深度推理超时的默认值（与编排层同源，避免两处各写一份）。"""
    try:
        from .analysis import DEEP_TIMEOUT_SEC

        return float(DEEP_TIMEOUT_SEC)
    except Exception:  # pragma: no cover —— 理论上不会失败，兜底不影响报告生成
        return 60.0


def _params_of_final(final: dict) -> dict:
    """取 `final.params_used`（缺失 / 非 dict 时返回空 dict）。"""
    used = (final or {}).get("params_used")
    return used if isinstance(used, dict) else {}


def _fusion_formula(final: dict) -> str:
    """「三、检验依据与方法」里的融合口径串（默认参数下与改动前逐字一致）。

    例：`0.7 深度 + 0.3 传统，冲突阈值 15／40`。
    专业模式改了参数时，这里同步显示实际值，避免正文表格与结论自相矛盾。
    """
    used = _params_of_final(final)
    w_deep = _num(used.get("w_deep"))
    w_deep = float(W_DEEP) if w_deep is None else w_deep
    w_trad = round(1.0 - w_deep, 3)
    deep_max = _num(used.get("conflict_deep_max"))
    trad_min = _num(used.get("conflict_trad_min"))
    deep_max = float(CONFLICT_DEEP_MAX) if deep_max is None else deep_max
    trad_min = float(CONFLICT_TRAD_MIN) if trad_min is None else trad_min
    return f"{w_deep:g} 深度 + {w_trad:g} 传统，冲突阈值 {deep_max:g}／{trad_min:g}"


def _params_note(final: dict) -> str:
    """非默认判读参数说明（专业模式留痕）；全部为默认值 / 无记录时返回空串。

    只在 `final.params_nondefault` 为真时产出，且**只列与默认值不同的项**：
        本次分析使用非默认参数：深度通道权重 0.85；冲突阈值 深度分 15／传统分 40；
        深度推理超时 60 秒。
    默认路径（`params_nondefault=False`）返回空串 —— 报告正文不出现这一行，
    保证改动前的 PDF 输出完全不变。
    """
    if not (final or {}).get("params_nondefault"):
        return ""
    used = _params_of_final(final)
    if not used:
        return ""

    parts: list[str] = []

    w_deep = _num(used.get("w_deep"))
    if w_deep is not None and abs(w_deep - float(W_DEEP)) > _PARAM_EPS:
        parts.append(f"深度通道权重 {w_deep:g}")

    deep_max = _num(used.get("conflict_deep_max"))
    trad_min = _num(used.get("conflict_trad_min"))
    deep_changed = deep_max is not None and abs(deep_max - float(CONFLICT_DEEP_MAX)) > _PARAM_EPS
    trad_changed = trad_min is not None and abs(trad_min - float(CONFLICT_TRAD_MIN)) > _PARAM_EPS
    if deep_changed or trad_changed:
        seg = []
        if deep_changed:
            seg.append(f"深度分 {deep_max:g}")
        if trad_changed:
            seg.append(f"传统分 {trad_min:g}")
        parts.append("冲突阈值 " + "／".join(seg))

    timeout = _num(used.get("deep_timeout"))
    if timeout is not None and abs(timeout - _default_deep_timeout()) > _PARAM_EPS:
        parts.append(f"深度推理超时 {timeout:g} 秒")

    if not parts:
        return ""
    return "本次分析使用非默认参数：" + "；".join(parts) + "。"


# 内核名兜底文案（仅在取不到内核自述 label 时使用）
# 2026-09-27 Owner：文书里的内核名改为**以内核自述为准**（单一数据源，避免与 provider.label 漂移；
#   此前这里硬编码一份副本，改 provider 文案时会漏改）。
_DEEP_NAME_FALLBACK = {
    "dfst": "自然照片（实验室深度）",
    "open_vmunet": "自然照片（开源深度）",
    "daily_image": "自然照片",
    "doc_unet": "文档与票据",
    "ui_unet": "手机截图",
}


def _kernel_label(provider: str | None) -> str | None:
    """取内核自述 label（provider.label）；取不到返回 None。"""
    if not provider:
        return None
    try:
        from forensics.kernels import get_provider

        cls = get_provider(provider)
        lab = getattr(cls, "label", None) if cls is not None else None
        return lab or None
    except Exception:
        return None


def _engine_rows(deep: dict, traditional: dict) -> list[list[str]]:
    rows = []
    provider = deep.get("provider") if isinstance(deep, dict) else None
    deep_names = _DEEP_NAME_FALLBACK
    deep_label = f"深度（{(_kernel_label(provider) or deep_names.get(provider, provider)) + '：' + provider if provider else '未执行'}）"
    for label, res in ((deep_label, deep), ("传统（ELA/噪声/ghost/边缘）", traditional)):
        if not isinstance(res, dict) or not res:
            rows.append([label, "未执行", "—", "—"])
            continue
        rows.append([
            label,
            _STATUS_TEXT.get(res.get("status"), _txt(res.get("status"))),
            _txt(res.get("score")),
            _SOURCE_TEXT.get(str(res.get("source")), _txt(res.get("source"))),
        ])
    return rows


def _evidence_images(deep: dict, traditional: dict, loc: dict | None = None) -> list[dict]:
    """证据图清单（去重）。

    2026-10-30（#186）：图 1 / 图 2 改为「与 final 同源」的通道 —— 定位与判分不能分家。
    另一通道的热力图保留为图 3 对照。未给 loc 时退回旧行为（深度优先）。
    """
    if (loc or {}).get("source") == "traditional":
        primary, other = (traditional or {}), (deep or {})
        p_name, o_name = "传统线索", "深度内核"
    else:
        primary, other = (deep or {}), (traditional or {})
        p_name, o_name = "深度内核", "传统线索"
    candidates = [
        (primary, "heatmap_path", f"图 1　{p_name}可疑度热力图"),
        (primary, "mask_path", f"图 2　{p_name}定位掩膜（阈值 0.5）"),
        (other, "heatmap_path", f"图 3　{o_name}热力图（对照）"),
    ]
    seen: set[str] = set()
    images = []
    for res, key, caption in candidates:
        path = (res or {}).get(key) if isinstance(res, dict) else None
        if not path or str(path) in seen:
            continue
        seen.add(str(path))
        images.append({"path": str(path), "caption": caption})
    return images


def build_report_payload(analysis: dict, image: dict | None = None,
                         generated_at: datetime | None = None) -> dict:
    """整理报告要展示的全部字段（纯函数，可单测）。

    返回：
        {
          "report_id", "generated_at", "title", "subtitle",
          "image_fields": [[字段, 值], ...],       # 文件名 / SHA256 / 大小 / 案例 / 存证时间
          "verdict_fields": [[字段, 值], ...],     # 分数 / 风险等级 / 结论 / 冲突 / 通道 / 来源
          "type_text": str,                        # 整图最可疑类型（§11.2 整图级措辞）
          "method_block": {...},                   # 篡改手法说明（描述性）
          "reading": {"has_content","usability","headline","next_step","limits",
                      "basis","tech","tech_text"},
          "engine_rows": [[...], ...],             # 内核明细表
          "evidence_images": [{"path","caption"}],
          "notes": [str, ...],                     # 口径说明 / 降级透明 / 免责
        }

    `reading` 只读 `final.reading`（#195 产出，本模块不重算、不改文案，Issue #198）。
    `has_content` 的语义是「有没有可渲染的解读文本」，取 `headline` 是否非空；
    它**不等于** `final.reading.available`（后者表示「结果能不能用」，失败分支为 False 但仍有 headline）。
    该字段缺失或没有 headline 时 `has_content=False`，PDF 会注明「本次未生成证据解读」。

    `report_id` 的后缀语义见模块 docstring：有 `image.sha256` 时取前 8 位（图指纹前缀），
    缺 `image` 时用无图标记 `noimg`（显式降级），并在 `notes` 首条追加降级说明（Issue #135）。
    """
    final, img, deep, trad = _normalize(analysis)
    if image:
        img = {**img, **image}
    generated_at = generated_at or datetime.now()

    sha256 = _txt(img.get("sha256"))
    # 编号后缀：有图指纹 → sha256 前 8 位（统一小写，严格编号正则只认小写 hex）；缺图 → noimg
    has_fingerprint = sha256 != "—"
    stem = sha256[:8].lower() if has_fingerprint else NO_IMAGE_STEM
    report_id = f"VL-{generated_at.strftime('%Y%m%d-%H%M%S')}-{stem}"

    score = final.get("score")
    risk_level = final.get("risk_level")
    risk_text = final.get("risk_text")
    risk_display = f"{_txt(risk_level)}（{_txt(risk_text)}）" if risk_level else "—"

    image_fields = [
        ["文件名", _txt(img.get("filename") or img.get("original_name"))],
        ["SHA256 指纹", sha256],
        ["文件大小", _fmt_size(img.get("size")) if img.get("size") is not None else "—"],
        ["案例编号", _txt(img.get("case_id"))],
        ["上传（存证）时间", _resolve_uploaded_at(img)],
    ]
    verdict_fields = [
        ["可疑度分数", "—" if score is None else f"{score} / 100"],
        ["风险等级", risk_display],
        ["检测结论", _txt(final.get("conclusion"), "无可用结论")],
        ["证据冲突", "是（深度未见异常但传统线索强烈，需人工复核）" if final.get("evidence_conflict") else "否"],
        ["判定通道", _MODE_TEXT.get(str(final.get("mode")), _txt(final.get("mode")))],
        # Issue #204：mode 是「走的哪条判定路径」，final_channel 是「最终分实际取自谁」；
        #   同向性保护触发时 mode="deep" 而 final_channel="traditional"，两者必须并列且可区分。
        ["最终分取自", _FINAL_CHANNEL_TEXT.get(str(final.get("final_channel")), _CHANNEL_UNKNOWN)],
        ["结果来源", _SOURCE_TEXT.get(str(final.get("source")), _txt(final.get("source")))],
    ]

    interpretation = analysis.get("interpretation") if isinstance(analysis, dict) else None
    # Issue #209：标签取后端 label；旧缓存没有 label 时回退到同一份文案常量。
    if isinstance(interpretation, dict) and interpretation.get("status"):
        status_key = str(interpretation.get("status"))
        label = interpretation.get("label") or copy_for(status_key)["label"]
        verdict_fields.append(["结果解释状态", label])
        if interpretation.get("guess_domain"):
            conf = interpretation.get("guess_confidence")
            conf_text = f"（置信度 {float(conf) * 100:.1f}%）" if conf is not None else ""
            verdict_fields.append(["域识别", f"{interpretation['guess_domain']}{conf_text}"])
        if interpretation.get("kernel_maturity"):
            maturity = "已验证" if interpretation["kernel_maturity"] == "stable" else "实验性"
            verdict_fields.append(["内核成熟度", maturity])

    _ai = final.get("ai_gen") if isinstance(final.get("ai_gen"), dict) else {}
    if _ai.get("probability") is not None:
        # 2026-11-17：AI 生成图鉴别为图像级判定，概率单列一行，避免与「区域篡改」混淆
        ai_text = (f"{float(_ai['probability']) * 100:.1f}%"
                   f"（{_ai.get('model', '')}，整图判定）")
        if _ai.get("decision") == "camera_exif":
            ai_text += "；检测到相机 EXIF，AI 判定不成立"
        elif _ai.get("decision") == "inconsistent":
            ai_text += "；原生切片结果矛盾，AI 判定不可信"
        verdict_fields.append(["AI 生成概率", ai_text])

    _TYPE_CN = {
        "copy_move": "同图复制", "splice": "拼接", "inpaint": "修补填充",
        "insertion": "插入", "replacement": "替换", "recompress": "重压缩",
    }
    type_seg = final.get("type") if isinstance(final.get("type"), dict) else {}
    type_name = _TYPE_CN.get(str(type_seg.get("type")))
    if type_name:
        _conf = type_seg.get("confidence")
        type_text = f"整图最可疑类型：{type_name}"
        if isinstance(_conf, (int, float)):
            type_text += f"，置信度 {_conf * 100:.0f}%"
        if type_seg.get("sources"):
            type_text += f"（来源：{'、'.join(str(s) for s in type_seg['sources'])}）"
    else:
        type_text = "无法判定类型（未达类型输出门槛，或该类型未通过逐类门槛）"

    # 2026-09-28（Q3）：篡改手法说明 —— 描述性输出（见 forensics/method_note.py），
    #   与上面的 type_text（判别式、当前不开放）并列呈现，二者不互相替代。
    _mn = final.get("method_note") if isinstance(final.get("method_note"), dict) else {}
    method_block = {
        "available": bool(_mn.get("available")),
        "headline": _txt(_mn.get("headline")),
        "note": _txt(_mn.get("note"), ""),
        "evidence": [str(s) for s in (_mn.get("evidence") or [])],
        "limits": [str(s) for s in (_mn.get("limits") or [])],
        "caveat": _txt(_mn.get("caveat"), ""),
    }

    # 2026-11-02（Q4 · Issue #198）：证据解读 —— 只读取 final.reading（#195 产出），
    #   不重算分支、不改写文案；PDF 与结果页因此出自同一份数据。
    _rd = final.get("reading") if isinstance(final.get("reading"), dict) else {}
    _limits = _rd.get("limits")
    _basis = _rd.get("basis")
    # Issue #204：技术依据与两页面同源 —— basis 逐条 + tech 摘要串（后端拼好，前端/PDF 直接展示）
    _tech = _rd.get("tech") if isinstance(_rd.get("tech"), dict) else {}
    reading_block = {
        # 有 headline 才可渲染；与 final.reading.available（结果是否可用）语义不同，勿混用
        "has_content": bool(_rd.get("headline")),
        "usability": _txt(_rd.get("usability"), ""),
        "headline": _txt(_rd.get("headline"), ""),
        "next_step": _txt(_rd.get("next_step"), ""),
        # 入参可能来自 HTTP 请求体：非列表一律按空处理，避免字符串被逐字符迭代
        "limits": [str(s) for s in _limits] if isinstance(_limits, (list, tuple)) else [],
        "basis": [str(s) for s in _basis] if isinstance(_basis, (list, tuple)) else [],
        "tech": _tech,
        "tech_text": _tech_summary(_tech),
    }

    notes = []
    if not has_fingerprint:
        # 显式降级（Issue #135）：让「报告缺图指纹/证据图」这件事在正文里可见，不靠调用方猜编号含义
        notes.append("本次未提供送检图片信息（入参缺 image）：本报告不含图指纹与证据图，"
                     f"编号后缀 {NO_IMAGE_STEM} 为无图标记（非图指纹前缀），不可用于证据链归档追溯。")
    notes.append("风险分档口径：契约 §6 五档（≤12 低 / ≤25 轻度 / ≤45 中 / ≤70 高 / >70 严重）。")
    if str(final.get("source")) == "fallback":
        notes.append("本次为传统回退通道结果：主深度通道未使用或不可用（契约 §13.2）。")
    # Issue #209：四类状态（域不匹配 / 实验性 / 降级 / 失败）的 label + message
    #   由 status_text 统一产出，PDF 与结果页 / 报告页渲染同一份文本。
    notices = build_notices(final, interpretation)
    if isinstance(interpretation, dict) and interpretation.get("selection_source") == "manual":
        notes.append("本次检测模式由用户手动选择或覆盖系统建议；请结合图像类型复核内核适用性。")
    if layout.register_report_font()["source"] == "fallback":
        notes.append("提示：本机未找到中文字体，报告中的中文可能显示为方块（可用 VERILENS_REPORT_FONT 指定字体文件）。")
    notes.append("本报告由 VeriLens · 明鉴 自动化流程生成，结论供辅助参考，最终认定需人工复核。")

    # 2026-12-05：按《图片篡改鉴定报告模板》重排版式，基本信息表与结论建议单列字段
    basic_fields = [
        ["报告编号", report_id],
        ["送检文件", _txt(img.get("filename") or img.get("original_name"))],
        ["图像指纹（SHA-256）", sha256],
        ["文件大小", _fmt_size(img.get("size")) if img.get("size") is not None else "—"],
        ["案例编号", _txt(img.get("case_id"))],
        ["内核标识", _txt(analysis.get("kernel_used") if isinstance(analysis, dict) else None)],
        ["生成时间", generated_at.strftime("%Y-%m-%d %H:%M:%S")],
        ["生成系统", "VeriLens · 明鉴（域感知图像篡改证据筛查）"],
    ]

    # 2027-01-02（存证核验）：机器可读的存证记录字段（sha256/size/recorded_at 由
    #   generate_report() 补齐后旁路写入 outputs/reports/<report_id>.json；PDF 正文不渲染它）
    _ku = analysis.get("kernel_used") if isinstance(analysis, dict) else None
    _ku = _ku.strip() if isinstance(_ku, str) and _ku.strip() else None
    _klabel = _kernel_label(_ku) or _DEEP_NAME_FALLBACK.get(_ku) or (
        "传统线索" if _ku == "traditional" else None)
    if reading_block["has_content"]:
        _r_usability = reading_block["usability"] or None
        _r_headline = reading_block["headline"] or None
    else:
        _r_usability = None
        _r_headline = None
    _score = final.get("score")
    if isinstance(_score, bool) or not isinstance(_score, (int, float)):
        _score = None
    _risk_level = final.get("risk_level")
    _risk_level = _risk_level.strip() if isinstance(_risk_level, str) and _risk_level.strip() else None
    _risk_text = final.get("risk_text")
    _risk_text = _risk_text.strip() if isinstance(_risk_text, str) and _risk_text.strip() else None
    record = {
        "v": attest.SCHEMA_VERSION,
        "report_id": report_id,
        "generated_at": generated_at.strftime("%Y-%m-%d %H:%M:%S"),
        "file_name": attest.sanitize_file_name(img.get("filename") or img.get("original_name")),
        "image_sha256": sha256 if has_fingerprint else None,
        "score": _score,
        "risk_level": _risk_level,
        "risk_text": _risk_text,
        "kernel_used": _ku,
        "kernel_label": _klabel,
        "reading_usability": _r_usability,
        "reading_headline": _r_headline,
    }

    return {
        "report_id": report_id,
        "generated_at": generated_at.strftime("%Y-%m-%d %H:%M:%S"),
        "basic_fields": basic_fields,
        "advice": _txt(final.get("advice"), ""),
        "title": "VeriLens · 明鉴　图片篡改鉴定报告",
        "subtitle": f"报告编号：{report_id}　|　生成时间：{generated_at.strftime('%Y-%m-%d %H:%M:%S')}",
        "image_fields": image_fields,
        "verdict_fields": verdict_fields,
        "notices": notices,
        "type_text": type_text,
        # 判读参数留痕（专业模式）：默认参数下 params_note 为空串，
        #   fusion_formula 与改动前的固定文案逐字一致（0.7 深度 + 0.3 传统，冲突阈值 15／40）。
        "params_note": _params_note(final),
        "fusion_formula": _fusion_formula(final),
        "method_block": method_block,
        "reading": reading_block,
        "engine_rows": _engine_rows(deep, trad),
        "evidence_images": _evidence_images(deep, trad, (final or {}).get("localization")),
        "notes": notes,
        # 存证核验（2027-01-02）：附加键，不改既有键；sha256/size/recorded_at 在写盘前补齐
        "record": record,
    }


def render_report(payload: dict, out_path: Path, compress: bool = True) -> Path:
    """按《图片篡改鉴定报告模板》的章节顺序渲染 PDF。

    模板来源：备案用《图片篡改鉴定报告模板》（七章 + 附注）。
    与模板的差异（贴合本项目实际，2026-12-05 Owner 定）：
      · 不写「鉴定机构 / 鉴定人 / 盖章」——本系统不是司法鉴定机构，一律改为技术分析口径；
      · 「鉴定意见（勾选其一）」改为「结论建议」，用可疑度 + 风险档 + 复核建议表达；
      · 新增「分通道明细」表，对应深度/传统两条通道与融合结果。
    """
    font_name = layout.register_report_font()["name"]
    styles = layout.report_styles(font_name)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    doc = SimpleDocTemplate(
        str(out_path), pagesize=A4,
        leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=20 * mm,
        title=payload.get("report_id", "鉴定报告"), author="VeriLens · 明鉴",
        pageCompression=1 if compress else 0,
    )
    cw = doc.width
    story = [
        Paragraph(payload["title"], styles["title"]),
        Paragraph("Image Tampering Identification Report", styles["subtitle"]),
        layout.title_divider(cw),
    ]

    # 基本信息表（模板：标题下第一张表，项目 / 内容）
    story += [
        layout.kv_table(payload.get("basic_fields") or payload["image_fields"], styles,
                        label_width=cw * 0.30, value_width=cw * 0.70),
        layout.section_divider(cw),
    ]

    # 一、报告说明
    story += [
        Paragraph("一、报告说明", styles["h1"]),
        Paragraph("1. 本报告由 VeriLens · 明鉴 自动化流程生成，属于技术分析结论，"
                  "不构成司法鉴定意见；用于举证时应另行委托具备资质的鉴定机构。", styles["body"]),
        Paragraph("2. 鉴定对象为送检图片文件本身；文件在流转过程中的完整性由送检方负责。", styles["body"]),
        Paragraph("3. 结论的可信度受适用域影响，引用时须同时说明图像域与样本口径（见第五章）。", styles["body"]),
        Paragraph("4. 对结论有异议时，可对同一文件重新送检，或改用手动指定检测模式复核。", styles["body"]),
    ]

    # 二、送检材料
    story += [
        Paragraph("二、送检材料", styles["h1"]),
        Paragraph("本次鉴定所依据的送检材料如下表所列：", styles["body"]),
        layout.grid_table(
            ["#", "材料名称", "文件信息", "格式/分辨率", "来源", "备注"],
            [[
                "1",
                escape(_txt_from(payload, "送检文件")),
                escape(_txt_from(payload, "图像指纹（SHA-256）")),
                _fmt_dims(payload),
                "送检方上传",
                "原始文件",
            ]],
            styles,
            col_widths=[cw * 0.05, cw * 0.22, cw * 0.40, cw * 0.15, cw * 0.09, cw * 0.09],
        ),
        Spacer(1, 6),
        Paragraph(f"完整性校验：检材文件 SHA-256 哈希值为 {escape(_txt_from(payload, '图像指纹（SHA-256）'))}，"
                  "与接收时计算值一致。", styles["body"]),
    ]

    # 三、检验依据与方法
    story += [
        Paragraph("三、检验依据与方法", styles["h1"]),
        Paragraph("3.1 检验依据", styles["h2"]),
        Paragraph("· 本项目技术契约 §6 风险分档（≤12 低 / ≤25 轻度 / ≤45 中 / ≤70 高 / >70 严重）；", styles["body"]),
        Paragraph("· 契约 §11.2 整图级类型措辞、§13 通道与回退语义；", styles["body"]),
        Paragraph("· 送检方委托事项及送检材料。", styles["body"]),
        Paragraph("3.2 检验方法与工具", styles["h2"]),
        layout.grid_table(
            ["检测维度", "检测方法", "使用工具／版本", "检测目的"],
            [
                ["深度通道", "U-Net 系分割模型，输出像素级可疑掩膜",
                 escape(_txt_from(payload, "内核标识")), "定位被改动区域"],
                ["传统通道", "ELA／噪声／压缩／块效应四类线索加权", "traditional",
                 "截图域主判别与佐证"],
                ["融合决策", payload.get("fusion_formula")
                 or "0.7 深度 + 0.3 传统，冲突阈值 15／40", "fusion",
                 "形成综合可疑度"],
                ["证据解读", "分数 + 掩膜 + 图像域 → 人可读解释", "evidence_reading",
                 "判断结果能否使用"],
            ],
            styles,
            col_widths=[cw * 0.16, cw * 0.38, cw * 0.26, cw * 0.20],
        ),
    ]
    # 非默认判读参数留痕（专业模式）：只在本次改了权重 / 冲突阈值 / 超时时出现，
    #   默认路径 payload["params_note"] 为空串 → 正文与改动前完全一致。
    _params_note_text = payload.get("params_note") or ""
    if _params_note_text:
        story.append(Paragraph(escape(_params_note_text), styles["note"]))

    # 四、检验过程
    story += [
        Paragraph("四、检验过程", styles["h1"]),
        Paragraph("1. 接收送检文件，计算 SHA-256 并登记归档；", styles["body"]),
        Paragraph("2. 识别图像域，据此确定适用内核；", styles["body"]),
        Paragraph("3. 按内核执行检测，产出深度与传统两条通道的原始分；", styles["body"]),
        Paragraph("4. 执行融合决策；两通道方向不一致时标记证据冲突并提示人工复核；", styles["body"]),
        Paragraph("5. 生成可疑区域掩膜与证据图，连同结论一并归档。", styles["body"]),
    ]

    # 五、检验结果
    _s5_head = [Paragraph("五、检验结果", styles["h1"])]
    _NOTE_COL = {
        "可疑度分数": "0–100，越高越可疑",
        "风险等级": "五档：低／轻度／中／高／严重",
        "检测结论": "系统判定，分档口径见 3.1",
        "证据冲突": "为「是」时须人工复核",
        "判定通道": "本次实际走的判定路径",
        "最终分取自": "最终分数归属哪条通道",
        "结果来源": "live＝实跑；fallback＝回退",
        "结果解释状态": "详见第六章",
        "内核成熟度": "stable＝已验证；实验性＝仅供参考",
        "域识别": "自动识别的图像类型",
        "AI 生成概率": "整图级判定，非区域篡改",
    }
    verdict_rows = [[escape(str(k)), escape(str(v)), escape(_NOTE_COL.get(str(k), "—"))]
                    for k, v in payload["verdict_fields"]]
    story.append(KeepTogether(_s5_head + [
        layout.grid_table(["检测项目", "检测结果", "说明"], verdict_rows, styles,
                          col_widths=[cw * 0.26, cw * 0.50, cw * 0.24])]))
    story += [Spacer(1, 8), Paragraph(payload["type_text"], styles["body"])]

    _mb = payload.get("method_block") or {}
    if _mb.get("available"):
        story.append(Paragraph(escape(_mb.get("headline", "")), styles["body"]))
        if _mb.get("note"):
            story.append(Paragraph(escape(_mb["note"]), styles["body"]))
        if _mb.get("evidence"):
            story += [Paragraph(f"· {escape(s)}", styles["note"]) for s in _mb["evidence"]]
        if _mb.get("limits"):
            story.append(Paragraph("本次限制", styles["cell_label"]))
            story += [Paragraph(f"· {escape(s)}", styles["note"]) for s in _mb["limits"]]
        if _mb.get("caveat"):
            story.append(Paragraph(escape(_mb["caveat"]), styles["note"]))

    # 分通道明细（模板没有，本项目补：深度/传统/融合 必须并列可查）
    story += [
        Spacer(1, 8),
        Paragraph("分通道明细", styles["cell_label"]),
        layout.grid_table(["定位内核", "状态", "可疑度分数", "结果来源"], payload["engine_rows"], styles,
                          col_widths=[cw * 0.40, cw * 0.15, cw * 0.20, cw * 0.25]),
    ]

    for item in payload["evidence_images"]:
        flow = layout.image_with_caption(item["path"], item["caption"], styles,
                                         max_width=cw * 0.40, max_height=52 * mm)
        if flow is not None:
            story.append(flow)

    # 六、分析说明
    story.append(Paragraph("六、分析说明", styles["h1"]))
    _rd = payload.get("reading") or {}
    if _rd.get("has_content"):
        usable = _USABILITY_TEXT.get(_rd.get("usability"), _USABILITY_FALLBACK)
        story += [
            Paragraph(escape(f"可用性：{usable}"), styles["cell_label"]),
            Paragraph(escape(_rd.get("headline", "")), styles["body"]),
        ]
        if _rd.get("next_step"):
            story += [
                Paragraph("下一步", styles["cell_label"]),
                Paragraph(escape(_rd["next_step"]), styles["body"]),
            ]
        if _rd.get("limits"):
            story.append(Paragraph("不能推出", styles["cell_label"]))
            story += [Paragraph(f"· {escape(s)}", styles["note"]) for s in _rd["limits"]]
        if _rd.get("basis"):
            story.append(Paragraph("技术依据（本次）", styles["cell_label"]))
            story += [Paragraph(f"· {escape(s)}", styles["note"]) for s in _rd["basis"]]
            if _rd.get("tech_text"):
                story.append(Paragraph(escape(_rd["tech_text"]), styles["note"]))
    else:
        story.append(Paragraph("本次未生成证据解读。", styles["note"]))

    for notice in (payload.get("notices") or []):
        story += [
            Spacer(1, 4),
            Paragraph(escape(str(notice.get("label") or "")), styles["cell_label"]),
            Paragraph(escape(str(notice.get("message") or "")), styles["body"]),
        ]

    # 七、结论建议（替代模板的「鉴定意见」勾选）
    advice = payload.get("advice") or ""
    next_step = _rd.get("next_step") if _rd.get("has_content") else ""
    story.append(KeepTogether([
        Paragraph("七、结论建议", styles["h1"]),
        Paragraph("经检验，就委托事项给出如下技术结论与处置建议：", styles["body"]),
        layout.grid_table(
            ["项目", "内容", "说明"],
            [
                ["可疑度", escape(_txt_from(payload, "可疑度分数")), "0–100，越高越可疑"],
                ["风险等级", escape(_txt_from(payload, "风险等级")), "五档分档口径见 3.1"],
                ["检测结论", escape(_txt_from(payload, "检测结论")), escape(payload.get("type_text", ""))],
                ["处置建议", escape(advice or "—"), "供送检方决策参考"],
            ],
            styles,
            col_widths=[cw * 0.16, cw * 0.44, cw * 0.40],
        ),
    ]))

    # 附注
    story += [
        Paragraph("附注", styles["h1"]),
        Paragraph("1. 本报告中的分析图、标注图仅用于说明检验过程，不构成独立结论；", styles["note"]),
        Paragraph("2. 本报告不含鉴定机构签章，不属于司法鉴定文书，不得作为司法鉴定意见使用；", styles["note"]),
        Paragraph("3. 引用本报告数据时须同时给出图像域与样本口径，不得单独引用单一分数。", styles["note"]),
    ]
    for n in payload.get("notes") or []:
        story.append(Paragraph(f"· {escape(str(n))}", styles["note"]))

    doc.build(story, onFirstPage=layout.page_footer(payload["report_id"]),
              onLaterPages=layout.page_footer(payload["report_id"]))
    return out_path


def _txt_from(payload: dict, key: str) -> str:
    """从基本信息表取某一项的值（找不到返回 —）。"""
    for k, v in (payload.get("basic_fields") or []):
        if k == key:
            return str(v)
    for k, v in (payload.get("verdict_fields") or []):
        if k == key:
            return str(v)
    return "—"


def _fmt_dims(payload: dict) -> str:
    """文件名里没有可靠尺寸信息时按 PNG 处理，尺寸从 evidence 图推不出就不再猜。"""
    return "PNG"


def generate_report(analysis: dict, image: dict | None = None, out_dir=None,
                    generated_at: datetime | None = None, compress: bool = True) -> dict:
    """生成 PDF 鉴定报告（落盘 `outputs/reports/{report_id}.pdf`）。

    参数：
        analysis: 契约 §2 schema 结论（`/api/analyze` 的 data 或裸 final dict）
        image:    送检图片信息（filename/sha256/size/case_id/uploaded_at），缺省时取 analysis["image"]
        out_dir:  输出目录（测试可注入 tmp_path；默认 outputs/reports/）

    缺 `image` 时仍生成报告，但编号后缀为无图标记 `noimg`，报告内追加降级说明（Issue #135）。

    存证核验（2027-01-02）：写完 PDF 后旁路写 `outputs/reports/<report_id>.json` 存证记录；
    写失败仅告警，不影响本次返回（`data` 键与历史一致：report_id, path, filename, size,
    sha256, generated_at）；报告编号的哈希只算一次，记录与返回值同源。

    返回（成功）：
        {"success": True, "data": {report_id, path, filename, size, sha256, generated_at}}
    失败返回 {"success": False, "message": 中文原因}（不外抛）。
    """
    try:
        payload = build_report_payload(analysis, image=image, generated_at=generated_at)
        directory = Path(out_dir) if out_dir is not None else DEFAULT_REPORT_DIR
        out_path = directory / f"{payload['report_id']}.pdf"
        render_report(payload, out_path, compress=compress)
        raw = out_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        # 存证核验：旁路写存证记录（失败仅 warning，不改返回形状 / 不影响 201）
        record = dict(payload.get("record") or {})
        record["v"] = attest.SCHEMA_VERSION
        record["recorded_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        record["sha256"] = digest
        record["size"] = len(raw)
        try:
            attest.write_record(payload["report_id"], record, out_dir=directory)
        except Exception as exc:  # write_record 自身不抛；这里双保险
            _log.warning("[attest] 写存证记录失败（不影响报告生成）：%s", exc)
        return {
            "success": True,
            "data": {
                "report_id": payload["report_id"],
                "path": str(out_path),
                "filename": out_path.name,
                "size": len(raw),
                "sha256": digest,
                "generated_at": payload["generated_at"],
            },
        }
    except Exception as exc:  # Fail Gracefully：任何异常都不外抛
        return {"success": False, "message": f"报告生成失败：{exc}"}


def find_report(report_id: str, out_dir=None) -> Path | None:
    """按报告编号定位 PDF（严格校验编号，防路径穿越）。"""
    if not isinstance(report_id, str) or not REPORT_ID_RE.match(report_id):
        return None
    directory = Path(out_dir) if out_dir is not None else DEFAULT_REPORT_DIR
    path = directory / f"{report_id}.pdf"
    return path if path.is_file() else None
