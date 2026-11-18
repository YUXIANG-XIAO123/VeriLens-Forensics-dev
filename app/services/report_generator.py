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
import re
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from ..templates import report_layout as layout
from .status_text import build_notices, copy_for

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


# 内核名兜底文案（仅在取不到内核自述 label 时使用）
# 2026-09-27 Owner：文书里的内核名改为**以内核自述为准**（单一数据源，避免与 provider.label 漂移；
#   此前这里硬编码一份副本，改 provider 文案时会漏改）。
_DEEP_NAME_FALLBACK = {
    "open_vmunet": "自然照片（实拍图）· 开源深度内核",
    "doc_unet": "文档 / 票据（手机拍摄）· 自研内核（实验性）",
    "ui_unet": "手机截图（转账 / 订单 / 账单）· 自研内核",
    "teacher_dfstunet": "研究内核（未启用）· 自研",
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
    # 编号后缀：有图指纹 → sha256 前 8 位；缺图 → 无图标记 noimg（显式降级，见模块 docstring #135）
    has_fingerprint = sha256 != "—"
    stem = sha256[:8] if has_fingerprint else NO_IMAGE_STEM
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

    # 2026-11-17：「默认选项」两级流水线——报告要写清这次是「AI 生成直接出结论」
    #   还是「未判为 AI 生成 → 转 DFST 定位」，否则用户无法判断分数来自哪一级。
    _pipe = final.get("pipeline") if isinstance(final.get("pipeline"), dict) else {}
    if _pipe.get("note"):
        verdict_fields.append(["判定路径", _txt(_pipe["note"])])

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

    _loc = final.get("localization") if isinstance(final.get("localization"), dict) else {}
    location_text = _txt(_loc.get("region_text"), "")
    if location_text:
        # 2026-11-17：把「哪里被改了」直接写进结论区，不让用户只看图自己猜
        verdict_fields.append(["可疑区域位置", location_text])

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

    return {
        "report_id": report_id,
        "generated_at": generated_at.strftime("%Y-%m-%d %H:%M:%S"),
        "title": "VeriLens · 明鉴　图片篡改鉴定报告",
        "subtitle": f"报告编号：{report_id}　|　生成时间：{generated_at.strftime('%Y-%m-%d %H:%M:%S')}",
        "image_fields": image_fields,
        "verdict_fields": verdict_fields,
        "notices": notices,
        "type_text": type_text,
        "location_text": location_text,
        "method_block": method_block,
        "reading": reading_block,
        "engine_rows": _engine_rows(deep, trad),
        "evidence_images": _evidence_images(deep, trad, (final or {}).get("localization")),
        "notes": notes,
    }


def render_report(payload: dict, out_path: Path, compress: bool = True) -> Path:
    """把 payload 渲染为 PDF（返回写入路径）。"""
    font_name = layout.register_report_font()["name"]
    styles = layout.report_styles(font_name)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    doc = SimpleDocTemplate(
        str(out_path), pagesize=A4,
        leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=20 * mm,
        title=payload.get("report_id", "鉴定报告"), author="VeriLens · 明鉴",
        pageCompression=1 if compress else 0,
    )
    content_width = doc.width
    story = [
        Paragraph(payload["title"], styles["title"]),
        Paragraph(payload["subtitle"], styles["subtitle"]),
        layout.title_divider(content_width),
        Paragraph("一、送检图片信息", styles["h1"]),
        layout.kv_table([[k, v] for k, v in payload["image_fields"]], styles,
                        label_width=content_width * 0.28, value_width=content_width * 0.72),
        layout.section_divider(content_width),
        Paragraph("二、鉴定结论", styles["h1"]),
        layout.kv_table([[k, v] for k, v in payload["verdict_fields"]], styles,
                        label_width=content_width * 0.28, value_width=content_width * 0.72),
        Spacer(1, 6),
        Paragraph(payload["type_text"], styles["body"]),
    ]

    # 2026-11-17：定位结论 —— 直接回答「改在哪里」（区域清单由深度内核产出）
    if payload.get("location_text"):
        story += [
            Spacer(1, 4),
            Paragraph("改在哪（定位结论）", styles["cell_label"]),
            Paragraph(escape(payload["location_text"]), styles["body"]),
        ]

    # Issue #209：四类状态提示（域不匹配 / 实验性 / 降级 / 失败）。
    #   文本与结果页 / 报告页同源（payload["notices"]），此处只排版，不改写。
    for notice in (payload.get("notices") or []):
        story += [
            Spacer(1, 4),
            Paragraph(escape(str(notice.get("label") or "")), styles["cell_label"]),
            Paragraph(escape(str(notice.get("message") or "")), styles["body"]),
        ]

    # 2026-09-28（Q3）：篡改手法说明（描述性）。文本经 XML 转义后再进 Paragraph，
    #   避免证据串里的 "<" "&" 被 reportlab 当作标记解析而报错。
    _mb = payload.get("method_block") or {}
    if _mb.get("available"):
        story += [
            Spacer(1, 4),
            Paragraph("篡改手法说明（倾向性描述，非认定）", styles["cell_label"]),
            Paragraph(escape(_mb.get("headline", "")), styles["body"]),
        ]
        if _mb.get("note"):
            story.append(Paragraph(escape(_mb["note"]), styles["body"]))
        if _mb.get("evidence"):
            story.append(Paragraph("证据要点", styles["cell_label"]))
            story += [Paragraph(f"· {escape(s)}", styles["note"]) for s in _mb["evidence"]]
        if _mb.get("limits"):
            story.append(Paragraph("本次限制", styles["cell_label"]))
            story += [Paragraph(f"· {escape(s)}", styles["note"]) for s in _mb["limits"]]
        if _mb.get("caveat"):
            story.append(Paragraph(escape(_mb["caveat"]), styles["note"]))

    for item in payload["evidence_images"]:
        # 半幅宽 + 高度上限：证据图不占满整页，报告整体控制在 1-2 页
        flow = layout.image_with_caption(item["path"], item["caption"], styles,
                                         max_width=content_width * 0.46, max_height=62 * mm)
        if flow is not None:
            story.append(flow)

    # 2026-11-02（Q4 · Issue #198）：证据解读 —— 三段式（能不能用 / 下一步 / 不能推出什么）。
    #   文案全部来自 final.reading（#195），此处只做排版，不改写、不推断；
    #   缺失时如实注明，不产出「看起来像成功」的空节。
    story.append(Paragraph("三、证据解读", styles["h1"]))
    _rd = payload.get("reading") or {}
    if _rd.get("has_content"):
        usable = _USABILITY_TEXT.get(_rd.get("usability"), _USABILITY_FALLBACK)
        story += [
            Paragraph(escape(f"可用性：{usable}"), styles["cell_label"]),
            Paragraph(escape(_rd.get("headline", "")), styles["body"]),
            Paragraph("下一步", styles["cell_label"]),
            Paragraph(escape(_rd.get("next_step", "")), styles["body"]),
        ]
        if _rd.get("limits"):
            story.append(Paragraph("不能推出", styles["cell_label"]))
            story += [Paragraph(f"· {escape(s)}", styles["note"]) for s in _rd["limits"]]
        # Issue #204：技术依据与两页面同源 —— basis 逐条，tech 用后端拼好的摘要串
        if _rd.get("basis"):
            story.append(Paragraph("技术依据（本次）", styles["cell_label"]))
            story += [Paragraph(f"· {escape(s)}", styles["note"]) for s in _rd["basis"]]
            if _rd.get("tech_text"):
                story.append(Paragraph(escape(_rd["tech_text"]), styles["note"]))
    else:
        story.append(Paragraph("本次未生成证据解读。", styles["note"]))

    story += [
        Paragraph("四、定位内核明细", styles["h1"]),
        layout.grid_table(["定位内核", "状态", "可疑度分数", "结果来源"],
                          payload["engine_rows"], styles,
                          col_widths=[content_width * 0.40, content_width * 0.15,
                                      content_width * 0.20, content_width * 0.25]),
        Spacer(1, 10),
        Paragraph("五、口径与声明", styles["h1"]),
    ]
    story += [Paragraph(f"· {n}", styles["note"]) for n in payload["notes"]]

    doc.build(story, onFirstPage=layout.page_footer(payload["report_id"]),
              onLaterPages=layout.page_footer(payload["report_id"]))
    return out_path


def generate_report(analysis: dict, image: dict | None = None, out_dir=None,
                    generated_at: datetime | None = None, compress: bool = True) -> dict:
    """生成 PDF 鉴定报告（落盘 `outputs/reports/{report_id}.pdf`）。

    参数：
        analysis: 契约 §2 schema 结论（`/api/analyze` 的 data 或裸 final dict）
        image:    送检图片信息（filename/sha256/size/case_id/uploaded_at），缺省时取 analysis["image"]
        out_dir:  输出目录（测试可注入 tmp_path；默认 outputs/reports/）

    缺 `image` 时仍生成报告，但编号后缀为无图标记 `noimg`，报告内追加降级说明（Issue #135）。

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
        return {
            "success": True,
            "data": {
                "report_id": payload["report_id"],
                "path": str(out_path),
                "filename": out_path.name,
                "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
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
