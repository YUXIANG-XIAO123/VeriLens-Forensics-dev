"""DFST-UNet 深度内核（实验室成果，自然照片域）测试。

覆盖：
- 注册与内部定位：selectable=False（不进下拉），不进无参 get_provider() 的默认选择
- 就绪判定失败时 fail-gracefully，消息说明缺什么
- 阈值 0.7 二值化：0.5~0.7 之间的响应不计入掩膜
- 阳性面积护栏：过半图判红时 status=degraded、score=None（不按篡改采信）
- 分数走全系统唯一聚合 score_from_map

说明：本文件不加载真实权重——`runtime.predict` / `runtime.readiness` 全部打桩，
实机推理的验证见 docs/深度内核跨域_DFST-UNet_20261116.md。
"""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from forensics import result_cache
from forensics.kernels import get_provider, list_providers
from forensics.kernels.dfst import runtime
from forensics.kernels.provider_daily_image import select_deep_provider
from forensics.utils import score_from_map


@pytest.fixture
def img(tmp_path):
    p = tmp_path / "photo.png"
    Image.new("RGB", (64, 64), (120, 130, 140)).save(p)
    return str(p)


@pytest.fixture
def stub(monkeypatch, tmp_path):
    """打桩就绪判定与推理，返回一个设置 prob 图的方法。"""
    monkeypatch.setattr(result_cache, "DEFAULT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(runtime, "readiness", lambda: (True, "ok"))
    monkeypatch.setattr(runtime, "code_path", lambda: None)
    monkeypatch.setattr(runtime, "weight_fingerprint", lambda: "stub-weight")
    monkeypatch.setattr(runtime, "device", lambda: "cpu")
    monkeypatch.setattr(runtime, "load_model", lambda: (None, {
        "missing_count": 0, "unexpected_count": 0, "matched_ratio": 1.0}))

    def set_prob(value):
        monkeypatch.setattr(runtime, "predict", lambda path, model=None: np.asarray(value, dtype="float32"))
    return set_prob


# ------------------------------------------------------------------ 注册与定位
def test_dfst_registered_as_internal_kernel():
    k = get_provider("dfst")
    assert k is not None and k.provider == "dfst"
    listed = {p["provider"]: p for p in list_providers()}
    assert listed["dfst"]["selectable"] is False


def test_dfst_not_default_provider(monkeypatch):
    """内部内核不得改变无参 get_provider() 的默认选择。"""
    from forensics.kernels import base as KB

    for name in ("dfst", "open_vmunet", "doc_unet", "ui_unet", "daily_image"):
        cls = KB._REGISTRY.get(name)
        if cls is not None:
            monkeypatch.setattr(cls, "available", lambda self: False)
    assert get_provider().provider == "traditional"

    # dfst 可用时，默认选择仍不跳到 dfst（优先级表不含它）
    monkeypatch.setattr(KB._REGISTRY["dfst"], "available", lambda self: True)
    assert get_provider().provider == "traditional"


def test_select_deep_provider_priority(monkeypatch):
    from forensics.kernels import base as KB

    monkeypatch.setattr(KB._REGISTRY["dfst"], "available", lambda self: True)
    monkeypatch.setattr(KB._REGISTRY["open_vmunet"], "available", lambda self: True)
    assert select_deep_provider() == "dfst"

    monkeypatch.setattr(KB._REGISTRY["dfst"], "available", lambda self: False)
    assert select_deep_provider() == "open_vmunet"

    monkeypatch.setattr(KB._REGISTRY["open_vmunet"], "available", lambda self: False)
    assert select_deep_provider() is None


# ------------------------------------------------------------------ 未就绪
def test_not_ready_fails_with_reason(img, monkeypatch):
    monkeypatch.setattr(runtime, "readiness",
                        lambda: (False, "DFST 权重未就绪：/nowhere.pth"))
    r = get_provider("dfst").analyze(img)
    assert r["status"] == "failed"
    assert r["score"] is None
    assert "DFST 权重未就绪" in r["message"]


def test_not_ready_message_covers_missing_code(img, monkeypatch):
    monkeypatch.setattr(runtime, "readiness",
                        lambda: (False, "DFST 模型定义未就绪：请设置环境变量 VERILENS_DFST_CODE"))
    r = get_provider("dfst").analyze(img)
    assert r["status"] == "failed" and "VERILENS_DFST_CODE" in r["message"]


# ------------------------------------------------------------------ 阈值与分数
def test_threshold_is_0_7(img, stub):
    """0.5~0.7 的响应不计入掩膜，但会进入分数聚合（分数用连续概率图）。"""
    prob = np.full((224, 224), 0.6, dtype="float32")
    stub(prob)

    r = get_provider("dfst").analyze(img)
    assert r["status"] == "ok"
    assert r["meta"]["threshold"] == pytest.approx(0.7)
    assert r["meta"]["prob_area"] == 0.0                 # 没有像素过 0.7
    assert r["score"] is not None and r["score"] > 0     # 但聚合仍看得见 0.6


def test_score_matches_unique_aggregation(img, stub):
    prob = np.zeros((224, 224), dtype="float32")
    prob[40:120, 40:120] = 0.95                          # 一块明确的篡改区
    stub(prob)

    r = get_provider("dfst").analyze(img)
    assert r["score"] == round(score_from_map(prob.astype("float32")), 2)
    assert r["meta"]["prob_area"] == pytest.approx(round(float((prob >= 0.7).mean()), 4))


# ------------------------------------------------------------------ 面积护栏
def test_area_guardrail_downgrades_and_drops_score(img, stub):
    """过半图判红 → 不按篡改采信：status=degraded、score=None、原始分留在 meta。"""
    prob = np.full((224, 224), 0.9, dtype="float32")
    stub(prob)

    r = get_provider("dfst").analyze(img)
    assert r["status"] == "degraded"
    assert r["score"] is None
    assert r["meta"]["guardrail"]["triggered"] is True
    assert r["meta"]["guardrail"]["raw_score"] > 0
    assert "人工复核" in r["message"]


def test_area_guardrail_not_triggered_on_large_but_plausible_region(img, stub):
    """大面积真改动（实测上界 0.48）不得被护栏判掉。"""
    prob = np.zeros((224, 224), dtype="float32")
    prob[:100, :] = 0.9                                  # 约 44.6% 面积
    stub(prob)

    r = get_provider("dfst").analyze(img)
    assert r["meta"]["guardrail"]["triggered"] is False
    assert r["status"] == "ok" and r["score"] is not None


# ------------------------------------------------------------------ 缓存与降级
def test_result_is_cached(img, stub, monkeypatch, tmp_path):
    monkeypatch.setattr(result_cache, "DEFAULT_CACHE_DIR", tmp_path / "cache2")
    stub(np.zeros((224, 224), dtype="float32"))
    p = get_provider("dfst")

    first = p.analyze(img)
    second = p.analyze(img)
    assert first["source"] == "live"
    assert second["source"] == "cached"


def test_low_key_match_degrades(img, stub, monkeypatch):
    stub(np.zeros((224, 224), dtype="float32"))
    monkeypatch.setattr(runtime, "load_model", lambda: (None, {
        "missing_count": 100, "unexpected_count": 0, "matched_ratio": 0.5}))

    r = get_provider("dfst").analyze(img)
    assert r["status"] == "degraded"
    assert r["score"] is None
