"""Q3 类型判别模块测试：特征提取的确定性与边界安全。"""
import numpy as np
import pytest

from forensics.type_classifier import FEATURE_NAMES, extract_features


def _img(h=120, w=200):
    """构造一张有纹理的合成图，避免全零导致特征退化。"""
    rng = np.random.default_rng(20260928)
    return rng.integers(0, 256, size=(h, w, 3), dtype=np.uint8)


def _mask_rect(h=120, w=200):
    m = np.zeros((h, w), np.uint8)
    m[30:50, 40:90] = 255
    return m


def test_feature_vector_has_declared_length():
    x = extract_features(_mask_rect(), _img())
    assert x.shape == (len(FEATURE_NAMES),)
    assert np.all(np.isfinite(x)), "特征不得出现 NaN/Inf"


def test_features_are_deterministic():
    a = extract_features(_mask_rect(), _img())
    b = extract_features(_mask_rect(), _img())
    assert np.array_equal(a, b)


def test_empty_mask_yields_finite_features():
    x = extract_features(np.zeros((60, 80), np.uint8), _img(60, 80))
    assert np.all(np.isfinite(x))
    assert x[FEATURE_NAMES.index("n_components")] == 0
    assert x[FEATURE_NAMES.index("area_frac_total")] == 0


def test_two_similar_blocks_score_higher_shape_similarity_than_one():
    one = np.zeros((120, 200), np.uint8)
    one[30:50, 40:90] = 255
    two = one.copy()
    two[70:90, 120:170] = 255  # 与第一块同尺寸，模拟同图复制
    s1 = extract_features(one, _img())[FEATURE_NAMES.index("shape_sim_max")]
    s2 = extract_features(two, _img())[FEATURE_NAMES.index("shape_sim_max")]
    assert s2 >= s1


# --------------------------------------------------------- 闸门与降级（Q3）
from forensics.type_classifier import OPEN_TYPES, TYPE_SCORE_FLOOR, classify  # noqa: E402


def _model_stub(label="splice", n=len(FEATURE_NAMES)):
    """构造一个把权重全压在 label 上的最小可用模型。"""
    classes = ["copy_move", "splice", "inpaint", "insertion", "replacement"]
    coef = np.zeros((len(classes), n))
    coef[classes.index(label), 0] = 5.0
    return {"features": list(FEATURE_NAMES), "mean": [0.0] * n, "scale": [1.0] * n,
            "coef": coef.tolist(), "intercept": [0.0] * len(classes), "classes": classes}


def test_score_gate_blocks_low_score():
    out = classify(_mask_rect(), _img(), score=TYPE_SCORE_FLOOR, model=_model_stub())
    assert out["type"] == "unknown"
    assert "门槛" in out["reason"]


def _open_one(monkeypatch, label="inpaint"):
    """把 OPEN_TYPES 临时置为单类。

    产品当前的开放清单可能为空（线上条件无一类达标），因此断言不得依赖
    `OPEN_TYPES[0]` 的存在，必须显式构造开放状态。
    """
    import forensics.type_classifier as tc
    monkeypatch.setattr(tc, "OPEN_TYPES", (label,))
    return label


def test_score_above_floor_outputs_type(monkeypatch):
    label = _open_one(monkeypatch)
    out = classify(_mask_rect(), _img(), score=TYPE_SCORE_FLOOR + 1, model=_model_stub(label))
    assert out["type"] == label
    assert 0.0 < out["confidence"] <= 1.0


def test_no_type_open_yields_unknown(monkeypatch):
    """产品当前状态：线上条件无一类达标，任何判别结果都不得对外输出。"""
    import forensics.type_classifier as tc
    monkeypatch.setattr(tc, "OPEN_TYPES", ())
    out = tc.classify(_mask_rect(), _img(), score=90.0, model=_model_stub("inpaint"))
    assert out["type"] == "unknown"
    assert "无类型通过" in out["reason"]


def test_missing_model_degrades_to_unknown():
    out = classify(_mask_rect(), _img(), score=90.0, model=None)
    # 本机若无 weights/type_clf.json，应降级为 unknown 而不是抛异常
    assert out["type"] in ("unknown",) + OPEN_TYPES


def test_closed_class_degrades_to_unknown(monkeypatch):
    import forensics.type_classifier as tc
    monkeypatch.setattr(tc, "OPEN_TYPES", ("copy_move",))
    out = tc.classify(_mask_rect(), _img(), score=90.0, model=_model_stub("splice"))
    assert out["type"] == "unknown"
    assert "逐类门槛" in out["reason"]


def test_none_score_degrades_to_unknown():
    out = classify(_mask_rect(), _img(), score=None, model=_model_stub())
    assert out["type"] == "unknown"


# ------------------------------------------------- 概率图特征来源（2026-09-28）
def test_prob_map_is_used_for_features(monkeypatch):
    """提供概率图时，特征须取自概率图阈值化结果，而不是传入的块级掩膜。

    背景：块级掩膜最多十几个矩形块，形状特征接近为零，线上判别会无条件塌向单类。
    """
    import forensics.type_classifier as tc

    seen = {}
    real = tc.extract_features

    def spy(mask, image):
        seen["mask"] = np.asarray(mask).copy()
        return real(mask, image)

    monkeypatch.setattr(tc, "extract_features", spy)

    label = _open_one(monkeypatch)
    prob = np.zeros((120, 200), np.float32)
    prob[30:50, 40:90] = 0.9          # 高于 PROB_THRESH
    out = tc.classify(np.zeros((120, 200), np.uint8), _img(), score=90.0,
                      model=_model_stub(label), prob=prob)

    m = seen["mask"]
    assert m.dtype == np.uint8
    assert m[35, 50] == 255, "概率图高于阈值处应为前景"
    assert m[0, 0] == 0
    assert out["type"] == label


def test_prob_wrong_shape_falls_back_to_block_mask(monkeypatch):
    """概率图尺寸与原图不符时，退回使用调用方传入的掩膜，不得抛异常。"""
    import forensics.type_classifier as tc

    seen = {}
    real = tc.extract_features

    def spy(mask, image):
        seen["mask"] = np.asarray(mask).copy()
        return real(mask, image)

    monkeypatch.setattr(tc, "extract_features", spy)

    mask = _mask_rect()
    tc.classify(mask, _img(), score=90.0, model=_model_stub(_open_one(monkeypatch)),
                prob=np.zeros((10, 10), np.float32))
    assert np.array_equal(seen["mask"], mask)


def test_prob_below_threshold_yields_empty_foreground(monkeypatch):
    """概率图全部低于阈值时应得到空前景，特征保持有限值。"""
    import forensics.type_classifier as tc

    seen = {}
    real = tc.extract_features

    def spy(mask, image):
        seen["mask"] = np.asarray(mask).copy()
        return real(mask, image)

    monkeypatch.setattr(tc, "extract_features", spy)

    # 空前景时全部特征为 0，用偏置让开放类在并列中胜出，使断言有确定含义
    label = _open_one(monkeypatch)
    mdl = _model_stub(label)
    mdl["intercept"] = [1.0 if c == label else 0.0 for c in mdl["classes"]]
    out = tc.classify(_mask_rect(), _img(), score=90.0, model=mdl,
                      prob=np.full((120, 200), 0.2, np.float32))
    assert seen["mask"].max() == 0
    assert out["type"] == label

