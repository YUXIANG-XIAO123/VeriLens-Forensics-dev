"""中文（非 ASCII）路径读图测试（2026-09-19 Owner）。

背景：`cv2.imread()` 在 Windows 上无法可靠处理含中文的路径 ——
它会静默失败并打印 `cv::findDecoder imread_(...): can't open/read file`。
四个传统线索各自写了「imread 失败 → PIL 兜底」的重复逻辑，带来日志噪音、
「漏写兜底即真失败」以及现场难以判断是否已降级等问题。

现在统一走 `forensics/traditional/io_utils.read_image_bgr()`：
Python 用 np.fromfile 读字节（Unicode 安全），OpenCV 只从内存解码。
"""
import numpy as np
import pytest
from PIL import Image

from forensics.traditional.io_utils import read_image_bgr, imwrite_safe


def _make(path, size=(120, 80), color=(123, 45, 67)):
    Image.new("RGB", size, color).save(path)
    return str(path)


def test_read_chinese_dir_and_name(tmp_path):
    d = tmp_path / "中文目录"
    d.mkdir()
    p = _make(d / "中文名字的截图.jpg")
    img = read_image_bgr(p)
    assert img is not None and img.shape[0] > 0


def test_read_chinese_dir_ascii_name(tmp_path):
    d = tmp_path / "中文目录"
    d.mkdir()
    p = _make(d / "ascii_name.png")
    img = read_image_bgr(p)
    assert img is not None and img.shape[0] > 0


def test_read_ascii_dir_chinese_name(tmp_path):
    p = _make(tmp_path / "中文名字.png")
    img = read_image_bgr(p)
    assert img is not None


def test_read_png_and_jpg(tmp_path):
    for ext in (".jpg", ".png"):
        p = _make(tmp_path / ("中文" + ext))
        assert read_image_bgr(p) is not None


def test_read_missing_file_raises(tmp_path):
    with pytest.raises(ValueError):
        read_image_bgr(str(tmp_path / "不存在.jpg"))


def test_imwrite_safe_chinese_path(tmp_path):
    d = tmp_path / "中文输出"
    d.mkdir()
    out = str(d / "结果图.png")
    img = np.zeros((40, 60, 3), np.uint8)
    assert imwrite_safe(out, img) is True
    assert read_image_bgr(out) is not None
