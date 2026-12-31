# -*- coding: utf-8 -*-
"""证据解读（Q4）—— 纯函数，把已有字段译成「能不能用 / 下一步 / 不能推出什么」。

规格：`docs/证据解读_Q4_v0规格_20261030.md`（v1.2）
落地：2026-10-30，Issue #188 规格 → 本次实现。

## 边界（规格 §七，不得越过）
1. 不判真假、不推定损失与责任、不给处置建议；
2. 不把分数叫「置信度 / 概率」；「置信度」只用于**域识别**；
3. 不得由 `evidence_conflict` 反推通道来源 —— 只读 `final.final_channel`；
4. 任何分支都必须有非空 `limits`。

## 分支（11 支，按序命中即停）
```
1  final.status == "failed"            → unusable  两通道皆不可用
2  domain_match == "mismatched"        → unusable  域不匹配
3  domain_match == "uncertain"         → limited   域把握不足
4  kernel_maturity == "experimental"   → limited   实验性内核
5  final.status == "degraded"          → limited   传统通道不可用
6  mode == "traditional_fallback"      → limited   深度不可用、回退传统
7  conflict 且 final_channel 传统       → limited   冲突，最终分采用传统
8  conflict 且 final_channel 非传统     → limited   冲突，最终分未采用传统
9  score > 45                          → usable    达到判据
10 12 < score <= 45                    → limited   未达判据
11 score <= 12                         → usable    未发现线索
```
"""
from __future__ import annotations

from typing import Any

# 域代码 → 中文（与 app/services/domain_guess.py::DOMAIN_NAME 一致；
# 此处自带副本是为了让 forensics 不反向依赖 app 层）
_DOMAIN_TEXT = {
    "ui": "手机屏幕截图",
    "doc": "拍摄的文档 / 票据",
    "photo": "自然拍摄照片",
    "splice": "疑似拼接图像",
}

_CHANNEL_TEXT = {
    "deep": "深度通道",
    "traditional": "传统线索",
    "fused": "双通道加权",
}

_LOC_TEXT = {"deep": "深度通道", "traditional": "传统线索"}

# 「可用」的语义边界（规格 §四 / §七 第 9 条）
_SCOPE_NOTE = ("「可用」仅表示本次结果可用于辅助判断是否需要进一步核查，"
               "不代表可单独作为拒赔、处罚或其他处置依据。")

# 索取凭证的标准动作（复核人员视角，不提「向提交方再要一张截图」——
# 平台留存的首次上传件才有独立核验价值）
_ASK_EVIDENCE = ("建议拿原始文件与标出的区域对照核对；"
                 "本结果不能单独认定图像被修改。")


def _score(v: Any):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _fmt(v: Any, suffix: str = "") -> str:
    s = _score(v)
    return "—" if s is None else ("%g%s" % (s, suffix))


def _jpeg_flag(trad: dict) -> bool | None:
    meta = (trad or {}).get("meta") or {}
    v = meta.get("jpeg_history")
    if v is None:
        v = (trad or {}).get("jpeg_history")
    return bool(v) if isinstance(v, bool) else None


def build_reading(final: dict, deep: dict | None = None,
                  trad: dict | None = None,
                  interpretation: dict | None = None) -> dict:
    """生成 Q4 证据解读。

    参数均为 `run_analysis` 里已有的字段，不新增计算、不读模型。
    返回 {available, usability, headline, next_step, limits, basis, tech}。
    """
    final = final or {}
    deep = deep or {}
    trad = trad or {}
    interp = interpretation or {}

    score = _score(final.get("score"))
    status = final.get("status")
    mode = final.get("mode")
    conflict = bool(final.get("evidence_conflict"))
    channel = final.get("final_channel")
    loc = (final.get("localization") or {}).get("source")

    domain_match = interp.get("domain_match")
    maturity = interp.get("kernel_maturity")
    guess_domain = interp.get("guess_domain")
    guess_conf = interp.get("guess_confidence")

    tech = {
        "score": score,
        "band": final.get("risk_level"),
        "deep_score": _score(deep.get("score")),
        "trad_score": _score(trad.get("score")),
        "final_channel": channel,
        "localization_source": loc,
        "domain": guess_domain,
        "domain_conf": guess_conf,
        "kernel": interp.get("kernel_used") or deep.get("provider"),
        "kernel_maturity": maturity,
        "evidence_conflict": conflict,
        "jpeg_quant_table": _jpeg_flag(trad),
    }

    # ---------------------------------------------------------------- 分支 1
    if status == "failed" or score is None:
        return {
            "available": False,
            "usability": "unusable",
            "headline": "本次未取得可用的分析结果",
            "next_step": "该结果不能支持篡改判断，也不能排除篡改；若仍需判断，请按既有凭证核验流程处理。",
            "limits": ["两项检测都没有给出可用于解释的分数。"],
            "basis": [],
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 0（2026-11-25）
    #   整图 AI 生成鉴别（ai_generated）：只给图像级判断，不定位。
    #   该内核没有掩膜与区域，任何「改在哪」的措辞都不适用，故单列一支。
    if tech["kernel"] == "ai_generated":
        band = final.get("risk_level") or "未知"
        if score is None:
            verdict = "未取得可用的整图判断"
        elif score > 45:
            verdict = "整图存在 AI 生成迹象"
        elif score > 12:
            verdict = "整图判断不明确，介于实拍与生成之间"
        else:
            verdict = "未发现整图由 AI 生成的明显迹象"
        limits = [
            "该内核为整幅图像分类，不提供篡改区域定位；结果里没有红框与掩膜属于正常。",
            "分数只说明整图是否存在生成迹象，不说明局部拼接或局部重绘。",
            "需要指出改动位置时，请改用带定位功能的检测方法重测。",
        ]
        if maturity == "experimental":
            limits.insert(0, "该内核仍为实验性，引用其分数须同时给出检出率与样本量。")
        return {
            "available": True,
            "usability": "usable" if (score > 45 or score <= 12) else "limited",
            "headline": "%s（%s 分 · %s）" % (verdict, score, band),
            "next_step": "该结果用于判断整图性质；若关注局部改动，请另用定位类内核复核。",
            "limits": limits,
            "basis": [
                "通道：整图分类（%s），未运行传统四线索" % tech["kernel"],
                "分档：沿用站内 12 / 25 / 45 / 70 分档线",
            ],
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 2
    if domain_match == "mismatched":
        dom = _DOMAIN_TEXT.get(guess_domain, guess_domain or "未知")
        conf = "" if guess_conf is None else "，域识别置信度 %d%%" % round(float(guess_conf) * 100)
        return {
            "available": True,
            "usability": "unusable",
            "headline": "所选检测方法不适合这张图",
            "next_step": ("系统判断这张图属于「%s」%s，与所用方法不匹配。"
                          "请改选对应的检测方法重测，或直接人工核验。" % (dom, conf)),
            "limits": ["这次的分数不能用来判断是否改过。"],
            "basis": ["图片类型与所用检测方法不一致，分数不构成证据。"],
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 3
    if domain_match == "uncertain":
        return {
            "available": True,
            "usability": "limited",
            "headline": "无法确定这张图属于哪一类，结论只能作参考",
            "next_step": "换一种更匹配的检测方法重测，结果会更可靠；这次先当参考。",
            "limits": ["图片类型不确定，分数可能偏高或偏低。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 4
    if maturity == "experimental":
        return {
            "available": True,
            "usability": "limited",
            "headline": "这套方法还在试验阶段，结论只能作参考",
            "next_step": "只能当参考，不能单独拿来处理；要下结论请人工核对原始凭证。",
            "limits": ["这套方法还没有足够的测试数据来保证准不准。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 5
    if status == "degraded":
        return {
            "available": True,
            "usability": "limited",
            "headline": "检测不完整，本次只有一项结果可用",
            "next_step": "本次结果仅作参考；建议稍后重测，或直接核对原始文件。",
            "limits": ["本次只完成一项检测，缺少交叉对照，分数不能单独作为判断依据。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 6
    if mode == "traditional_fallback":
        return {
            "available": True,
            "usability": "limited",
            "headline": "检测不完整，本次结果仅供参考",
            "next_step": _ASK_EVIDENCE,
            "limits": ["位置和分数来自其中一项检测，缺少另一项对照。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 7
    if conflict and channel == "traditional":
        return {
            "available": True,
            "usability": "limited",
            "headline": "检测结果存在分歧，本次按其中一项给出分数",
            "next_step": _ASK_EVIDENCE,
            "limits": ["两项检测结果存在分歧，本次按其中一项给出分数。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 8
    if conflict:
        return {
            "available": True,
            "usability": "limited",
            "headline": "检测结果存在分歧，本次分数仅供参考",
            "next_step": "两项检测结论对不上，建议拿原始文件和标出的区域人工对照。",
            "limits": ["两项结果对不上，本次分数只作参考。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 9
    if score > 45:
        return {
            "available": True,
            "usability": "usable",
            "headline": "发现可疑迹象，建议进一步核查",
            "next_step": ("建议拿原始文件与标出的区域对照核查；"
                          "这个结果表示还需要进一步确认，不能认定图片已被改过。"),
            "limits": ["分数偏高不等于已经确认被修改，最终认定需人工核对。", _SCOPE_NOTE],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 10
    if score > 12:
        return {
            "available": True,
            "usability": "limited",
            "headline": "发现少量疑点，建议对照原图判断",
            "next_step": "建议对照原始文件核对后再判断；本次结果仅作参考，不能作为处理依据。",
            "limits": ["本次结果仅作参考，不能单独作为处理依据。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 11
    return {
        "available": True,
        "usability": "usable",
        "headline": "未发现明显改动迹象",
        "next_step": "可以结合其他材料判断；如需确认，请核对原始文件。",
        "limits": [
            "没发现明显改动，不代表一定没改过；建议结合原始文件和其他材料综合判断。",
            "在一组 12 对真实改图样本里，有 11 对能分出原图与改图；该比例只适用于那批样本，不代表本图的准确率。",
            _SCOPE_NOTE,
        ],
        "basis": _basis_basic(final, tech),
        "tech": tech,
    }


def _basis_basic(final: dict, tech: dict) -> list[str]:
    """本次相关依据（最多 3 条），不含任何全局性能数字。"""
    out = []
    out.append("融合分 %s（%s）；判据线 45（>45 为高，45 分整属中）"
               % (_fmt(tech.get("score")), tech.get("band") or "—"))
    out.append("深度 %s ／ 传统 %s；最终分取自%s"
               % (_fmt(tech.get("deep_score")), _fmt(tech.get("trad_score")),
                  _CHANNEL_TEXT.get(tech.get("final_channel"), "未知通道")))
    out.append("证据冲突：%s；定位取自%s"
               % ("是" if tech.get("evidence_conflict") else "否",
                  _LOC_TEXT.get(tech.get("localization_source"), "未知通道")))
    return out
