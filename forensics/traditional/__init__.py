"""传统取证线索包（契约 v1 §5）。

进度（#4 起头版）：
- analyze_ela     ✅ ELA 完整实现（线索模板）
- analyze_noise   ⏳ 骨架（TODO #4 实现）
- analyze_ghost   ⏳ 骨架（TODO #4 实现）
- analyze_edge    ⏳ 骨架（TODO #4 实现）

未实现的线索在汇总时返回与 ELA 同尺寸的全零图，保证管线始终可跑。
"""
from __future__ import annotations

from .analyze_edge import analyze_edge
from .analyze_ela import analyze_ela
from .analyze_ghost import analyze_ghost
from .analyze_noise import analyze_noise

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

    返回：
        {"heatmap": np.ndarray(0-1), "maps": {ela/noise/ghost/edge: np.ndarray},
         "score": float(0-100), "regions": int}
    """
    ela = analyze_ela(image_path)  # 必成功
    h, w = ela.shape

    noise = _run_or_zero(analyze_noise, image_path, (h, w))
    ghost = _run_or_zero(analyze_ghost, image_path, (h, w))
    edge = _run_or_zero(analyze_edge, image_path, (h, w))

    # 初版：heatmap 暂以 ELA 为主（其余线索就绪后按融合口径合成，见契约 §6）
    heatmap = np.clip(ela, 0.0, 1.0)
    regions = _count_regions((heatmap > 0.5).astype(np.uint8))

    # 初版评分口径（与契约风险分档衔接；Owner 定稿前仅供参考）：
    # p95/p99 高响应权重 + 面积惩罚，范围 0-100
    p95 = float(np.percentile(heatmap, 95))
    p99 = float(np.percentile(heatmap, 99))
    area = float(np.mean(heatmap > 0.5))
    score = round(max(0.0, min(100.0, p95 * 45 + p99 * 30 + area * 20 + min(regions, 8) * 3)), 2)

    maps = {"ela": ela, "noise": noise, "ghost": ghost, "edge": edge}
    return {"heatmap": heatmap, "maps": maps, "score": score, "regions": regions}
