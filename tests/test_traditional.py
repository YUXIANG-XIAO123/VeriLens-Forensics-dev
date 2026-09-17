"""传统取证引擎与聚合公式测试（#4；v1.3 边界随契约修订同步更新）。

D12（2026-09-16）门：
- 合成集双向门（仓库内 fixtures）：clean == 0.0，tampered >= 45；
- 自然纹理假阳性回归锁：高边缘纹理图 <= 25；
- edge 权重锁定。

2026-09-17 方案 D（归一口径改为「局部异常」，见 forensics/traditional/__init__.py）：
- edge 恢复参与打分，标定权重 0.05（历史 0.20 是绝对幅值刻度下的值）；
- 上述「合成集双向门」「自然纹理锁」在异常口径下依旧成立（实测均通过）；
- 新增：C 组高 edge 密度样本在异常口径下必须 <= 25（旧口径 94.1）。

运行：pytest tests/test_traditional.py
"""
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from forensics.traditional import run_traditional, _W_BASE, _normalize_weights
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


def test_fusion_weights_sum_one():
    """融合权重和为 1（契约 §12.2 段 1 前置，避免意外缩放）。"""
    # 直接验证权重字典本身，而非恒真的 raw ∈ [0,1]
    assert sum(_W_BASE.values()) == pytest.approx(1.0, abs=1e-6)
    assert set(_W_BASE) == {"ela", "noise", "ghost", "edge"}
    # 2026-09-17 方案 D：归一口径改为「局部异常」后 edge 恢复参与打分。
    # 权重为 0.05 而非历史值 0.20 —— 0.20 是绝对幅值刻度下的标定值，
    # 那个刻度下 edge 会让高纹理图全线爆表（实测 C 组 94.1）。
    assert _W_BASE["edge"] == pytest.approx(0.05, abs=1e-6), \
        "edge 权重 0.05（方案 D 标定值），改动需重跑标定"
    for k, v in _W_BASE.items():
        assert v > 0, f"{k} 权重应为正数"


def test_normalize_weights_on_failure():
    """任一线索失败后，剩余权重按比例重归一，和仍为 1。

    直接调用被测源码函数 _normalize_weights（不在测试内重新实现归一化，
    否则"正数集除以自身总和"是数学恒等式，无鉴别力）。
    """
    # 逐个剔除：键集合正确减少，且权重和仍为 1
    for removed in _W_BASE:
        w = _normalize_weights([f"{removed}(ValueError)"])
        assert set(w) == set(_W_BASE) - {removed}, \
            f"剔除 {removed} 后键集合应为 {set(_W_BASE) - {removed}}，实际 {set(w)}"
        assert sum(w.values()) == pytest.approx(1.0, abs=1e-6), \
            f"剔除 {removed} 后重归一权重和 ≠ 1"
        # 每个剩余权重非负；edge 已锁 0（D12），重归一后保持 0 不视为异常
        for k, v in w.items():
            assert v >= 0
            if k != "edge":
                assert v > 0

    # 全部失败 → 空字典（调用方需兜底，不会 KeyError）
    assert _normalize_weights([f"{k}(ValueError)" for k in _W_BASE]) == {}

    # 无失败 → 原权重不变（除以总和小幅浮点误差，用 approx）
    w0 = _normalize_weights([])
    assert set(w0) == set(_W_BASE)
    for k in w0:
        assert w0[k] == pytest.approx(_W_BASE[k], abs=1e-6)

    # 非法/未知线索名 → 不影响权重（容错：剔除不存在的键是 no-op）
    w_unknown = _normalize_weights(["unknown(ValueError)"])
    for k in w_unknown:
        assert w_unknown[k] == pytest.approx(_W_BASE[k], abs=1e-6)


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


def test_synthetic_gate_on_fixtures():
    """D12 双向门（仓库内合成 fixtures）：clean == 0.0，tampered >= 45。"""
    data_dir = Path(__file__).resolve().parents[1] / "examples" / "testdata"
    r_clean = run_traditional(str(data_dir / "clean_sample.png"))
    r_tam = run_traditional(str(data_dir / "tampered_sample.png"))
    assert r_clean["score"] == 0.0, f"合成干净样本应 0.0，实际 {r_clean['score']:.1f}"
    assert r_tam["score"] >= 45.0, f"合成篡改样本应 ≥45，实际 {r_tam['score']:.1f}"


def test_natural_texture_no_false_positive(tmp_path):
    """D12 回归锁：高边缘自然纹理图不得假阳性（旧参数 62.9 → 新参数 ≤ 25）。

    素材配方固定（seed 42 高斯模糊白噪声），edge 均值 ≈0.09，
    等价于实测自然照片（nature.jpg edge 0.0924）的纹理量级。
    """
    rng = np.random.default_rng(42)
    img = cv2.GaussianBlur(
        rng.integers(0, 256, (512, 512, 3), dtype=np.uint8), (0, 0), 2.0
    )
    p = tmp_path / "natural_texture.png"
    Image.fromarray(img).save(p)

    r = run_traditional(str(p))
    assert r["score"] <= 25.0, f"自然纹理图假阳性：score={r['score']:.1f}"
    # edge 退出打分但线索图仍输出（供目视排查），不得退化为零图
    assert r["maps"]["edge"].mean() > 0.05
    assert set(r["maps"]) == {"ela", "noise", "ghost", "edge"}


def test_high_edge_density_fixtures_no_false_positive():
    """D12 review-4.1 补齐：高 edge 密度（>0.15）入库样本回归锁（<=25）。

    三张自造真实排版样本（文字页/聊天界面/票据，占位内容无隐私），
    旧参数复算 87.9-88.1（假阳性区间），修复后须 <=25；
    同时校验 edge 密度确属高档（>0.15），防样本被意外替换成低密图。
    """
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads(
        (root / "tests" / "fixtures" / "negative" / "manifest.json").read_text(encoding="utf-8")
    )
    c_samples = [s for s in manifest["samples"] if s.get("group") == "C" and s.get("in_repo")]
    assert len(c_samples) >= 3, "高档分组入库样本不应少于 3 张（review 4.1）"
    for s in c_samples:
        r = run_traditional(str(root / s["path_repo"]))
        assert r["score"] <= 25.0, f"{s['id']} {s['file']} 高档假阳性：score={r['score']:.1f}"
        assert r["maps"]["edge"].mean() > 0.15, f"{s['id']} edge 密度应属高档（>0.15）"
        assert r["maps"]["edge"].mean() == pytest.approx(s["edge_density"], abs=0.01), \
            f"{s['id']} 与 manifest 登记的 edge_density 不符，样本可能被替换"
