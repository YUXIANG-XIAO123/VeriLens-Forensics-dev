"""局部噪声不一致分析 — 传统线索 2（骨架，TODO #4）。

思路（自行实现，可参考本地 demo3_noise_residual_localize.py 的原理）：
1. 去噪：对图像做平滑/NLMeans，得到去噪图；
2. 残差 = 原图 - 去噪图（保留传感器/压缩噪声底）；
3. 篡改区域的噪声底与宿主不一致 → 分块统计残差局部 std，归一化到 0-1 输出。

输出约定（与 analyze_ela 一致）：float32 数组，0-1，与输入图同高宽。
"""
from __future__ import annotations

import numpy as np


def analyze_noise(image_path: str) -> np.ndarray:
    # TODO(#4)：实现局部噪声不一致分析
    raise NotImplementedError("analyze_noise 待实现")
