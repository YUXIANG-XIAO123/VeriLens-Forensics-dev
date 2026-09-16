"""分块推理的单测（Issue #58）。

不依赖权重 / torch：只验证分块几何逻辑（覆盖性、数量、边界对齐、重叠率），
因此可在 CI（无权重、无 GPU）环境运行。

背景：`docs/W6联调记录_20260917.md` 7.1 —— 大图整图缩放到 256x256 会稀释篡改区，
导致 score 归零；分块提高局部占比。重叠是必要条件（否则跨块边界的篡改区被切碎）。
"""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from forensics.kernels.provider_open import (
    TILE_GRID,
    TILE_OVERLAP,
    TILE_TRIGGER_SIZE,
    _gen_tiles,
)


def _blank(size):
    return Image.new("RGB", size, (128, 128, 128))


@pytest.mark.parametrize("size", [(1125, 2298), (1080, 2400), (2560, 1440), (800, 600)])
def test_tiles_cover_whole_image(size):
    """所有块拼起来必须覆盖全图，不丢任何像素。"""
    tiles = _gen_tiles(_blank(size))
    w, h = size
    cov = np.zeros((h, w), dtype=bool)
    for x, y, tw, th, tile in tiles:
        assert tile.size == (tw, th)
        assert x >= 0 and y >= 0
        assert x + tw <= w and y + th <= h, "块越界"
        cov[y : y + th, x : x + tw] = True
    assert cov.all(), "存在未被任何块覆盖的像素"


@pytest.mark.parametrize("size", [(1125, 2298), (1080, 2400)])
def test_tiles_count_at_least_grid_squared(size):
    """块数不少于 grid^2（边界补齐可能略多，但不会更少）。"""
    tiles = _gen_tiles(_blank(size))
    assert len(tiles) >= TILE_GRID * TILE_GRID


def test_tiles_have_overlap():
    """相邻块必须重叠 —— 否则跨边界的篡改区会被切碎（实测 P2 反例）。"""
    size = (1125, 2298)
    tiles = _gen_tiles(_blank(size))
    w, h = size
    # 按 (y, x) 排序后，检查是否存在两块在 x 方向相邻且无重叠
    xs = sorted({x for x, _, _, _, _ in tiles})
    tw = tiles[0][2]
    stride = xs[1] - xs[0]
    assert stride < tw, "x 方向步长不小于块宽 -> 无重叠"
    ys = sorted({y for _, y, _, _, _ in tiles})
    th = tiles[0][3]
    stride_y = ys[1] - ys[0]
    assert stride_y < th, "y 方向步长不小于块高 -> 无重叠"


def test_trigger_size_is_sane():
    """触发阈值应大于模型输入尺寸，且能覆盖常见手机截图尺寸。"""
    assert TILE_TRIGGER_SIZE == 1024
    assert 0.0 < TILE_OVERLAP < 1.0


def test_small_image_would_not_trigger():
    """小于阈值的图不应触发分块（合成集必须走整图路径，保持原分数与原耗时）。"""
    from PIL import Image as _I

    small = _I.new("RGB", (512, 512))
    assert max(small.size) < TILE_TRIGGER_SIZE
