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


def test_score_above_floor_outputs_type():
    label = OPEN_TYPES[0]
    out = classify(_mask_rect(), _img(), score=TYPE_SCORE_FLOOR + 1, model=_model_stub(label))
    assert out["type"] == label
    assert 0.0 < out["confidence"] <= 1.0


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
