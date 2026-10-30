# -*- coding: utf-8 -*-
"""#186：定位与判分同源（final.localization）

守护点：
  ① 同向性保护触发（final 由传统分决定）→ 定位取传统通道
  ② 深度正常出分 → 定位取深度通道
  ③ 深度通道缺失 / 降级 → 定位取传统通道
  ④ 报告图 1/图 2 跟随 localization.source，另一通道降为图 3 对照
  ⑤ 未提供 localization 时退回旧行为（深度优先），保证旧报告兼容
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.analysis import select_localization  # noqa: E402
from app.services.report_generator import _evidence_images  # noqa: E402


def _deep():
    return {"provider": "ui_unet", "mask_path": "m_deep.png",
            "heatmap_path": "h_deep.png", "overlay_path": "o_deep.png"}


def _trad():
    return {"provider": "traditional", "mask_path": "m_trad.png",
            "heatmap_path": "h_trad.png", "overlay_path": None}


def test_conflict_takes_traditional():
    loc = select_localization({"score": 46.0, "evidence_conflict": True}, _deep(), _trad())
    assert loc["source"] == "traditional"
    assert loc["mask_path"] == "m_trad.png"
    assert loc["heatmap_path"] == "h_trad.png"


def test_no_conflict_takes_deep():
    loc = select_localization({"score": 70.0, "evidence_conflict": False}, _deep(), _trad())
    assert loc["source"] == "deep"
    assert loc["mask_path"] == "m_deep.png"
    assert loc["heatmap_path"] == "h_deep.png"


def test_deep_missing_takes_traditional():
    loc = select_localization({"score": 31.0, "mode": "traditional_fallback"}, {}, _trad())
    assert loc["source"] == "traditional"


def test_report_primary_follows_localization():
    imgs = _evidence_images(_deep(), _trad(), {"source": "traditional"})
    assert imgs[0]["path"] == "h_trad.png"
    assert imgs[1]["path"] == "m_trad.png"
    assert imgs[2]["path"] == "h_deep.png"
    assert "传统" in imgs[0]["caption"]
    assert "对照" in imgs[2]["caption"]


def test_report_falls_back_when_loc_absent():
    imgs = _evidence_images(_deep(), _trad(), None)
    assert imgs[0]["path"] == "h_deep.png"
    assert imgs[1]["path"] == "m_deep.png"
