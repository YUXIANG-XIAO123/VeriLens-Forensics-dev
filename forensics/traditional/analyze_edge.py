"""边缘异常分析 — 传统线索 4（骨架，TODO #4）。

思路（自行实现）：
1. 提取图像边缘（Canny/Sobel）；
2. 篡改边界（抠图拼贴边缘）通常伴随异常的边缘强度/方向突变或模糊痕迹；
3. 对边缘图做局部统计，异常区域抬升，归一化 0-1 输出。

输出约定（与 analyze_ela 一致）：float32 数组，0-1，与输入图同高宽。
"""
from __future__ import annotations

import numpy as np


def analyze_edge(image_path: str) -> np.ndarray:
    # TODO(#4)：实现边缘异常分析
    raise NotImplementedError("analyze_edge 待实现")
