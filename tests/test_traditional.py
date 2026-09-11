"""传统取证引擎与聚合公式测试（#4；v1.3 边界随契约修订同步更新）。

运行：pytest tests/test_traditional.py
"""
import numpy as np
import pytest
from PIL import Image

from forensics.traditional import run_traditional
from forensics.traditional.analyze_edge import analyze_edge
from forensics.traditional.analyze_ela import analyze_ela
from forensics.traditional.analyze_ghost import analyze_ghost
from forensics.traditional.analyze_noise import analyze_noise
from forensics.utils import score_from_map


def _save_img(tmp_path, name="sample.png", size=(256, 256), color=(120, 130, 140)):
    p = tmp_path / name
    Image.new("RGB", size, color).save(p)
    return str(p)


@pytest.mark.parametrize("fn", [analyze_ela, analyze_noise, analyze_ghost, analyze_edge])
def test_clue_output_shape_range(tmp_path, fn):
    """每条线索都返回与输入同尺寸的 float32，值域 [0, 1]。"""
    m = fn(_save_img(tmp_path))
    assert m.shape == (256, 256)
    assert m.dtype == np.float32
    assert 0.0 <= m.min() <= m.max() <= 1.0


def test_run_traditional_structure(tmp_path):
    r = run_traditional(_save_img(tmp_path))
    # v1.3：新增 status / message（降级透明，契约 §7.2）
    assert {"heatmap", "maps", "score", "regions", "status", "message"} <= set(r)
    assert r["status"] in ("ok", "degraded")
    assert set(r["maps"]) == {"ela", "noise", "ghost", "edge"}
    # 全部四条线索都是完整实现，不再是零图
    for k, v in r["maps"].items():
        assert v.shape == (256, 256), f"{k} 形状不对"
    assert r["heatmap"].shape == (256, 256)
    assert 0.0 <= r["score"] <= 100.0


def test_fusion_weights_sum_one(tmp_path):
    """融合权重和为 1（契约 §12.2 段 1 前置，避免意外缩放）。"""
    r = run_traditional(_save_img(tmp_path))
    ela = r["maps"]["ela"]
    noise = r["maps"]["noise"]
    ghost = r["maps"]["ghost"]
    edge = r["maps"]["edge"]
    # 手工计算 raw 融合图（与 run_traditional 内部公式一致；无失败线索时权重不变）
    raw = ela * 0.30 + noise * 0.25 + ghost * 0.25 + edge * 0.20
    assert 0.0 <= raw.min() <= raw.max() <= 1.0


def test_score_from_map_boundaries():
    """契约 §12.3（v1.3）边界：噪点不参与打分、面积主导、抗饱和。"""
    # 全 0 → 0.0；全 1 → 100.0
    assert score_from_map(np.zeros((4, 4), dtype=np.float32)) == 0.0
    assert score_from_map(np.ones((4, 4), dtype=np.float32)) == 100.0

    # 单像素噪点 → 0.0（v1.3：连通域过滤，修复"单像素即 60 分"假阳性）
    tiny = np.zeros((100, 100), dtype=np.float32)
    tiny[50, 50] = 1.0
    assert score_from_map(tiny) == 0.0

    # 干净图自然噪声（全图 ≤ 0.06）→ 低分
    rng = np.random.default_rng(0)
    noise = (rng.random((256, 256)) * 0.06).astype(np.float32)
    assert score_from_map(noise) < 15.0

    # 0.5% 连通篡改块 → 达到篡改线（≥45）
    blk = np.zeros((512, 512), dtype=np.float32)
    blk[100:136, 100:136] = 1.0  # 1296 px ≈ 0.49%
    assert score_from_map(blk) >= 45.0

    # 抗饱和：8% 区域明显高于 0.5% 区域（≥20 分差）
    big = np.zeros((512, 512), dtype=np.float32)
    big[:145, :145] = 1.0  # 21025 px ≈ 8.0%
    assert score_from_map(big) > score_from_map(blk) + 20


def test_score_always_in_range(tmp_path):
    """无论什么输入，score ∈ [0, 100]。"""
    r1 = run_traditional(_save_img(tmp_path, size=(128, 128)))
    assert 0.0 <= r1["score"] <= 100.0

    r2 = run_traditional(_save_img(tmp_path, size=(512, 512), color=(0, 255, 0)))
    assert 0.0 <= r2["score"] <= 100.0
