"""深度内核适配层测试（Issue #5）。

真实推理依赖 torch + mamba_ssm + 权重（不在 CI 环境），这里验证：
- 权重路径解析优先级（环境变量优先）
- 无权重/无 torch 时 is_ready()=False、available()=False
- analyze() 失败时返回中文提示、不抛异常（Fail Gracefully）
- 用 monkeypatch 假模型验证 score 走 score_from_map、meta 字段、degraded 降级
"""
from pathlib import Path

from forensics import model_loader
from forensics.kernels import get_provider


def _png(tmp_path) -> str:
    from PIL import Image

    p = tmp_path / "sample.png"
    Image.new("RGB", (64, 64), (10, 20, 30)).save(p)
    return str(p)


def test_weight_path_env_priority(monkeypatch):
    monkeypatch.setenv("VMUNET_WEIGHT_PATH", "C:/nonexistent/x.pth")
    assert model_loader.get_weight_path() == "C:/nonexistent/x.pth"


def test_is_ready_false_without_weights():
    assert model_loader.is_ready() is False


def test_open_provider_not_available_without_weights():
    assert get_provider("open_vmunet").available() is False


def test_open_analyze_fails_gracefully(tmp_path):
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
