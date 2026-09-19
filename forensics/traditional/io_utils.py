"""统一读图工具（2026-09-19 Owner）。

## 为什么需要它

`cv2.imread()` 在 Windows 上**不能可靠处理含中文（非 ASCII）的路径** ——
它内部走的是 ANSI 代码页，遇到中文路径会静默失败并打印：

    cv::findDecoder imread_('F:\\项目测试\\...'): can't open/read file

此前四个传统分析器各自写了「cv2.imread 失败 → PIL 兜底」的重复逻辑，
带来四个问题：

1. 每条线索各刷一次 warning，一次分析产生 4+ 条噪音；
2. 依赖「每条线索都记得写兜底」—— 新增代码若漏写就是真失败；
3. 现场日志分不清「真失败」还是「已兜底成功」；
4. 兜底也失败时传统通道降级，结果不再是完整四线索。

## 做法

Python 自己用 `np.fromfile` 读字节（**Unicode 路径由 Python 处理，安全**），
OpenCV 只负责从内存解码 —— 不再有机会碰路径。

    data = np.fromfile(path, dtype=np.uint8)
    img  = cv2.imdecode(data, cv2.IMREAD_COLOR)

统一入口后，行为一致、可测、无 warning。
"""
from __future__ import annotations

import numpy as np
import cv2


def read_image_bgr(path: str, flags: int = cv2.IMREAD_COLOR):
    """Unicode 安全地读图，返回 BGR ndarray。

    失败抛 ValueError（中文消息），不返回 None、不打印 warning。
    """
    try:
        data = np.fromfile(path, dtype=np.uint8)
    except OSError as exc:
        raise ValueError(f"无法读取图片（文件为空或不存在）：{path}") from exc
    if data.size == 0:
        raise ValueError(f"无法读取图片（文件为空或不存在）：{path}")
    image = cv2.imdecode(data, flags)
    if image is None:
        raise ValueError(f"图片解码失败（格式不支持或文件损坏）：{path}")
    return image


def read_image_gray(path: str):
    """读为单通道（等价 IMREAD_GRAYSCALE）。"""
    return read_image_bgr(path, cv2.IMREAD_GRAYSCALE)


def imwrite_safe(path: str, image) -> bool:
    """Unicode 安全地写图（cv2.imwrite 有同样的问题）。"""
    ext = (path.rsplit(".", 1)[-1] or "png").lower()
    ok, buf = cv2.imencode("." + ext, image)
    if not ok:
        return False
    try:
        buf.tofile(path)
        return True
    except OSError:
        return False
