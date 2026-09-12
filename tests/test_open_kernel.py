"""深度内核适配层测试（Issue #5）。

真实推理依赖 torch + mamba_ssm + 权重（不在 CI 环境），这里验证：
- 权重路径解析优先级（环境变量优先）
- 无权重/无 torch 时 is_ready()=False、available()=False
- analyze() 失败时返回中文提示、不抛异常（Fail Gracefully）
"""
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
