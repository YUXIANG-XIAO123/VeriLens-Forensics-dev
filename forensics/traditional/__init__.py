"""传统取证线索包（契约 v1 §5）。

⚠️ 状态：占位 —— 由 Issue #4（庾杨发）实现真实四线索：
    analyze_ela / analyze_noise / analyze_ghost / analyze_edge → run_traditional 汇总。
当前占位实现保证 W1 骨架可冒烟（返回全零热力图、score=0）。
"""
from __future__ import annotations

import numpy as np


def run_traditional(image_path: str) -> dict:
    """汇总四线索，输出供内核包装与融合层消费。

    返回：
        {"heatmap": np.ndarray(0-1), "maps": {"ela","noise","ghost","edge": np.ndarray},
         "score": float(0-100), "regions": int}
    """
    # TODO(#4)：读取 image_path，调用真实四线索实现后替换本占位
    _ = image_path  # 占位期不使用输入
    h, w = 256, 256
    zero = np.zeros((h, w), dtype=np.float32)
    maps = {"ela": zero, "noise": zero, "ghost": zero, "edge": zero}
    return {"heatmap": zero.copy(), "maps": maps, "score": 0.0, "regions": 0}
