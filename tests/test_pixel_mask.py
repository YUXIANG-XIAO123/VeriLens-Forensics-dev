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


def test_spatial_prefers_block_mask(tmp_path, monkeypatch):
    """#129 / review B 档：空间描述必须基于块级掩膜，不能吃像素级。

    `method_note._spatial_of_mask()` 的 `groups` 语义是「连成片的块组数」，
    依赖「掩膜由网格块并集构成」这个前提。若把像素级掩膜传进去，
    连通域个数会退化成像素连通域数（可能几十），
    报告就会写出「掩膜呈 47 组独立块」这种明显不对的句子。

    本测做两件事：
      1. 证明块级与像素级掩膜的 groups 量级差异（2 vs 几十）
      2. 用 spy 断言 describe_method 实际传给 _spatial_of_mask 的是
         meta.mask_block_path（块级），而不是 mask_path（像素级）
    """
    import numpy as np
    from PIL import Image

    from forensics import method_note as mn

    h, w = 240, 240
    # 块级：两块互不相邻的 40x40 矩形 → groups 应为 2
    block = np.zeros((h, w), np.uint8)
    block[20:60, 20:60] = 255
    block[180:220, 180:220] = 255
    # 像素级：满图散布 3x3 小点 → 连通域数量远超 2
    pixel = np.zeros((h, w), np.uint8)
    for y in range(10, h - 10, 20):
        for x in range(10, w - 10, 20):
            pixel[y:y + 3, x:x + 3] = 255

    pb = tmp_path / "block.png"
    pp = tmp_path / "pixel.png"
    Image.fromarray(block).save(pb)
    Image.fromarray(pixel).save(pp)

    g_block = mn._spatial_of_mask(str(pb))
    g_pixel = mn._spatial_of_mask(str(pp))
    assert g_block is not None and g_pixel is not None
    assert g_block["groups"] == 2, g_block
    assert g_pixel["groups"] > 2, g_pixel   # 像素级会把块组数算爆

    # spy：记录 describe_method 内部实际传给 _spatial_of_mask 的路径
    seen = {}
    orig = mn._spatial_of_mask

    def spy(path):
        seen["path"] = path
        return orig(path)

    monkeypatch.setattr(mn, "_spatial_of_mask", spy)

    deep = {
        "provider": "ui_unet",
        "status": "ok",
        "score": 70.0,
        "mask_path": str(pp),                      # 像素级主路
        "heatmap_path": None,
        "meta": {"mask_block_path": str(pb)},      # 块级对照档
    }
    mn.describe_method(deep, {}, {"score": 70.0, "risk_level": "高"})

    assert seen.get("path") == str(pb), (
        "空间描述应读 meta.mask_block_path（块级），实际读到 %r" % seen.get("path")
    )


def test_spatial_falls_back_to_mask_path_for_v1(tmp_path, monkeypatch):
    """v1 旧结果没有 mask_block_path，此时 mask_path 本身就是块级，应回退使用。"""
    import numpy as np
    from PIL import Image

    from forensics import method_note as mn

    block = np.zeros((120, 120), np.uint8)
    block[10:40, 10:40] = 255
    pb = tmp_path / "v1_block.png"
    Image.fromarray(block).save(pb)

    seen = {}
    orig = mn._spatial_of_mask

    def spy(path):
        seen["path"] = path
        return orig(path)

    monkeypatch.setattr(mn, "_spatial_of_mask", spy)
    monkeypatch.setattr(mn, "_spatial_of_mask", spy)

    deep = {"provider": "ui_unet", "status": "ok", "score": 70.0,
            "mask_path": str(pb), "heatmap_path": None,
            "meta": {}}                              # 无 mask_block_path
    mn.describe_method(deep, {}, {"score": 70.0, "risk_level": "高"})
    assert seen.get("path") == str(pb), seen
