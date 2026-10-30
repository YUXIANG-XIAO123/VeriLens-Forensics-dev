# -*- coding: utf-8 -*-
"""final_channel 守护测试（2026-10-30 · Q4 规格复核）

背景：`evidence_conflict=True` **不能**反推「最终分来自传统通道」——
域门控（D13）下，内核不在 `CONFLICT_OVERRIDE_KERNELS` 白名单时，
final 仍按深度出（0.7 × 深度分），冲突只是提示。

守护点：
  ① 门控 + 白名单内核（ui_unet）+ 冲突 → final 用传统分，定位取传统
  ② 门控 + 非白名单内核（daily_image）+ 冲突 → final 仍按深度，定位取深度
  ③ 深度不可用 → 传统回退，final/traditional，定位取传统
  ④ 无门控（auto）→ 双通道加权，final_channel="fused"
  ⑤ 两路皆不可用 → final_channel=None
  ⑥ 旧结果（无 final_channel）仍退回 #186 规则
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.analysis import select_localization  # noqa: E402
from forensics.fusion import fuse  # noqa: E402


def _deep(provider="ui_unet", score=5.0, status="ok"):
    return {"provider": provider, "status": status, "score": score,
            "source": "live", "mask_path": "m_deep.png", "heatmap_path": "h_deep.png"}


def _trad(score=46.0, status="ok"):
    return {"status": status, "score": score,
            "mask_path": "m_trad.png", "heatmap_path": "h_trad.png"}


def test_gate_whitelist_conflict_uses_traditional():
    f = fuse(_deep("ui_unet", 5.0), _trad(46.0), domain_gate=True)
    assert f["evidence_conflict"] is True
    assert f["final_channel"] == "traditional"
    assert f["score"] == 46.0
    assert select_localization(f, _deep("ui_unet", 5.0), _trad(46.0))["source"] == "traditional"


def test_gate_non_whitelist_conflict_still_deep():
    """关键回归：非白名单内核在门控下冲突，final 仍按深度，定位不能切传统。"""
    d = _deep("daily_image", 5.0)
    t = _trad(46.0)
    f = fuse(d, t, domain_gate=True)
    assert f["evidence_conflict"] is True
    assert f["final_channel"] == "deep"
    assert f["score"] == round(0.7 * 5.0)
    loc = select_localization(f, d, t)
    assert loc["source"] == "deep"
    assert loc["mask_path"] == "m_deep.png"


def test_fallback_uses_traditional():
    d = _deep("ui_unet", None, status="failed")
    t = _trad(52.0)
    f = fuse(d, t, domain_gate=True)
    assert f["mode"] == "traditional_fallback"
    assert f["final_channel"] == "traditional"
    assert select_localization(f, d, t)["source"] == "traditional"


def test_no_gate_is_fused():
    d = _deep("ui_unet", 40.0)
    t = _trad(30.0)
    f = fuse(d, t, domain_gate=False)
    assert f["final_channel"] == "fused"
    assert f["score"] == round(0.7 * 40.0 + 0.3 * 30.0)
    assert select_localization(f, d, t)["source"] == "deep"


def test_both_unavailable_channel_none():
    f = fuse({}, {}, domain_gate=True)
    assert f["status"] == "failed"
    assert f["final_channel"] is None


def test_legacy_result_without_field_falls_back():
    """旧结果（无 final_channel）：冲突 → 传统，与 #186 行为一致。"""
    loc = select_localization({"score": 46.0, "evidence_conflict": True}, _deep(), _trad())
    assert loc["source"] == "traditional"
