"""ELA（Error Level Analysis，误差级别分析）——传统线索 1（示范模板，#4）。

原理：
1. 把图片按 JPEG quality 重存一次；
2. 对比重存前后的差异：
   - 原生 JPEG 图 → 全图"重存误差"均匀，差图整体很暗；
   - 被篡改区域经历过不同压缩历史 → 重存误差与周边不一致，差图局部发亮。

⚠️ 已知局限：若整张图被统一重存过（例如微信/QQ 传输），ELA 差异会被抹平。
本文件是线索模板：其余三线索（noise/ghost/edge）照此结构补齐实现（TODO #4）。
"""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image


def analyze_ela(image_path: str, quality: int = 90) -> np.ndarray:
    """返回 ELA 差异热力图（float32，0-1，越亮越可疑）。

    参数：
        image_path: 输入图片路径
        quality:    重存 JPEG 质量（85-95 常用）
    """
    img = cv2.imread(image_path, cv2.IMREAD_COLOR)
    if img is None:
        # cv2 读中文路径可能失败 → 用 PIL 兜底再转 BGR
        pil = Image.open(image_path).convert("RGB")
        img = cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)

    # 1) 按 JPEG quality 重存（内存编解码，不落盘）
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("ELA 重存失败")
    re_saved = cv2.imdecode(buf, cv2.IMREAD_COLOR)

    # 2) 差分：取三通道绝对差的最大值作为"误差强度"
    diff = cv2.absdiff(img, re_saved).max(axis=2).astype(np.float32)

    # 3) 轻微高斯平滑，抑制单点噪声
    diff = cv2.GaussianBlur(diff, (0, 0), sigmaX=1.0)

    # 4) 归一化到 0-1（按 99 分位截断，防止少数亮点把整体拉爆）
    hi = float(np.percentile(diff, 99))
    if hi <= 0:
        hi = 1.0
    return np.clip(diff / hi, 0.0, 1.0)
