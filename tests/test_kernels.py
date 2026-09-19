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


def test_traditional_always_available():
    assert get_provider("traditional").available() is True


def test_default_provider_falls_back_to_traditional(tmp_path, monkeypatch):
    """优先级链全部不可用时，get_provider() 兜底返回 traditional。

    ★ 2026-09-17 Owner 修订：原实现隐含依赖「本机只有 traditional 可用」，
      在配置了 open_vmunet / doc_unet / ui_unet 权重的环境下会失败（环境依赖）。
      现显式将其他内核置为不可用，使断言与环境无关。
    """
    from forensics.kernels import base as KB
    for name in ("teacher_dfstunet", "open_vmunet", "doc_unet", "ui_unet", "daily_image"):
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
