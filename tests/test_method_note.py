"""Q3 篡改手法说明（描述性）测试。

覆盖三件事：
  1) 规则分支：无检出 / 连片 / 单块 / 仅传统强，各自给出正确的倾向性结论；
  2) 边界约束：方位必须是粗粒度且显式标注；**不得**用掩膜面积描述篡改区大小；
     不得输出置信度或准确率承诺；免责句必须存在；
  3) 健壮性：脏输入不抛异常。
"""
import numpy as np
import pytest
from PIL import Image

from forensics.method_note import describe_method


def _deep(score=80.0, tiles_hit=3, tiles_total=16, max_conn=2, tail_max=0.99,
          mask_path=None, provider="ui_unet", grid=4, status="ok"):
    """默认构造网格块聚合内核（ui_unet）的结果；grid=None 表示非网格块内核。"""
    meta = {"tiles_total": tiles_total, "tiles_hit": tiles_hit,
            "max_connected": max_conn, "tail_max": tail_max}
    if grid is not None:
        meta["grid"] = grid
    return {"provider": provider, "status": status, "score": score,
            "mask_path": mask_path, "meta": meta}


def _trad(score=30.0, regions=1, jpeg_history=True, excluded=None, status="ok",
          weights=None, maps=None, meta=None):
    return {
        "status": status,
        "score": score,
        "regions": regions,
        "jpeg_history": jpeg_history,
        "excluded_clues": excluded or [],
        "weights": weights or {"ela": 0.35, "noise": 0.30, "ghost": 0.30, "edge": 0.05},
        "maps": maps or {},
        "meta": meta or {},
    }


def _final(score=60.0, risk="中", mode="deep", conflict=False):
    return {"score": score, "risk_level": risk, "mode": mode,
            "evidence_conflict": conflict}


def test_no_finding_reports_no_method():
    out = describe_method(
        _deep(score=0.0, tiles_hit=0, max_conn=0, tail_max=0.1),
        _trad(score=5.0, regions=0),
        _final(score=3.0, risk="低"),
    )
    assert out["available"] is True
    assert out["has_finding"] is False
    assert "未发现" in out["headline"]
    assert out["evidence"], "即使未检出也要给出证据要点"


def test_contiguous_blocks_yield_replacement_reading():
    out = describe_method(_deep(tiles_hit=3, max_conn=2), _trad(),
                          _final())
    assert "替换" in out["headline"] or "粘贴" in out["headline"]
    assert any("命中" in s for s in out["evidence"])
    assert any("连片" in s for s in out["evidence"])


def test_single_block_yields_single_local_change():
    out = describe_method(_deep(tiles_hit=1, max_conn=1), _trad(), _final())
    assert "单处" in out["headline"]


def test_traditional_only_yields_recompress_reading():
    """仅传统较强 + 压缩类线索主导 → 读作「再压缩」而非「局部替换」。"""
    maps = {
        "ela": np.random.default_rng(1).random((80, 80)).astype(np.float32),
        "noise": np.full((80, 80), 0.01, np.float32),
        "ghost": np.full((80, 80), 0.01, np.float32),
        "edge": np.full((80, 80), 0.01, np.float32),
    }
    out = describe_method(
        _deep(score=0.0, tiles_hit=0, max_conn=0, tail_max=0.0),
        _trad(score=55.0, regions=0, maps=maps),
        _final(score=55.0, mode="traditional_fallback"),
    )
    assert "再压缩" in out["headline"] or "重保存" in out["headline"]


def test_traditional_only_without_clear_dominant_stays_generic():
    """线索贡献接近时不得指认具体方向，只能给笼统判断。"""
    out = describe_method(
        _deep(score=0.0, tiles_hit=0, max_conn=0, tail_max=0.0),
        _trad(score=55.0, regions=0,
              meta={"clue_contrib": {"ela": 27.0, "noise": 26.0, "ghost": 25.0, "edge": 22.0}}),
        _final(score=55.0, mode="traditional_fallback"),
    )
    assert "替换" not in out["headline"]
    assert "再压缩" not in out["headline"]
    assert any("无单一主导线索" in s for s in out["evidence"])


def test_clue_contrib_from_meta_is_used_in_production_path():
    """生产链路：传统内核把贡献摘要放在 meta.clue_contrib，必须能读到并据此选主导线索。"""
    out = describe_method(
        _deep(),
        _trad(meta={"clue_contrib": {"noise": 62.0, "ela": 20.0, "ghost": 12.0, "edge": 6.0}}),
        _final(),
    )
    joined = "".join(out["evidence"])
    assert "主导线索为噪声一致性" in joined


def test_granularity_limit_is_always_disclosed():
    out = describe_method(_deep(), _trad(), _final())
    joined = "".join(out["limits"])
    assert "网格块级" in joined
    assert "IoU" in joined


def test_evidence_never_describes_tamper_area_from_mask(tmp_path):
    """R2：掩膜覆盖 50% 图面时，说明也不得给出任何来自掩膜的面积/比例数字。

    注意：传统通道的「面积达标的可疑连通域 N 处」说的是**线索图**，不是掩膜面积，不在禁令内。
    """
    m = np.zeros((300, 300), np.uint8)
    m[0:150, 0:300] = 255
    p = tmp_path / "mask.png"
    Image.fromarray(m).save(p)

    out = describe_method(_deep(mask_path=str(p)), _trad(), _final())
    joined = "".join(out["evidence"])
    assert "%" not in joined, "不得把掩膜覆盖比例写进证据"
    assert "占图面" not in joined
    assert "覆盖图面" not in joined
    # 方位必须标注粗粒度
    assert "4x4 网格块级" in joined
    # 命中的块数（内核自身判据）可以出现
    assert "3/16" in joined


def test_spatial_zone_reflects_mask_location(tmp_path):
    m = np.zeros((300, 300), np.uint8)
    m[240:300, 240:300] = 255          # 右下角
    p = tmp_path / "mask.png"
    Image.fromarray(m).save(p)

    out = describe_method(_deep(mask_path=str(p)), _trad(), _final())
    joined = "".join(out["evidence"])
    assert "右下" in joined
    assert "触及图边" in joined


def test_no_confidence_or_accuracy_claim():
    """不宣称置信度/准确率（2026-11-19 起不再追加防御性免责句，caveat 允许为空）。"""
    out = describe_method(_deep(), _trad(), _final())
    assert "置信度" not in out["note"]
    assert "准确率" not in out["note"]
    assert out["caveat"] == ""


def test_clue_breakdown_reports_dominant_clue():
    rng = np.random.default_rng(7)
    maps = {
        "ela": np.full((80, 80), 0.02, np.float32),
        "noise": rng.random((80, 80)).astype(np.float32),   # 明显更强
        "ghost": np.full((80, 80), 0.02, np.float32),
        "edge": np.full((80, 80), 0.01, np.float32),
    }
    out = describe_method(_deep(), _trad(maps=maps), _final())
    joined = "".join(out["evidence"])
    assert "主导线索" in joined
    assert "噪声一致性" in joined


def test_jpeg_history_absence_is_disclosed():
    out = describe_method(_deep(), _trad(jpeg_history=False), _final())
    joined = "".join(out["evidence"])
    assert "未检测到 JPEG 量化表" in joined


def test_degraded_traditional_is_disclosed():
    out = describe_method(_deep(), _trad(status="degraded"), _final())
    assert any("降级" in s for s in out["evidence"])


def test_conflict_is_disclosed():
    out = describe_method(_deep(), _trad(), _final(conflict=True))
    assert any("不同向" in s for s in out["evidence"])


def test_missing_score_degrades_to_unavailable():
    out = describe_method({}, {}, {"score": None})
    assert out["available"] is False
    assert out["headline"] == "暂缺"


@pytest.mark.parametrize("bad", [
    {"meta": "not-a-dict", "mask_path": 123},
    {"meta": {"tiles_total": "x", "tiles_hit": None}},
    {"score": "abc", "provider": None},
])
def test_dirty_input_never_raises(bad):
    out = describe_method(bad, {"weights": "nope", "maps": ["a"]}, _final())
    assert isinstance(out["available"], bool)
    assert isinstance(out["evidence"], list)


def test_unreadable_mask_does_not_break_narration():
    out = describe_method(_deep(mask_path="C:/definitely/not/here.png"),
                          _trad(), _final())
    assert out["available"] is True
    assert out["note"]


# ---------------------------------------------------------------- 回归：三处线上实测缺陷
# 背景（2026-09-29）：报告页实测暴露三个自相矛盾，均为「判据绑定了单一内核的字段」所致。

def test_non_grid_kernel_with_high_score_is_not_called_silent():
    """缺陷一：open_vmunet 没有 meta.tiles_hit，被误判成「未报出异常（分数 83.4）」。"""
    deep = {"provider": "open_vmunet", "status": "ok", "score": 83.4,
            "meta": {"tail_max": 0.97}}
    out = describe_method(deep, _trad(score=0.0, regions=None),
                          _final(score=58.0, risk="高"))
    joined = "".join(out["evidence"])
    assert "报出异常" in joined
    assert "未报出异常" not in joined
    assert "83.4" in joined
    # 不得编造该内核没有的块数/连片口径
    assert "网格块" not in joined
    assert "连片" not in joined
    assert "存在与局部改动一致的痕迹" in out["headline"]


def test_mid_band_without_specific_evidence_does_not_claim_low():
    """缺陷二：分数 58（高档）却写「综合可疑度处于低位」。"""
    out = describe_method(
        _deep(score=0.0, tiles_hit=0, max_conn=0, tail_max=0.0),
        _trad(score=0.0, regions=0),
        _final(score=58.0, risk="高"),
    )
    assert "低位" not in out["note"]
    assert "未发现" not in out["headline"]
    assert "可疑信号" in out["headline"]
    assert "58" in out["note"]


def test_experimental_result_downgrades_wording():
    """缺陷三：页面提示「不可直接作为篡改结论」，说明却给确定性手法。"""
    out = describe_method(_deep(), _trad(), _final(),
                          interpretation={"status": "experimental"})
    assert out["headline"].startswith("实验性参考：")
    assert any("实验性参考" in s for s in out["limits"])


def test_normal_interpretation_has_no_experimental_prefix():
    out = describe_method(_deep(), _trad(), _final(),
                          interpretation={"status": "normal"})
    assert not out["headline"].startswith("实验性参考：")
    assert not any("实验性参考" in s for s in out["limits"])


def test_non_grid_kernel_uses_generic_granularity_wording(tmp_path):
    """「4x4 网格块级」只适用于网格块内核，其他内核必须用中性措辞。"""
    m = np.zeros((300, 300), np.uint8)
    m[10:60, 10:60] = 255
    p = tmp_path / "mask.png"
    Image.fromarray(m).save(p)
    deep = {"provider": "open_vmunet", "status": "ok", "score": 70.0,
            "mask_path": str(p), "meta": {}}
    out = describe_method(deep, _trad(score=0.0, regions=0), _final(score=49.0, risk="高"))
    joined = "".join(out["evidence"]) + "".join(out["limits"])
    assert "4x4" not in joined
    assert "粗粒度方位" in joined


def test_grid_kernel_still_reports_grid_granularity(tmp_path):
    """反向确认：ui_unet（有 grid=4）仍必须标注网格块级，别把上面那条修过头。"""
    m = np.zeros((300, 300), np.uint8)
    m[10:60, 10:60] = 255
    p = tmp_path / "mask.png"
    Image.fromarray(m).save(p)
    out = describe_method(_deep(mask_path=str(p)), _trad(), _final())
    joined = "".join(out["evidence"]) + "".join(out["limits"])
    assert "4x4 网格块级" in joined


def test_failed_deep_channel_is_disclosed():
    out = describe_method(_deep(score=None, status="failed", tiles_hit=None,
                                tiles_total=None, max_conn=None),
                          _trad(score=55.0), _final(score=55.0))
    assert any("深度通道未产出可用结果" in s for s in out["evidence"])
