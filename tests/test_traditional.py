"""传统取证引擎冒烟测试（#4 起头版）。

运行：pytest tests/test_traditional.py
"""
import numpy as np
from PIL import Image

from forensics.traditional import run_traditional
from forensics.traditional.analyze_ela import analyze_ela


def _save_img(tmp_path, name="sample.png", size=(256, 256), color=(120, 130, 140)):
    p = tmp_path / name
    Image.new("RGB", size, color).save(p)
    return str(p)


def test_ela_shape(tmp_path):
    m = analyze_ela(_save_img(tmp_path))
    assert m.shape == (256, 256)
    assert m.dtype == np.float32
    assert m.min() >= 0.0 and m.max() <= 1.0


def test_run_traditional_structure(tmp_path):
    r = run_traditional(_save_img(tmp_path))
    assert set(r) == {"heatmap", "maps", "score", "regions"}
    assert set(r["maps"]) == {"ela", "noise", "ghost", "edge"}
    assert r["maps"]["noise"].shape == (256, 256)  # 骨架返回零图不崩
    assert 0.0 <= r["score"] <= 100.0
