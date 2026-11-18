"""内核冒烟测试（契约 v1 §8 / Issue #2）。

运行：pytest tests/test_kernels.py
"""
import numpy as np
import pytest
from PIL import Image

from forensics.kernels import get_provider, list_providers


def _make_img(tmp_path) -> str:
    p = tmp_path / "sample.png"
    Image.new("RGB", (128, 128), (120, 130, 140)).save(p)
    return str(p)


def test_list_providers_contains_all_registered():
    """六个内核全部注册（2026-09-17 修订：原断言只覆盖早期三个内核）。"""
    names = {p["provider"] for p in list_providers()}
    assert {"teacher_dfstunet", "open_vmunet", "doc_unet", "ui_unet",
            "traditional", "daily_image"} <= names


def test_list_providers_exposes_scope_note():
    """Issue #84（并入 #75）：/api/kernels 需下发内核自述的适用域声明（scope_note）。

    ★ 前端不硬编码 provider→适用说明映射表，全部以此字段为准；
      空串 = 未登记（前端如实显示「未登记适用范围」，不猜测）。
    """
    for p in list_providers():
        assert "scope_note" in p, f"内核 {p['provider']} 缺少 scope_note 字段"
        assert isinstance(p["scope_note"], str)
        assert p["scope_note"], f"内核 {p['provider']} 的 scope_note 为空"


def test_traditional_always_available():
    assert get_provider("traditional").available() is True


# ------------------------------------------------------------------ Q3（2026-09-28）
def test_ui_unet_result_carries_type_confidence_field():
    """Q3：内核返回 dict 必须带 type_confidence 字段（可为 None）。"""
    from forensics.kernels.provider_ui_unet import UIUnet
    res = UIUnet().analyze("不存在的图片.png")
    assert "type_confidence" in res


def test_analysis_failure_dict_has_type_confidence():
    """Q3：编排层失败分支的默认 dict 需与契约一致。"""
    import inspect
    from app.services import analysis
    src = inspect.getsource(analysis)
    assert '"type_confidence"' in src


def test_default_provider_falls_back_to_traditional(tmp_path, monkeypatch):
    """优先级链全部不可用时，get_provider() 兜底返回 traditional。

    ★ 2026-09-17 Owner 修订：原实现隐含依赖「本机只有 traditional 可用」，
      在配置了 open_vmunet / doc_unet / ui_unet 权重的环境下会失败（环境依赖）。
      现显式将其他内核置为不可用，使断言与环境无关。
    """
    from forensics.kernels import base as KB
    for name in ("teacher_dfstunet", "open_vmunet", "doc_unet", "ui_unet",
                 "dfst", "daily_image", "daily_photo_dfst", "ai_generated",
                 "default_pipeline"):
        cls = KB._REGISTRY.get(name)
        if cls is not None:
            monkeypatch.setattr(cls, "available", lambda self: False)
    k = get_provider()
    assert k is not None and k.provider == "traditional"


def test_traditional_analyze_ok(tmp_path):
    r = get_provider("traditional").analyze(_make_img(tmp_path))
    assert r["status"] == "ok"
    assert r["score"] is not None
    assert r["heatmap_path"] is not None
    assert r["provider"] == "traditional"


def test_open_provider_fails_gracefully(tmp_path, no_weights):
    # 无权重环境：返回 failed + 中文 message，绝不抛异常
    r = get_provider("open_vmunet").analyze(_make_img(tmp_path))
    assert r["status"] == "failed"
    assert r["message"]


def test_teacher_provider_fails_gracefully(tmp_path):
    r = get_provider("teacher_dfstunet").analyze(_make_img(tmp_path))
    assert r["status"] == "failed"
    assert r["message"]


def test_ai_gate_camera_exif_vetoes_high_probability():
    """相机 EXIF 门：整图 93% 但有相机信息 → 判实拍，分数封顶 12。"""
    from forensics.kernels.provider_ai_gen import _gate

    g = _gate(0.9345, [0.0054, 0.0003, 0.9741, 0.0662, 0.0106],
              {"make": "Xiaomi", "model": "REDMI K100 Pro"})
    assert g["verdict"] == "camera_exif"
    assert g["score"] <= 12


def test_ai_gate_inconsistent_crops_capped():
    """切片一致性门：≥2 块低于 0.10 → 判定不可信，分数封顶 45。"""
    from forensics.kernels.provider_ai_gen import _gate

    g = _gate(0.95, [0.02, 0.03, 0.90, 0.80, 0.70], None)
    assert g["verdict"] == "inconsistent"
    assert g["score"] <= 45


def test_ai_gate_passes_consistent_ai_image():
    """整图高概率且切片无强实拍证据 → 判 AI 生成，分数不封顶。"""
    from forensics.kernels.provider_ai_gen import _gate

    g = _gate(0.96, [0.21, 0.55, 0.30, 0.52, 0.83], None)
    assert g["verdict"] == "ai"
    assert g["score"] == 96
