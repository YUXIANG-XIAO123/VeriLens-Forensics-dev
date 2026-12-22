# -*- coding: utf-8 -*-
"""Q4 证据解读：11 分支守护测试（规格 v1.2）。

守护点：
  ① 11 支各自可触发，四段字段非空
  ② 45 分整落分支 10（中档），不以「达到判据」表述
  ③ 分支 7 / 8 不可互换（冲突两态）
  ④ 不可用分支不含「建议核查 / 可疑」等引导词
  ⑤ 分支 11 不出现「存在漏检」表述，且写明「有效区分 11/12」
  ⑥ usable 分支的 limits 必须含「可用 = 辅助判断」的语义边界
  ⑦ tech 依赖 final_channel，不由 evidence_conflict 反推
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forensics.evidence_reading import build_reading  # noqa: E402

GUIDE_WORDS = ("建议核查", "可疑", "高度疑似")


def _interp(**kw):
    base = {"domain_match": "matched", "kernel_maturity": "stable",
            "guess_domain": "ui", "guess_confidence": 0.95, "kernel_used": "ui_unet"}
    base.update(kw)
    return base


def _final(**kw):
    base = {"score": 0.0, "status": "ok", "mode": "deep", "evidence_conflict": False,
            "final_channel": "deep", "risk_level": "低",
            "localization": {"source": "deep"}}
    base.update(kw)
    return base


def _all_text(r):
    return " ".join([r["headline"], r["next_step"]] + list(r["limits"]))


def _assert_shape(r):
    assert r["usability"] in ("usable", "limited", "unusable")
    assert r["headline"] and r["next_step"]
    assert isinstance(r["limits"], list) and r["limits"]
    assert all(isinstance(x, str) and x.strip() for x in r["limits"])
    assert isinstance(r["tech"], dict)


# ------------------------------------------------------------------ 11 支
def test_branch1_failed():
    r = build_reading(_final(status="failed", score=None), {}, {}, _interp())
    _assert_shape(r)
    assert r["usability"] == "unusable"
    assert r["available"] is False
    assert not any(w in _all_text(r) for w in GUIDE_WORDS)


def test_branch2_mismatched():
    r = build_reading(_final(score=70.0), {}, {}, _interp(domain_match="mismatched"))
    _assert_shape(r)
    assert r["usability"] == "unusable"
    assert "不适合" in r["headline"]
    assert "域识别置信度" in r["next_step"]
    assert not any(w in _all_text(r) for w in GUIDE_WORDS)


def test_branch3_uncertain():
    r = build_reading(_final(score=70.0), {}, {}, _interp(domain_match="uncertain"))
    _assert_shape(r)
    assert r["usability"] == "limited"
    assert "无法确定" in r["headline"]


def test_branch4_experimental():
    r = build_reading(_final(score=70.0), {}, {}, _interp(kernel_maturity="experimental"))
    _assert_shape(r)
    assert r["usability"] == "limited"
    assert "试验" in r["headline"]
    # 无该类评测证据时不得编造数字
    assert "检出率" not in _all_text(r)


def test_branch5_degraded():
    r = build_reading(_final(score=50.0, status="degraded"), {}, {}, _interp())
    _assert_shape(r)
    assert r["usability"] == "limited"
    assert "只有模型检测出分" in r["headline"]


def test_branch6_fallback():
    r = build_reading(_final(score=52.0, mode="traditional_fallback",
                             final_channel="traditional",
                             localization={"source": "traditional"}), {}, {}, _interp())
    _assert_shape(r)
    assert r["usability"] == "limited"
    assert "模型检测这次不可用" in r["headline"]


def test_branch7_conflict_traditional():
    r = build_reading(_final(score=46.0, evidence_conflict=True,
                             final_channel="traditional",
                             localization={"source": "traditional"}), {}, {}, _interp())
    _assert_shape(r)
    assert r["usability"] == "limited"
    assert "最终分按规则检测结果给出" in r["headline"]


def test_branch8_conflict_not_traditional():
    r = build_reading(_final(score=3.0, evidence_conflict=True,
                             final_channel="deep",
                             localization={"source": "deep"}), {}, {}, _interp())
    _assert_shape(r)
    assert r["usability"] == "limited"
    assert "不采用规则检测结果" in r["headline"]


def test_branch9_above_threshold():
    r = build_reading(_final(score=46.0, risk_level="高"), {}, {}, _interp())
    _assert_shape(r)
    assert r["usability"] == "usable"
    assert "45 分复核判据" in r["headline"]
    assert "高置信" not in _all_text(r)


def test_branch10_boundary_45_is_mid():
    """45 分整属「中」档 —— 必须落分支 10，不得按达标讲。"""
    r = build_reading(_final(score=45.0, risk_level="中"), {}, {}, _interp())
    _assert_shape(r)
    assert r["usability"] == "limited"
    assert "未达复核判据" in r["headline"]
    assert "中" in r["headline"]


def test_branch10_mid_range():
    r = build_reading(_final(score=30.0, risk_level="中"), {}, {}, _interp())
    assert r["usability"] == "limited"
    assert "未达复核判据" in r["headline"]


def test_branch11_low():
    r = build_reading(_final(score=0.0), {}, {}, _interp())
    _assert_shape(r)
    assert r["usability"] == "usable"
    assert "未发现达到判据" in r["headline"]
    text = " ".join(r["limits"])
    assert "有效区分" in text
    assert "存在漏检" not in text          # 不得说「存在漏检」
    assert "原图本身已过线" in text


# ------------------------------------------------------------------ 其他约束
def test_branch7_and_8_not_interchangeable():
    a = build_reading(_final(score=46.0, evidence_conflict=True,
                             final_channel="traditional",
                             localization={"source": "traditional"}), {}, {}, _interp())
    b = build_reading(_final(score=46.0, evidence_conflict=True,
                             final_channel="deep",
                             localization={"source": "deep"}), {}, {}, _interp())
    assert a["headline"] != b["headline"]
    assert a["limits"] != b["limits"]


def test_source_comes_from_final_channel_not_conflict():
    """冲突但 final_channel=deep → 依据里的来源必须是深度，不能写传统。"""
    r = build_reading(_final(score=3.0, evidence_conflict=True,
                             final_channel="deep",
                             localization={"source": "deep"}), {}, {}, _interp())
    basis = " ".join(r["basis"])
    assert "最终分取自深度通道" in basis


def test_usable_branches_carry_scope_note():
    for r in (build_reading(_final(score=46.0), {}, {}, _interp()),
              build_reading(_final(score=0.0), {}, {}, _interp())):
        assert r["usability"] == "usable"
        assert any("辅助判断是否需要进一步核查" in x for x in r["limits"])


def test_tech_fields_present():
    r = build_reading(
        _final(score=51.9, risk_level="高", evidence_conflict=True,
               final_channel="traditional", localization={"source": "traditional"}),
        {"status": "ok", "score": 0.0},
        {"status": "ok", "score": 51.9, "meta": {"jpeg_history": True}},
        _interp())
    t = r["tech"]
    for k in ("score", "band", "deep_score", "trad_score", "final_channel",
              "localization_source", "domain", "domain_conf", "kernel",
              "kernel_maturity", "evidence_conflict", "jpeg_quant_table"):
        assert k in t
    assert t["final_channel"] == "traditional"
    assert t["jpeg_quant_table"] is True


def test_failed_result_has_no_basis():
    r = build_reading(_final(status="failed", score=None), {}, {}, _interp())
    assert r["basis"] == []


def test_ai_generated_branch_states_no_localization():
    """整图判定内核：解读必须说明「不提供定位」，且给出三条边界。2026-11-25"""
    from forensics.evidence_reading import build_reading

    final = {
        "score": 0.0,
        "risk_level": "低",
        "status": "ok",
        "mode": "deep",
        "final_channel": "deep",
        "localization": {"basis": "图像级分类，无掩膜", "boxes": []},
    }
    rd = build_reading(final, {"score": 0.0}, {}, {"kernel_used": "ai_generated"})

    assert rd["available"] is True
    assert rd["usability"] == "usable"
    assert "整幅图像分类" in " ".join(rd["limits"])
    assert any("不说明局部" in x for x in rd["limits"])
    assert "定位" in rd["next_step"]


def test_ai_generated_high_score_is_flagged():
    from forensics.evidence_reading import build_reading

    final = {"score": 88.0, "risk_level": "严重", "status": "ok", "mode": "deep",
             "final_channel": "deep", "localization": {"basis": "图像级分类，无掩膜"}}
    rd = build_reading(final, {"score": 88.0}, {}, {"kernel_used": "ai_generated"})

    assert rd["usability"] == "usable"
    assert "AI 生成" in rd["headline"]


def test_ai_generated_branch_states_no_localization():
    """整图判定内核：解读必须说明「不提供定位」，且给出三条边界。2026-11-25"""
    from forensics.evidence_reading import build_reading

    final = {
        "score": 0.0,
        "risk_level": "低",
        "status": "ok",
        "mode": "deep",
        "final_channel": "deep",
        "localization": {"basis": "图像级分类，无掩膜", "boxes": []},
    }
    rd = build_reading(final, {"score": 0.0}, {}, {"kernel_used": "ai_generated"})

    assert rd["available"] is True
    assert rd["usability"] == "usable"
    assert "整幅图像分类" in " ".join(rd["limits"])
    assert any("不说明局部" in x for x in rd["limits"])
    assert "定位" in rd["next_step"]


def test_ai_generated_high_score_is_flagged():
    from forensics.evidence_reading import build_reading

    final = {"score": 88.0, "risk_level": "严重", "status": "ok", "mode": "deep",
             "final_channel": "deep", "localization": {"basis": "图像级分类，无掩膜"}}
    rd = build_reading(final, {"score": 88.0}, {}, {"kernel_used": "ai_generated"})

    assert rd["usability"] == "usable"
    assert "AI 生成" in rd["headline"]
