"""#129 像素级定位升级 · 纯函数单测（CI 可跑，无 torch/权重依赖）。

运行：pytest tests/test_pixel_mask.py -q

覆盖：
- binarize_prob_map：阈值边界（==thr 归 255）、全 0/全 1、dtype、自定义阈值
- block_union_mask：空 hit、单块、多块、重叠块并集
- 常量与契约：INFERENCE_CONFIG_VERSION v2、MASK_THRESH=0.5、meta 字段口径
"""
import numpy as np
import pytest

from forensics.kernels import provider_ui_unet as pui


# ---------------------------------------------------------------- binarize_prob_map
def test_binarize_threshold_boundary_inclusive():
    """≥ 0.5 归 255（含边界），< 0.5 归 0。"""
    pm = np.array([[0.0, 0.49], [0.5, 1.0]], np.float32)
    out = pui.binarize_prob_map(pm)
    assert out.tolist() == [[0, 0], [255, 255]]


def test_binarize_all_zero_and_all_one():
    pm = np.zeros((4, 4), np.float32)
    assert pui.binarize_prob_map(pm).max() == 0
    pm1 = np.ones((4, 4), np.float32)
    assert pui.binarize_prob_map(pm1).min() == 255


def test_binarize_dtype_and_shape():
    pm = np.random.rand(8, 6).astype(np.float32)
    out = pui.binarize_prob_map(pm)
    assert out.dtype == np.uint8
    assert out.shape == pm.shape


def test_binarize_custom_threshold():
    pm = np.array([[0.3, 0.6, 0.8]], np.float32)
    assert pui.binarize_prob_map(pm, thresh=0.7).tolist() == [[0, 0, 255]]


def test_binarize_default_threshold_matches_const():
    """默认阈值必须与 MASK_THRESH 常量一致（口径单源）。"""
    pm = np.full((2, 2), pui.MASK_THRESH - 1e-6, np.float32)
    assert pui.binarize_prob_map(pm).max() == 0


# ---------------------------------------------------------------- block_union_mask
def test_block_union_empty_hits():
    tiles = [((0, 0, 10, 10), (0, 0)), ((10, 10, 20, 20), (1, 1))]
    mask = pui.block_union_mask(tiles, [False, False], 20, 20)
    assert mask.shape == (20, 20)
    assert mask.max() == 0


def test_block_union_single_hit():
    tiles = [((0, 0, 10, 10), (0, 0)), ((10, 10, 20, 20), (1, 1))]
    mask = pui.block_union_mask(tiles, [True, False], 20, 20)
    assert mask[:10, :10].min() == 255
    assert mask[10:, 10:].max() == 0


def test_block_union_overlapping_tiles_union():
    """重叠块（overlap 20% 场景）取并集，后写不覆盖先写。"""
    tiles = [((0, 0, 12, 12), (0, 0)), ((10, 10, 22, 22), (1, 1))]
    mask = pui.block_union_mask(tiles, [True, True], 22, 22)
    assert mask[0:12, 0:12].min() == 255
    assert mask[10:22, 10:22].min() == 255
    assert mask[12:, :10].max() == 0   # 交集外区域仍为 0


def test_block_union_dtype():
    tiles = [((0, 0, 5, 5), (0, 0))]
    mask = pui.block_union_mask(tiles, [True], 5, 5)
    assert mask.dtype == np.uint8


# ---------------------------------------------------------------- 契约常量
def test_config_version_bumped_to_v2():
    """#129：掩膜语义变更必须递增 INFERENCE_CONFIG_VERSION。"""
    assert pui.INFERENCE_CONFIG_VERSION == "v2"


def test_mask_thresh_matches_type_classifier_prob_thresh():
    """#129：像素级阈值与 type_classifier.PROB_THRESH 同源同值（0.5）。"""
    from forensics.type_classifier import PROB_THRESH
    assert pui.MASK_THRESH == PROB_THRESH == 0.5


def test_score_constants_untouched():
    """红线：判据参数（T_THRESH/K_CONNECT）不得随 #129 改动。"""
    assert pui.T_THRESH == 0.95
    assert pui.K_CONNECT == 2
