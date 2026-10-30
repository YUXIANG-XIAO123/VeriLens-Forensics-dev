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
_ASK_EVIDENCE = ("建议核对平台留存的首次上传文件及订单 / 支付记录，与标注区域比对；"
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
            "limits": ["两条通道均未产出可用于解释的分数。"],
            "basis": [],
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 2
    if domain_match == "mismatched":
        dom = _DOMAIN_TEXT.get(guess_domain, guess_domain or "未知")
        conf = "" if guess_conf is None else "，域识别置信度 %d%%" % round(float(guess_conf) * 100)
        return {
            "available": True,
            "usability": "unusable",
            "headline": "当前域识别与所选内核不匹配",
            "next_step": ("该图被判为「%s」%s，当前执行的内核与其适用域不一致；"
                          "请改选适配内核重测，或按人工核验处理。" % (dom, conf)),
            "limits": ["不要依据本次分数作篡改判断。"],
            "basis": ["域识别结果与内核实跑不一致，本次分数不构成证据。"],
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 3
    if domain_match == "uncertain":
        return {
            "available": True,
            "usability": "limited",
            "headline": "图像域识别把握不足，结果解释受限",
            "next_step": "可改选内核重测以取得更明确的解释框架；本次结果仅作参考。",
            "limits": ["域不确定时，分数的适用范围无法保证。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 4
    if maturity == "experimental":
        return {
            "available": True,
            "usability": "limited",
            "headline": "该内核仍处实验阶段，结果解释受限",
            "next_step": "结果仅作参考，不单独作为处置依据；如需结论，请配合原始凭证人工核验。",
            "limits": ["该内核的评测证据尚不足以对外承诺检出与误报水平。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 5
    if status == "degraded":
        return {
            "available": True,
            "usability": "limited",
            "headline": "传统通道本次不可用，仅单通道出分",
            "next_step": "结果仅作参考；如需交叉印证，请在环境恢复后重跑，或按人工核验处理。",
            "limits": ["单通道结果缺少交叉印证，分数的解释框架不完整。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 6
    if mode == "traditional_fallback":
        return {
            "available": True,
            "usability": "limited",
            "headline": "深度通道本次不可用，分数来自传统线索",
            "next_step": _ASK_EVIDENCE,
            "limits": ["定位与分数均来自传统线索，不含深度通道的独立印证。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 7
    if conflict and channel == "traditional":
        return {
            "available": True,
            "usability": "limited",
            "headline": "两条通道线索不一致，最终分采用传统线索",
            "next_step": _ASK_EVIDENCE,
            "limits": ["深度通道未达到提示线；最终分不代表模型「看到了」改动。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 8
    if conflict:
        return {
            "available": True,
            "usability": "limited",
            "headline": "两条通道线索不一致，最终分未采用传统线索",
            "next_step": "建议人工复核两条通道的证据图，并结合原始凭证判断。",
            "limits": ["冲突仅为提示，本次最终分不是由传统线索决定的。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 9
    if score > 45:
        return {
            "available": True,
            "usability": "usable",
            "headline": "达到本系统 45 分复核判据的图像线索",
            "next_step": ("建议索取平台留存的首次上传文件及订单 / 支付记录，与标注区域比对；"
                          "本结果支持「需要进一步核查」，不支持「已确认修改」。"),
            "limits": ["技术线索不等于改图事实，最终认定需人工复核。", _SCOPE_NOTE],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 10
    if score > 12:
        band = final.get("risk_level") or "中"
        return {
            "available": True,
            "usability": "limited",
            "headline": "存在线索，未达复核判据（当前档位：%s）" % band,
            "next_step": "与原始凭证交叉核对后再判断；复核动作不因争议金额大小而调整。",
            "limits": ["未达判据，不构成处置依据。"],
            "basis": _basis_basic(final, tech),
            "tech": tech,
        }

    # ---------------------------------------------------------------- 分支 11
    return {
        "available": True,
        "usability": "usable",
        "headline": "未发现达到判据的技术线索",
        "next_step": "可结合其他证据判断；如需确认，请索取原始文件。",
        "limits": [
            "未检出不等于未修改。在一组 12 对真实 PS 改价样本中，形成有效区分的结果为 11/12；"
            "其中一张原图本身已过线，故不计入有效检出（该批 12 张改图均过线，不存在被漏检的改图）。"
            "该结果仅适用于该批样本和传统线索路径，不代表本图的判断概率或总体检出率。",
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
