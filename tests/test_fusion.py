"""融合决策层测试（Issue #6 / 契约 §6、§11.2、§13）。

覆盖契约 §8 要求的三条路径（ok+同向 / ok+冲突 / failed 回退）+ 边界与防御式分支：
- §6 加权 0.7/0.3 与四舍五入
- §6 同向性检查（深度 <15 且传统 ≥40 → 以传统为准 + evidence_conflict）
- §6 规则 2：深度 degraded/failed → traditional_fallback
- §6 风险分档五档边界（<=12 / <=25 / <=45 / <=70 / >70）
- §11.2 type 段裁决（深度优先 / 深度未知取传统 / 冲突取 unknown）
- §13 source 语义（deep 透传 live/cached；降级置 fallback；失败置 None）
- 防御：两路皆不可用、传统不可用、入参缺字段不抛异常
- 反假绿：融合只消费已聚合的 score，不重算 heatmap（§12 唯一聚合不在本层）

运行：pytest tests/test_fusion.py -q
"""
import numpy as np
import pytest
from forensics.fusion import (
    W_DEEP,
    W_TRAD,
    fuse,
    risk_band,
)


def _kernel(score=80.0, status="ok", source="live", type_hint="unknown", provider="open_vmunet",
            message="深度内核分析完成"):
    return {
        "provider": provider,
        "status": status,
        "message": message,
        "score": score,
        "mask_path": None,
        "heatmap_path": None,
        "overlay_path": None,
        "type_hint": type_hint,
        "elapsed_ms": 1234,
        "source": source,
        "meta": {},
    }


def _trad(score=60.0, status="ok", regions=1, type_hint=None, message="传统取证线索分析完成"):
    """契约 §5 的 traditional 结果 dict（run_traditional 返回）。"""
    return {
        "heatmap": np.zeros((8, 8), dtype=np.float32),
        "maps": {},
        "score": score,
        "regions": regions,
        "status": status,
        "message": message,
        "type_hint": type_hint,
    }


# ---------------------------------------------------------------- 路径 1：同向
def test_same_direction_uses_weighted_sum():
    r = fuse(_kernel(score=80.0), _trad(score=60.0))
    assert r["score"] == round(W_DEEP * 80.0 + W_TRAD * 60.0) == 74
    assert r["mode"] == "deep"
    assert r["status"] == "ok"
    assert r["evidence_conflict"] is False
    assert r["source"] == "live"
    assert r["risk_level"] == "严重"          # 74 > 70
    assert r["risk_text"] == "严重风险"
    assert r["conclusion"]                    # 一句可直接展示的中文结论
    assert r["detail"]["weights"] == {"deep": 0.7, "traditional": 0.3}


def test_weighted_sum_rounding_matches_contract():
    # 契约 §6：final = round(0.7·k + 0.3·t)
    r = fuse(_kernel(score=33.0), _trad(score=48.0))
    assert r["score"] == round(0.7 * 33.0 + 0.3 * 48.0) == round(37.5)
    assert r["mode"] == "deep"


# ---------------------------------------------------------------- 路径 2：冲突
def test_conflict_uses_traditional_and_flags():
    # 深度 <15 且传统 >=40 → final = trad.score，evidence_conflict=True
    r = fuse(_kernel(score=10.0), _trad(score=50.0))
    assert r["score"] == 50.0
    assert r["evidence_conflict"] is True
    # 2026-11-19：结论句只由分数档位决定，冲突不再替换成技术描述句
    assert r["conclusion"] == "存在明显改动。"
    assert r["advice"] == "建议不作为直接凭证。"
    assert r["mode"] == "deep"
    assert r["risk_level"] == "高"            # 45 < 50 <= 70
    assert any("证据冲突" in n for n in r["detail"]["notes"])


def test_conflict_boundaries_are_inclusive():
    # 深度 =15 不算「未见异常」；传统 =40 才算「强烈」
    assert fuse(_kernel(score=15.0), _trad(score=40.0))["evidence_conflict"] is False
    assert fuse(_kernel(score=14.9), _trad(score=39.9))["evidence_conflict"] is False
    assert fuse(_kernel(score=14.9), _trad(score=40.0))["evidence_conflict"] is True


# ------------------------------------------------------------ 路径 3：失败回退
def test_failed_kernel_falls_back_to_traditional():
    r = fuse(_kernel(score=None, status="failed", source=None, message="深度内核未就绪：权重文件不存在"),
             _trad(score=30.0))
    assert r["score"] == 30.0
    assert r["mode"] == "traditional_fallback"
    assert r["source"] == "fallback"          # §13.3：只有编排层可置 fallback
    assert r["status"] == "ok"
    assert r["evidence_conflict"] is False
    assert r["risk_level"] == "中"            # 25 < 30 <= 45
    assert r["detail"]["kernel"]["status"] == "failed"
    assert any("回退传统" in n for n in r["detail"]["notes"])


def test_degraded_kernel_also_falls_back():
    # 契约 §6 规则 2 明确包含 degraded；此时深度分不参与加权
    r = fuse(_kernel(score=88.0, status="degraded", source=None), _trad(score=20.0))
    assert r["score"] == 20.0
    assert r["mode"] == "traditional_fallback"
    assert r["source"] == "fallback"
    assert r["evidence_conflict"] is False
    assert r["risk_level"] == "轻度"
    assert r["detail"]["kernel"]["score"] is None       # 未被采用
    assert r["detail"]["kernel"]["score_raw"] == 88.0   # 原值仍留痕（降级透明）


def test_degraded_traditional_still_usable():
    # 契约 §5：trad.status="degraded"（部分线索失败）仍应参与融合
    r = fuse(_kernel(score=60.0), _trad(score=60.0, status="degraded", message="部分线索失败"))
    assert r["score"] == 60
    assert r["mode"] == "deep"


# ---------------------------------------------------------------- 风险分档边界
@pytest.mark.parametrize(
    "score,level",
    [
        (0.0, "低"), (12.0, "低"), (12.1, "轻度"), (25.0, "轻度"), (25.1, "中"),
        (45.0, "中"), (45.1, "高"), (70.0, "高"), (70.1, "严重"), (100.0, "严重"),
    ],
)
def test_risk_band_boundaries(score, level):
    assert risk_band(score)["risk_level"] == level


def test_risk_band_has_text_and_conclusion():
    for s in (0.0, 20.0, 40.0, 60.0, 100.0):
        b = risk_band(s)
        assert b["risk_text"] and b["conclusion"]


def test_fuse_band_applied_to_final_score():
    assert fuse(_kernel(score=12.0), _trad(score=12.0))["risk_level"] == "低"
    assert fuse(_kernel(score=25.0), _trad(score=25.0))["risk_level"] == "轻度"
    assert fuse(_kernel(score=45.0), _trad(score=45.0))["risk_level"] == "中"
    assert fuse(_kernel(score=70.0), _trad(score=70.0))["risk_level"] == "高"
    assert fuse(_kernel(score=71.0), _trad(score=71.0))["risk_level"] == "严重"


# ------------------------------------------------------------------ §13 source
def test_cached_source_is_passed_through():
    r = fuse(_kernel(score=80.0, source="cached"), _trad(score=80.0))
    assert r["mode"] == "deep"
    assert r["source"] == "cached"


def test_missing_source_defaults_to_live_with_note():
    k = _kernel(score=80.0)
    k.pop("source")
    r = fuse(k, _trad(score=80.0))
    assert r["source"] == "live"
    assert any("source" in n for n in r["detail"]["notes"])


def test_failed_both_channels_is_none_source():
    r = fuse(_kernel(score=None, status="failed", source=None), _trad(score=None, status="failed"))
    assert r["status"] == "failed"
    assert r["score"] is None
    assert r["source"] is None               # §13.4：失败统一取 None，不用 fallback
    assert r["mode"] == "none"
    assert r["risk_level"] == "未知"
    assert "失败" in r["conclusion"]


# ------------------------------------------------------------------ §11.2 type
def test_type_deep_wins():
    r = fuse(_kernel(type_hint="splice"), _trad())
    assert r["type"] == {"type": "splice", "confidence": None, "sources": ["kernel"]}


def test_type_falls_back_to_traditional_when_deep_unknown():
    r = fuse(_kernel(type_hint="unknown"), _trad(type_hint="copy_move"))
    assert r["type"]["type"] == "copy_move"
    assert r["type"]["sources"] == ["traditional"]


def test_type_conflict_resolves_to_unknown_with_note():
    r = fuse(_kernel(type_hint="splice"), _trad(type_hint="inpaint"))
    assert r["type"]["type"] == "unknown"
    assert r["type"]["sources"] == ["kernel", "traditional"]
    assert any("类型冲突" in n and "人工复核" in n for n in r["detail"]["notes"])


def test_type_agreement_lists_both_sources():
    r = fuse(_kernel(type_hint="recompress"), _trad(type_hint="recompress"))
    assert r["type"]["type"] == "recompress"
    assert r["type"]["sources"] == ["kernel", "traditional"]


def test_type_unknown_when_no_engine_reports():
    r = fuse(_kernel(), _trad())
    assert r["type"] == {"type": "unknown", "confidence": None, "sources": []}


# ------------------------------------------------------------- 防御 / 反假绿
def test_traditional_unavailable_uses_kernel_only():
    r = fuse(_kernel(score=66.0), _trad(score=None, status="failed"))
    assert r["mode"] == "deep"
    assert r["score"] == 66.0
    assert r["status"] == "degraded"          # 降级透明，不藏
    assert any("传统通道不可用" in n for n in r["detail"]["notes"])


def test_fuse_does_not_crash_on_missing_keys():
    r = fuse({}, {})
    assert r["status"] == "failed"
    assert r["score"] is None
    r2 = fuse(None, None)                     # 非法入参也不抛
    assert r2["status"] == "failed"


def test_fuse_consumes_aggregated_score_not_heatmap():
    """反假绿：融合层不重算 §12 聚合——即使热力图全 1，也只用已聚合的 score。"""
    t = _trad(score=0.0)
    t["heatmap"] = np.ones((64, 64), dtype=np.float32)   # 若重算会是 100
    r = fuse(_kernel(score=None, status="failed", source=None), t)
    assert r["score"] == 0.0
    assert r["risk_level"] == "低"


def test_fuse_does_not_mutate_inputs():
    k, t = _kernel(score=80.0), _trad(score=60.0)
    k_snapshot, t_snapshot = dict(k), dict(t)
    fuse(k, t)
    assert k == k_snapshot
    assert t == t_snapshot


# ------------------------------------------------- 与真实 provider 输出的联调（§8）
def test_fuse_with_real_provider_outputs(tmp_path):
    """用真实 provider 的 analyze 输出驱动融合层（无权重/有权重环境都成立）。"""
    from PIL import Image

    from forensics.kernels import get_provider

    img = tmp_path / "sample.png"
    Image.new("RGB", (128, 128), (120, 130, 140)).save(img)

    trad_res = get_provider("traditional").analyze(str(img))
    deep_res = get_provider("open_vmunet").analyze(str(img))   # 无权重环境为 failed

    assert trad_res["status"] in ("ok", "degraded")            # 传统通道始终可用
    r = fuse(deep_res, trad_res)

    assert r["status"] in ("ok", "degraded")
    assert r["score"] is not None and 0.0 <= r["score"] <= 100.0
    assert r["risk_level"] in ("低", "轻度", "中", "高", "严重")
    # 深度不可用时必须是编排层置的 fallback；深度可用时为 live/cached
    if deep_res["status"] == "ok":
        assert r["source"] in ("live", "cached")
        assert r["mode"] == "deep"
    else:
        assert r["source"] == "fallback"
        assert r["mode"] == "traditional_fallback"
    assert r["detail"]["traditional"]["status"] in ("ok", "degraded")


def test_degraded_kernel_with_unavailable_traditional_yields_failed():
    """深度 degraded 且传统不可用 → 无可用结果（§13.4：source=None + status=failed）。"""
    r = fuse(_kernel(score=90.0, status="degraded", source=None), _trad(score=None, status="failed"))
    assert r["status"] == "failed"
    assert r["score"] is None
    assert r["source"] is None
    assert r["mode"] == "none"


# --------------------------------------------------- §11.2 type（Q3，2026-09-28）
def test_type_enum_covers_stfd_five_categories():
    """Q3：枚举须覆盖 STFD 五类，且保留 recompress 兼容既有实现。"""
    from forensics.fusion import TYPE_ENUM
    for name in ("copy_move", "splice", "inpaint", "insertion", "replacement", "recompress"):
        assert name in TYPE_ENUM, name


def test_type_segment_accepts_insertion_and_replacement():
    """Q3：新枚举值应能通过 _valid_type 并进入 type 段。"""
    from forensics.fusion import fuse
    out = fuse(_kernel(score=80.0, type_hint="insertion"), _trad(score=10.0))
    assert out["type"]["type"] == "insertion"
    out2 = fuse(_kernel(score=80.0, type_hint="replacement"), _trad(score=10.0))
    assert out2["type"]["type"] == "replacement"


def test_type_confidence_passthrough_from_kernel():
    """Q3：内核给的 type_confidence 应透传到 type 段。"""
    k = _kernel(score=80.0, type_hint="splice")
    k["type_confidence"] = 0.83
    out = fuse(k, _trad(score=10.0))
    assert out["type"]["confidence"] == 0.83


def test_type_confidence_none_when_absent():
    """Q3：内核未给置信度时为 None，不得编造。"""
    out = fuse(_kernel(score=80.0, type_hint="splice"), _trad(score=10.0))
    assert out["type"]["confidence"] is None


def test_type_confidence_takes_max_when_both_agree():
    """Q3：两路类型一致时取较大置信度。"""
    k = _kernel(score=80.0, type_hint="splice")
    k["type_confidence"] = 0.61
    t = _trad(score=10.0, type_hint="splice")
    t["type_confidence"] = 0.74
    out = fuse(k, t)
    assert out["type"]["confidence"] == 0.74


# ---------------------------------------------------------------- D13 域门控（#138）
def test_domain_gate_main_model_dominates():
    """门控开：final = round(0.7 × 深度分)，传统不参与加权（0.7 尺度不变）。"""
    r = fuse(_kernel(score=100.0), _trad(score=0.0), domain_gate=True)
    assert r["score"] == 70
    assert r["risk_level"] == "高"          # 硬约束①：>70 才是「严重」，70 仍是「高」
    assert r["detail"]["domain_gate"]["enabled"] is True
    assert "D13" in r["detail"]["domain_gate"]["scheme"]


def test_domain_gate_ignores_high_traditional():
    """门控开：传统分再高也不抬分 —— 这正是自然照片域的收益点（D12 传统假阳性）。"""
    high_trad = _trad(score=80.0)
    gated = fuse(_kernel(score=20.0), high_trad, domain_gate=True)
    ungated = fuse(_kernel(score=20.0), high_trad)
    assert gated["score"] == 14                                    # 0.7 × 20
    assert ungated["score"] == round(W_DEEP * 20 + W_TRAD * 80)    # 38
    assert gated["score"] < ungated["score"]


def test_domain_gate_keeps_conflict_flag_but_does_not_override():
    """门控开 + 非白名单内核：标 conflict 并给复核提示，但【不】用传统覆盖分。"""
    r = fuse(_kernel(score=10.0), _trad(score=50.0), domain_gate=True)
    assert r["evidence_conflict"] is True
    assert r["score"] == 7                          # 0.7 × 10，未被 50 覆盖
    assert r["conclusion"] == "未发现篡改痕迹。"      # 7 分属低档；冲突不改变结论句


def test_domain_gate_ui_unet_allows_conflict_override():
    """门控开 + ui_unet：保留 §6 同向性覆盖（#159 裁定）。

    依据：ui_unet 对小于一个网格块的真实小改动零响应（#159 实测 Δdeep 恒 0），
    若门控同时禁用同向性保护，UI 截图域真实改图检出恒为 0。
    其他内核不受影响（见上一条测试）。
    """
    r = fuse(_kernel(score=0.0, provider="ui_unet"), _trad(score=50.0), domain_gate=True)
    assert r["evidence_conflict"] is True
    assert r["score"] == 50                          # 被传统分覆盖
    assert r["risk_level"] == "高"                    # 50 落在 §6 的 45~70 档
    assert any("同向性保护" in n for n in r["detail"]["notes"])


def test_domain_gate_ui_unet_does_not_override_when_deep_is_fine():
    """门控开 + ui_unet：深度分正常（≥15）时不覆盖，仍按 0.7 × 深度。"""
    r = fuse(_kernel(score=40.0, provider="ui_unet"), _trad(score=60.0), domain_gate=True)
    assert r["evidence_conflict"] is False
    assert r["score"] == 28                          # round(0.7 × 40)


def test_domain_gate_off_is_contract_behavior():
    """默认（不传 domain_gate）= 契约 §6 原行为，保证向后兼容。"""
    r = fuse(_kernel(score=80.0), _trad(score=60.0))
    assert r["score"] == round(W_DEEP * 80 + W_TRAD * 60)
    assert r["detail"]["domain_gate"]["enabled"] is False
    assert "契约 §6" in r["detail"]["domain_gate"]["scheme"]


def test_domain_gate_does_not_move_band_lines():
    """硬约束①：分档线 12/25/45/70 不变 —— 门控只改「谁参与计算」，不改刻度。"""
    cases = [
        (17.0, "低"),      # 0.7×17.0 = 11.9 → 12 → 低
        (18.0, "轻度"),    # 0.7×18.0 = 12.6 → 13 → 轻度
        (40.0, "中"),      # 0.7×40.0 = 28.0 → 中
        (70.0, "高"),      # 0.7×70.0 = 49.0 → 高
        (100.0, "高"),     # 0.7×100  = 70.0 → 高（含端点）
        (101.0, "严重"),   # 0.7×101  = 70.7 → 71 → 严重
    ]
    for k_score, expected in cases:
        got = fuse(_kernel(score=k_score), _trad(score=0.0), domain_gate=True)
        assert got["risk_level"] == expected, (k_score, got["score"], got["risk_level"])


def test_domain_gate_falls_back_when_deep_unavailable():
    """门控开但深度不可用：仍走 §6 规则 2 回退传统（门控不改变降级路径）。"""
    r = fuse(_kernel(score=None, status="failed", source=None), _trad(score=77.0), domain_gate=True)
    assert r["mode"] == "traditional_fallback"
    assert r["score"] == 77
    assert r["source"] == "fallback"
