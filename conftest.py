"""pytest 根配置：确保仓库根在 sys.path（使 import app / import forensics 稳定可用）。

背景：直接调用 pytest 时（而非 python -m pytest），仓库根不会自动加入 sys.path，
会导致 tests 里 import app.* 失败。根目录存在 conftest.py 后，pytest 会将其所在
目录加入 sys.path，从而消除这一环境差异。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


import pytest


@pytest.fixture
def no_weights(monkeypatch, tmp_path):
    """制造「无权重」环境，用于测试降级行为。

    ★ 背景（2026-09-19 Owner）：运行版带有真实权重（vmunet / doc_unet / ui_unet），
      而 `test_open_kernel.py` / `test_kernels.py` 里若干用例**假设没有任何权重**，
      直接跑必然失败 —— 这是**环境依赖缺陷**，不是功能回归。

      本 fixture 把各内核的权重路径显式指向不存在的位置，
      并把已加载模型的缓存清掉，使断言与环境无关。
    """
    missing = str(tmp_path / "nonexistent_weight")
    for var in ("VMUNET_WEIGHT_PATH", "DOC_UNET_WEIGHT_PATH",
                "UI_UNET_WEIGHT_PATH", "VERILENS_CLS_WEIGHT"):
        monkeypatch.setenv(var, missing)

    # 清掉可能已加载的模型缓存（否则缓存中的模型仍可用，断言不成立）
    try:
        from forensics import model_loader
        for attr in ("_MODEL", "_MODEL_CACHE", "_CACHE"):
            cache = getattr(model_loader, attr, None)
            if isinstance(cache, dict):
                cache.clear()
    except Exception:
        pass
    try:
        from forensics.kernels import provider_open, provider_doc_unet, provider_ui_unet
        for mod in (provider_open, provider_doc_unet, provider_ui_unet):
            for attr in ("_MODEL_CACHE", "_CACHE"):
                cache = getattr(mod, attr, None)
                if isinstance(cache, dict):
                    cache.clear()
    except Exception:
        pass
    yield
