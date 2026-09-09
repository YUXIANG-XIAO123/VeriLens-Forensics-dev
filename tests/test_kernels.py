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


def test_list_providers_contains_three():
    names = {p["provider"] for p in list_providers()}
    assert {"teacher_dfstunet", "open_vmunet", "traditional"} <= names


def test_traditional_always_available():
    assert get_provider("traditional").available() is True


def test_default_provider_falls_back_to_traditional(tmp_path):
    # teacher/open 均未就绪时，get_provider() 应兜底返回 traditional
    k = get_provider()
    assert k is not None and k.provider == "traditional"


def test_traditional_analyze_ok(tmp_path):
    r = get_provider("traditional").analyze(_make_img(tmp_path))
    assert r["status"] == "ok"
    assert r["score"] is not None
    assert r["heatmap_path"] is not None
    assert r["provider"] == "traditional"


def test_open_provider_fails_gracefully(tmp_path):
    # 无权重环境：返回 failed + 中文 message，绝不抛异常
    r = get_provider("open_vmunet").analyze(_make_img(tmp_path))
    assert r["status"] == "failed"
    assert r["message"]


def test_teacher_provider_fails_gracefully(tmp_path):
    r = get_provider("teacher_dfstunet").analyze(_make_img(tmp_path))
    assert r["status"] == "failed"
    assert r["message"]
