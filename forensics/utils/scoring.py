"""score_from_map —— 热力图/掩膜 → 0-100 分数（契约 §12 唯一聚合，全系统必须复用）。

段 2 · 唯一聚合（v1.3，2026-09-11 修订）
修订依据（代码评审：单像素过线 + 分数饱和）：
  1) 连通域过滤：剔除面积 < max(4, min_area_frac·N) 的孤立连通域
     —— 修复「单个噪点像素即得 60 分、越过 45 阈值」的假阳性；
  2) 面积相对归一：area = sqrt(min(r / r_ref, 1.0))
     —— 修复饱和（此前面积 0.5%→8% 仅 +13%，改一字与换大块同分）；
  3) alpha 0.6 → 0.5（强度/面积更平衡）；参数仍为未标定起点，阶段 B 标定回写。

分量语义：
  tail_mean  top p_tail 尾部均值（在过滤后的图上取，用均值不用 max）
  area       sqrt(min(r / r_ref, 1))，r = 可疑像素占比，r_ref = 参考满面积
  alpha      0.5，未标定起点（与融合 0.7/0.3 同性质）

边界行为（512×512 确定性实测，单测须覆盖）：
  全 0 → 0.0        干净噪声（≤0.06） → 0.0     单像素 → 0.0
  0.1% → ≈57        0.5% → ≈66                  2% → ≈82
  8% → 100.0        全 1 → 100.0
"""
from __future__ import annotations

import cv2
import numpy as np


def _filter_small_components(S: np.ndarray, min_area_frac: float) -> np.ndarray:
    """剔除面积过小的孤立连通域（噪点），其余响应保留原值。"""
    mask = (S > 0.5).astype(np.uint8)
    if mask.sum() == 0:
        return np.zeros_like(S, dtype=np.float32)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    min_area = max(4, int(S.size * min_area_frac))
    keep = np.zeros_like(mask)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= min_area:
            keep[labels == i] = 1
    return (S * keep).astype(np.float32)


def score_from_map(S: np.ndarray, p_tail: float = 0.99, alpha: float = 0.5,
                   r_ref: float = 0.05, min_area_frac: float = 0.0005) -> float:
    """从 0-1 热力图/掩膜 S 聚合出 0-100 可疑分（契约 §12.3，v1.3）。

    参数：
        S:              H×W float，值域 [0, 1]（契约 §12.2 段 1 各 provider 产出）
        p_tail:         尾部分位点（默认 0.99，取 top 1% 均值）
        alpha:          tail_mean 权重（默认 0.5；1-alpha 给面积项）
        r_ref:          面积项参考满面积占比（默认 0.05，即 5% 面积视为满面积）
        min_area_frac:  连通域最小面积占比（默认 0.05% 图面积，小于此视为噪点剔除）

    返回：
        0-100 浮点数，保留 1 位小数
    """
    S = np.clip(np.asarray(S, dtype=np.float32), 0.0, 1.0)
    if S.size == 0:
        return 0.0

    Sf = _filter_small_components(S, min_area_frac)
    r = float(np.mean(Sf > 0.5))
    if r <= 0.0:
        return 0.0

    q = float(np.percentile(Sf, p_tail * 100))
    tail = Sf[Sf >= max(q, 1e-6)]
    tail_mean = float(np.mean(tail)) if tail.size else 0.0
    area = float(np.sqrt(min(r / r_ref, 1.0)))
    score = 100.0 * (alpha * tail_mean + (1.0 - alpha) * area)
    return round(float(np.clip(score, 0.0, 100.0)), 1)
