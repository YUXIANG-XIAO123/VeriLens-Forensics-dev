"""深度内核适配层测试（Issue #5）。

真实推理依赖 torch + mamba_ssm + 权重（不在 CI 环境），这里验证：
- 权重路径解析优先级（环境变量优先）
- 无权重/无 torch 时 is_ready()=False、available()=False
- analyze() 失败时返回中文提示、不抛异常（Fail Gracefully）
- 用 monkeypatch 假模型验证 score 走 score_from_map、meta 字段、degraded 降级
"""
from pathlib import Path

import pytest

from forensics import model_loader, result_cache
from forensics.kernels import get_provider


@pytest.fixture(autouse=True)
def _isolate_cache(tmp_path, monkeypatch):
    """每个测试用独立临时缓存目录，避免 SHA256 缓存跨测试污染。"""
    monkeypatch.setattr(result_cache, "DEFAULT_CACHE_DIR", tmp_path / "cache")
    yield


@pytest.fixture(autouse=True)
def _reset_model_cache():
    """每个测试前后清空模型单例缓存，避免跨测试污染。"""
    model_loader.reset_model_cache()
    yield
    model_loader.reset_model_cache()


def _png(tmp_path) -> str:
    from PIL import Image

    p = tmp_path / "sample.png"
    Image.new("RGB", (64, 64), (10, 20, 30)).save(p)
    return str(p)


def test_weight_path_env_priority(monkeypatch):
    monkeypatch.setenv("VMUNET_WEIGHT_PATH", "C:/nonexistent/x.pth")
    assert model_loader.get_weight_path() == "C:/nonexistent/x.pth"


def test_is_ready_false_without_weights(no_weights):
    assert model_loader.is_ready() is False


def test_open_provider_not_available_without_weights(no_weights):
    assert get_provider("open_vmunet").available() is False


def test_open_analyze_fails_gracefully(tmp_path, no_weights):
    r = get_provider("open_vmunet").analyze(_png(tmp_path))
    assert r["status"] == "failed"
    assert r["provider"] == "open_vmunet"
    assert "深度内核" in r["message"]


def _fake_model():
    class _M:
        pass

    return _M()


def test_analyze_score_uses_score_from_map(tmp_path, monkeypatch):
    import numpy as np

    prob = np.zeros((256, 256), dtype=np.float32)
    prob[20:80, 20:80] = 0.9  # 一块 60×60 的可疑区域（sigmoid 概率图）

    monkeypatch.setattr(model_loader, "weight_file_exists", lambda: True)
    monkeypatch.setattr(model_loader, "torch_available", lambda: True)
    monkeypatch.setattr(model_loader, "mamba_available", lambda: True)
    monkeypatch.setattr(
        model_loader,
        "load_model",
        lambda: (_fake_model(), {"missing_count": 0, "unexpected_count": 0, "matched_ratio": 1.0}),
    )
    monkeypatch.setattr(model_loader, "preprocess", lambda p: "tensor")
    monkeypatch.setattr(model_loader, "infer", lambda m, t: prob)

    r = get_provider("open_vmunet").analyze(_png(tmp_path))
    assert r["status"] == "ok"
    assert r["score"] is not None and 0.0 <= r["score"] <= 100.0
    assert r["meta"]["missing_keys"] == 0
    assert r["meta"]["unexpected_keys"] == 0
    assert r["meta"]["matched_ratio"] == 1.0
    assert r["type_hint"] == "unknown"  # 契约 §6/§4 枚举，非 vmunet_v2
    assert r["mask_path"] and Path(r["mask_path"]).exists()


def test_analyze_degraded_when_keys_missing(tmp_path, monkeypatch):
    import numpy as np

    prob = np.zeros((256, 256), dtype=np.float32)

    monkeypatch.setattr(model_loader, "weight_file_exists", lambda: True)
    monkeypatch.setattr(model_loader, "torch_available", lambda: True)
    monkeypatch.setattr(model_loader, "mamba_available", lambda: True)
    monkeypatch.setattr(
        model_loader,
        "load_model",
        lambda: (_fake_model(), {"missing_count": 50, "unexpected_count": 0, "matched_ratio": 0.5}),
    )
    monkeypatch.setattr(model_loader, "preprocess", lambda p: "tensor")
    monkeypatch.setattr(model_loader, "infer", lambda m, t: prob)

    r = get_provider("open_vmunet").analyze(_png(tmp_path))
    assert r["status"] == "degraded"
    assert "匹配" in r["message"]
    assert r["meta"]["missing_keys"] == 50


def test_matched_ratio_penalizes_unexpected():
    # missing=0 但 unexpected 很多 → 不得接近 1.0（历史曾 unexpected=208）
    assert model_loader._compute_matched_ratio(290, 0, 208) < 0.85
    # 完美匹配 → 1.0
    assert model_loader._compute_matched_ratio(290, 0, 0) == 1.0
    # missing 惩罚仍然生效
    assert model_loader._compute_matched_ratio(290, 50, 0) < 0.85


def test_load_model_caches_singleton(monkeypatch):
    """Issue #23：二次调用 load_model 不重复实际加载。"""
    calls = {"n": 0}

    def fake_fresh(weight_path=None):
        calls["n"] += 1
        return _fake_model(), {"missing_count": 0, "unexpected_count": 0, "matched_ratio": 1.0}

    monkeypatch.setattr(model_loader, "_load_model_fresh", fake_fresh)
    model_loader.reset_model_cache()
    m1, _ = model_loader.load_model()
    m2, _ = model_loader.load_model()
    assert calls["n"] == 1
    assert m1 is m2


def test_warmup_fails_gracefully_without_weight(no_weights):
    """Issue #23：无权重时 warmup 不抛异常，返回 failed + 中文提示。"""
    r = model_loader.warmup()
    assert r["status"] == "failed"
    assert "预加载失败" in r["message"]


def test_analyze_cache_hit(tmp_path, monkeypatch):
    """Issue #24：同一图第二次分析命中缓存，source=cached 且不再推理。"""
    import numpy as np

    prob = np.zeros((256, 256), dtype=np.float32)
    prob[20:80, 20:80] = 0.9

    monkeypatch.setattr(model_loader, "weight_file_exists", lambda: True)
    monkeypatch.setattr(model_loader, "torch_available", lambda: True)
    monkeypatch.setattr(model_loader, "mamba_available", lambda: True)
    monkeypatch.setattr(
        model_loader,
        "load_model",
        lambda: (_fake_model(), {"missing_count": 0, "unexpected_count": 0, "matched_ratio": 1.0}),
    )
    monkeypatch.setattr(model_loader, "preprocess", lambda p: "tensor")
    infer_calls = {"n": 0}

    def fake_infer(m, t):
        infer_calls["n"] += 1
        return prob

    monkeypatch.setattr(model_loader, "infer", fake_infer)

    provider = get_provider("open_vmunet")
    img = _png(tmp_path)
    r1 = provider.analyze(img)
    r2 = provider.analyze(img)

    assert r1["source"] == "live"
    assert r2["source"] == "cached"
    assert r2["score"] == r1["score"]
    assert infer_calls["n"] == 1  # 第二次命中缓存，未再推理


def test_analyze_cache_miss_on_modified_image(tmp_path, monkeypatch):
    """Issue #24：改图（内容变化）后 SHA256 变化，缓存失效走 live。"""
    import numpy as np
    from PIL import Image

    prob = np.zeros((256, 256), dtype=np.float32)

    monkeypatch.setattr(model_loader, "weight_file_exists", lambda: True)
    monkeypatch.setattr(model_loader, "torch_available", lambda: True)
    monkeypatch.setattr(model_loader, "mamba_available", lambda: True)
    monkeypatch.setattr(
        model_loader,
        "load_model",
        lambda: (_fake_model(), {"missing_count": 0, "unexpected_count": 0, "matched_ratio": 1.0}),
    )
    monkeypatch.setattr(model_loader, "preprocess", lambda p: "tensor")
    monkeypatch.setattr(model_loader, "infer", lambda m, t: prob)

    provider = get_provider("open_vmunet")
    img = _png(tmp_path)
    r1 = provider.analyze(img)
    assert r1["source"] == "live"

    # 改写同一文件（不同内容）→ SHA256 变化 → 缓存失效
    Image.new("RGB", (64, 64), (200, 0, 0)).save(img)
    r2 = provider.analyze(img)
    assert r2["source"] == "live"


def test_cache_key_includes_inference_config_version(monkeypatch, tmp_path):
    """Issue #24 补强：缓存 key 必须纳入推理配置版本。

    改配置版本但图/权重不变 → key 必须变化（否则旧缓存会错误命中）。
    """
    from forensics.kernels import provider_open

    img = _png(tmp_path)
    monkeypatch.setattr(model_loader, "weight_file_exists", lambda: True)

    monkeypatch.setattr(model_loader, "INFERENCE_CONFIG_VERSION", "v1")
    k1 = provider_open._cache_key(img)

    monkeypatch.setattr(model_loader, "INFERENCE_CONFIG_VERSION", "v2")
    k2 = provider_open._cache_key(img)

    assert k1 != k2, "changing inference config version must change the cache key"
    assert k1.endswith("-v1") and k2.endswith("-v2")


def test_analyze_exposes_cache_write_ok(tmp_path, monkeypatch):
    """禁止静默失败：live 结果应在 meta 中透出缓存写入状态。"""
    import numpy as np

    prob = np.zeros((256, 256), dtype=np.float32)
    prob[20:80, 20:80] = 0.9

    monkeypatch.setattr(model_loader, "weight_file_exists", lambda: True)
    monkeypatch.setattr(model_loader, "torch_available", lambda: True)
    monkeypatch.setattr(model_loader, "mamba_available", lambda: True)
    monkeypatch.setattr(
        model_loader,
        "load_model",
        lambda: (_fake_model(), {"missing_count": 0, "unexpected_count": 0, "matched_ratio": 1.0}),
    )
    monkeypatch.setattr(model_loader, "preprocess", lambda p: "tensor")
    monkeypatch.setattr(model_loader, "infer", lambda m, t: prob)

    provider = get_provider("open_vmunet")
    r = provider.analyze(_png(tmp_path))

    assert r["source"] == "live"
    assert r["meta"]["cache_write_ok"] is True
    assert r["meta"]["inference_config_version"] == model_loader.INFERENCE_CONFIG_VERSION
