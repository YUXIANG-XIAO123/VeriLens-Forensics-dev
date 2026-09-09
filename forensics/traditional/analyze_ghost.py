"""JPEG Ghost（双重压缩痕迹）— 传统线索 3（骨架，TODO #4）。

思路（自行实现）：
1. 以不同 JPEG 质量（如 100/95/90/85/75）对图像连续重存，观察尺寸变化曲线；
2. 原生 JPEG 在"低于其原始质量"的重存下尺寸会明显跳变（ghost）；
3. 篡改区因压缩历史不同，其 ghost 质量点与周边不一致 → 定位差异区域，归一化 0-1 输出。

输出约定（与 analyze_ela 一致）：float32 数组，0-1，与输入图同高宽。
"""
from __future__ import annotations

import numpy as np


def analyze_ghost(image_path: str) -> np.ndarray:
    # TODO(#4)：实现 JPEG Ghost 分析
    raise NotImplementedError("analyze_ghost 待实现")
