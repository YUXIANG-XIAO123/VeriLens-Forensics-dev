"""传统取证线索包（契约 v1 §5 · 段1 保强度 / 段2 唯一聚合 §12）。

四线索：
- analyze_ela     ELA 重存误差（段1 ÷255 保强度）
- analyze_noise   NLMeans 残差局部 std（段1 ÷255 保强度）
- analyze_ghost   单质量重存误差（段1 ÷255 保强度）
- analyze_edge    Sobel 梯度幅值（段1 ÷255 保强度）

段1 归一化：各线索直接 ÷255 clip 到 [0,1]，保留绝对强度差异。
段2 聚合：score_from_map(S)（契约 §12.3，v1.3：连通域过滤 + 面积相对归一）。

v1.3 透明度修订（2026-09-11，代码评审处置）：
- 线索异常不再静默：失败线索被记录，返回 status="degraded" 并把 message 透传
  （契约 §7.2 降级透明不藏）；
- 失败线索的权重按剩余权重重新归一，分数不被静默稀释；
- 线索输出统一 resize（2D/3D 都处理），消除形状不匹配导致的整内核失败风险。

D12 假阳性处置（2026-09-16，分岔表授权「edge 降权/退出打分 + 调 k_log」，均不碰契约）：
- edge 权重 0.20 → 0.0（退出打分）：实测自然图像 edge 响应（0.026–0.271）是纹理复杂度
  而非篡改证据，为合成篡改样本（0.0055）的 10–108 倍，是系统性假阳性根因
  （docs/传统引擎假阳性实测记录_20260916.md）；线索图仍在 maps 输出，供人工复核与
  阶段 B 重标定；
- k_log 600 → 900：edge 退出后合成篡改样本在 k=600 仅 41.0（<45 门限），上调至 900
  得 46.8。可行窗 k∈[~830, ~1040]（上界受未篡改重存对照约束），900 取中偏假阳性安全侧；
- 已知代价（如实记录）：历史得分由 edge 抬升的样本在新参数下归零——JPEG 重压缩变体
  篡改样本（B3 基线 49.7）、A1 真实截图（74.4–79.9）。传统线索的检出能力回归
  「合成篡改块的 ELA/ghost 局部信号」，整体更保守；深度内核为主，待阶段 B 标定。
"""
from __future__ import annotations

from .analyze_edge import analyze_edge
from .analyze_ela import analyze_ela
from .analyze_ghost import analyze_ghost
from .analyze_noise import analyze_noise
from ..utils import score_from_map

import cv2
import numpy as np

# 四线索打分权重（未标定起点，阶段 B 标定后回写契约 §5.1）
# D12 处置（2026-09-16）：edge 退出打分（权重 0，线索图仍输出，见模块 docstring）
_W_BASE = {"ela": 0.375, "noise": 0.3125, "ghost": 0.3125, "edge": 0.0}

# 融合动态范围压缩系数（原 600；edge 退出后上调保合成篡改 ≥45，可行窗 k∈[~830, ~1040]）
_K_LOG = 900.0


def _run_or_zero(fn, name: str, image_path: str, ref_shape, failed: list) -> np.ndarray:
    """执行线索函数；失败时记录线索名并返回同尺寸零图（调用方需透传 degraded）。"""
    try:
        out = np.asarray(fn(image_path), dtype=np.float32)
        if out.ndim == 3:
            out = out.max(axis=2)  # 3 通道 → 取最大响应，避免融合时形状不匹配
        if out.shape != tuple(ref_shape):
            out = cv2.resize(out, (ref_shape[1], ref_shape[0]))
        return np.clip(out, 0.0, 1.0).astype(np.float32)
    except Exception as exc:  # 记录并降级，不静默
        failed.append(f"{name}({type(exc).__name__})")
        return np.zeros(tuple(ref_shape), dtype=np.float32)


def _normalize_weights(failed: list) -> dict:
    """失败线索剔除后按剩余权重归一（纯函数，供 run_traditional 与单测直调）。

    failed 元素形如 "noise(ValueError)"，取 "(" 前的线索名剔除。
    全部失败时返回空字典（调用方需兜底）。
    """
    weights = dict(_W_BASE)
    for f in failed:
        weights.pop(f.split("(")[0], None)
    total = sum(weights.values()) or 1.0
    return {k: v / total for k, v in weights.items()}


def _count_regions(mask_bin: np.ndarray) -> int:
    """统计可疑连通域数量（面积 ≥ 图面积 0.05% 的才算）。"""
    if mask_bin.sum() == 0:
        return 0
    count, _labels, stats, _ = cv2.connectedComponentsWithStats(mask_bin, 8)
    min_area = max(16, int(mask_bin.size * 0.0005))
    return sum(1 for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] >= min_area)


def run_traditional(image_path: str) -> dict:
    """汇总四线索，输出供内核包装与融合层消费（契约 §5）。

    段 1 · 归一化：四条线索各自 ÷255 clip 到 [0,1]（保强度）。
    融合：S = Σ w_i · clue_i（权重见 _W_BASE；线索失败时按剩余权重重新归一）
    段 2 · 唯一聚合：score_from_map(S)（契约 §12.3）。

    返回：
        {"heatmap", "maps", "score", "regions", "status", "message"}
        status ∈ {"ok", "degraded"}；degraded 时 message 说明失败线索。
    """
    ela = analyze_ela(image_path)  # 基准：ELA 必成功（失败直接抛出，由 provider 兜底）
    h, w = ela.shape

    failed: list = []
    maps_raw = {
        "ela": ela,
        "noise": _run_or_zero(analyze_noise, "noise", image_path, (h, w), failed),
        "ghost": _run_or_zero(analyze_ghost, "ghost", image_path, (h, w), failed),
        "edge": _run_or_zero(analyze_edge, "edge", image_path, (h, w), failed),
    }

    # 权重：失败线索剔除后按剩余权重归一（分数不被静默稀释）
    weights = _normalize_weights(failed)

    raw = np.zeros((h, w), dtype=np.float32)
    for k, wt in weights.items():
        raw += maps_raw[k] * wt

    # 动态范围压缩：raw 极端（clean 全图 ≈0.003，tampered 局部 ≈0.27，>90×），
    # 直接传 score_from_map 会被面积项压扁；log(1+k·x) 压缩同时保留相对排序。
    heatmap = np.clip(np.log1p(_K_LOG * raw) / np.log1p(_K_LOG * 1.0), 0.0, 1.0).astype(np.float32)
    regions = _count_regions((heatmap > 0.5).astype(np.uint8))

    # 段 2 · 唯一聚合（契约 §12.3，v1.3）
    score = score_from_map(heatmap)

    status = "degraded" if failed else "ok"
    message = ("传统取证线索分析完成（ELA/噪声/JPEG-ghost/边缘）" if not failed
               else f"部分线索失败（{', '.join(failed)}），已降级：剩余线索权重按比例重分配")

    return {"heatmap": heatmap, "maps": maps_raw, "score": score, "regions": regions,
            "status": status, "message": message}
