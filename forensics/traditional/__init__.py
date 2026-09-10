"""传统取证线索包（契约 v1 §5 · 段1 保强度 / 段2 唯一聚合 §12）。

进度（#4）：
- analyze_ela     ✅ ELA 完整实现（段1 ÷255 保强度）
- analyze_noise   ✅ NLMeans 残差局部 std（段1 ÷255 保强度）
- analyze_ghost   ✅ 单质量重存误差（段1 ÷255 保强度）
- analyze_edge    ✅ Sobel 梯度幅值（段1 ÷255 保强度）

段1 归一化：各线索直接 ÷255 clip 到 [0,1]，保留绝对强度差异（clean 全图响应
天然低，tampered 局部异常天然高）。段2 聚合全系统唯一：score_from_map(S)
（契约 §12.3，forensics/utils/scoring.py）。
"""
from __future__ import annotations

from .analyze_edge import analyze_edge
from .analyze_ela import analyze_ela
from .analyze_ghost import analyze_ghost
from .analyze_noise import analyze_noise
from ..utils import score_from_map

import cv2
import numpy as np


def _run_or_zero(fn, image_path, ref_shape):
    """安全执行线索函数；未实现/异常时返回与 ref 同尺寸零图。"""
    try:
        out = np.asarray(fn(image_path), dtype=np.float32)
        if out.ndim == 2:
            out = cv2.resize(out, (ref_shape[1], ref_shape[0]))
        return out
    except (NotImplementedError, Exception):
        return np.zeros(ref_shape, dtype=np.float32)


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
    融合：S = 0.30·ela + 0.25·noise + 0.25·ghost + 0.20·edge
          权重依据：ELA 对 JPEG 压缩历史最直接给最高权重；noise/ghost 对
          设备/压缩历史各 0.25；edge 对抠图边界敏感但易误报给 0.20。
          待阶段 B 标定后回写契约 §5.1。
    段 2 · 唯一聚合：score_from_map(S)（契约 §12.3）。

    返回：
        {"heatmap": np.ndarray(0-1), "maps": {ela/noise/ghost/edge: np.ndarray},
         "score": float(0-100), "regions": int}
    """
    ela = analyze_ela(image_path)  # 必成功
    h, w = ela.shape

    noise = _run_or_zero(analyze_noise, image_path, (h, w))
    ghost = _run_or_zero(analyze_ghost, image_path, (h, w))
    edge = _run_or_zero(analyze_edge, image_path, (h, w))

    # 段 1 · 融合（契约 §12.2 + 段 2 前置）
    raw = ela * 0.30 + noise * 0.25 + ghost * 0.25 + edge * 0.20
    # 对数压缩：raw 动态范围极端（clean 全图 ≈ 0.003，tampered 局部可达 0.27，
    # 超过 90×），直接传给 score_from_map 会被 sqrt(r) 压扁到 ≤6 分。
    # 用 log(1 + k·x) 把动态范围压缩到 [0, ~1]，同时保留相对排序。
    k = 600.0  # 经验系数：使 clean 全图 ≈0.05-0.3, tampered 尾部 ≈0.4-0.9
    heatmap = np.clip(np.log1p(k * raw) / np.log1p(k * 1.0), 0.0, 1.0).astype(np.float32)
    regions = _count_regions((heatmap > 0.5).astype(np.uint8))

    # 段 2 · 唯一聚合（契约 §12.3）——全系统必须复用，禁止自创公式
    score = score_from_map(heatmap)

    maps = {"ela": ela, "noise": noise, "ghost": ghost, "edge": edge}
    return {"heatmap": heatmap, "maps": maps, "score": score, "regions": regions}
