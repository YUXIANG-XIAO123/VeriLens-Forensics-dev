"""score_from_map —— 热力图/掩膜 → 0-100 分数（契约 §12 唯一聚合，全系统必须复用）。

段 2 · 唯一聚合（v1.2 未标定起点）：
https://github.com/YUXIANG-XIAO123/VeriLens-Forensics/blob/main/docs/architecture/%E5%86%85%E6%A0%B8%E6%8E%A5%E5%8F%A3%E5%A5%91%E7%BA%A6_v1.md

分量语义：
  tail_mean  top p_tail 尾部均值（用均值不用 max 防单点噪声）
  sqrt(r)    可疑像素占比（防大区域爆表）
  alpha      0.6 未标定起点，阶段 B 标定回写

边界行为（确定性实测，须写单测覆盖）：
  全 0 → 0.0
  全 1 → 100.0
  单像素=1 → ≈60
  0.5% 像素=1 → ≈63
  1%  像素=1 → ≈64
  8%  像素=1 → ≈71
"""
from __future__ import annotations

import numpy as np


def score_from_map(S: np.ndarray, p_tail: float = 0.99, alpha: float = 0.6) -> float:
    """从 0-1 热力图/掩膜 S 聚合出 0-100 可疑分。

    参数：
        S:      H×W float，值域 [0, 1]（契约 §12.2 段 1 各 provider 产出）
        p_tail: 尾部分位点（默认 0.99，取 top 1% 均值）
        alpha:  tail_mean 权重（默认 0.6，1-alpha 给 sqrt 面积项）

    返回：
        0-100 浮点数，保留 1 位小数
    """
    S = np.clip(S, 0.0, 1.0)
    if S.size == 0:
        return 0.0
    q = float(np.percentile(S, p_tail * 100))
    # v1.2-fix：可疑像素占比 <1% 时 q=0，S>=q 会选入全图稀释 tail_mean；
    # 下界取 max(q, 1e-6)，q=0 时退化为非零像素集。
    tail = S[S >= max(q, 1e-6)]
    tail_mean = float(np.mean(tail)) if tail.size else 0.0
    r = float(np.mean(S > 0.5))
    score = 100.0 * (alpha * tail_mean + (1 - alpha) * float(np.sqrt(r)))
    return round(float(np.clip(score, 0.0, 100.0)), 1)
