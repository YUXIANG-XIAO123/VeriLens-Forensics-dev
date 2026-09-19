"""局部噪声不一致分析 — 传统线索 2。

思路（自行实现，可参考本地 demo3_noise_residual_localize.py 的原理）：
1. 去噪：对图像做平滑/NLMeans，得到去噪图；
2. 残差 = 原图 - 去噪图（保留传感器/压缩噪声底）；
3. 篡改区域的噪声底与宿主不一致 → 分块统计残差局部 std，归一化到 0-1 输出。

输出约定（与 analyze_ela 一致）：float32 数组，0-1，与输入图同高宽。
"""
from __future__ import annotations

import argparse
import os
import sys

import cv2
import numpy as np
from PIL import Image
from .io_utils import read_image_bgr


def _noise_residual(img_gray: np.ndarray) -> np.ndarray:
    """噪声残差 = 原图 − NLMeans 去噪图（近似 PRNU/传感器噪声）。"""
    denoised = cv2.fastNlMeansDenoising(
        img_gray, None, h=12, templateWindowSize=7, searchWindowSize=21
    )
    return cv2.absdiff(img_gray, denoised)


def _local_std_map(residual: np.ndarray, win: int = 16) -> np.ndarray:
    """用 box 滤波快速计算局部窗口标准差。"""
    f = residual.astype(np.float32)
    mean = cv2.boxFilter(f, -1, (win, win))
    sq = cv2.boxFilter(f * f, -1, (win, win))
    return np.sqrt(np.clip(sq - mean * mean, 0, None))


def analyze_noise(image_path: str, win: int = 16) -> np.ndarray:
    """返回局部噪声不一致热力图（float32，0-1，越亮越可疑）。

    参数：
        image_path: 输入图片路径
        win:        局部统计窗口大小（默认 16）
    """
    img = read_image_bgr(image_path)
    if img is None:
        # cv2 读中文路径可能失败 → 用 PIL 兜底再转 BGR
        pil = Image.open(image_path).convert("RGB")
        img = cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)

    # 1) 转灰度：噪声分析在单通道上进行
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    # 2) 噪声残差 = 原图 − 去噪图
    residual = _noise_residual(gray)

    # 3) 局部噪声 std 图
    stdmap = _local_std_map(residual, win=win)

    # 4) 段 1 · 归一化（契约 §12.2）：保强度，直接 ÷255 clip 到 [0, 1]
    #    不做"偏离中位"自适应变换——clean 噪声底天然低，tampered 局部（噪声偏高或
    #    偏低）的区域会在 stdmap 上表现为绝对值异常，由段 2 score_from_map 的
    #    tail_mean 统一捕捉。
    return np.clip(stdmap / 255.0, 0.0, 1.0).astype(np.float32)


def _imwrite(path: str, img: np.ndarray) -> bool:
    """cv2.imwrite 的中文路径兼容版：imencode + Python open 写盘。"""
    ext = os.path.splitext(path)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise IOError("imencode failed: " + path)
    with open(path, "wb") as f:
        f.write(buf.tobytes())
    return True


def main() -> None:
    """测试入口：对指定图片跑噪声不一致分析，保存热力图并打印统计信息。"""
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    default_img = os.path.join(project_root, "examples", "testdata", "tampered_sample.png")
    if not os.path.isfile(default_img):
        default_img = os.path.join(project_root, "examples", "testdata", "clean_sample.png")

    parser = argparse.ArgumentParser(description="局部噪声不一致线索测试")
    parser.add_argument("image", nargs="?", default=default_img, help="待检测图片路径")
    parser.add_argument("-w", "--win", type=int, default=16, help="局部统计窗口大小 (默认 16)")
    parser.add_argument("-o", "--output", default=None, help="热力图输出路径 (默认输出到 out/) ")
    args = parser.parse_args()

    if not os.path.isfile(args.image):
        print(f"[错误] 图片不存在: {args.image}", file=sys.stderr)
        sys.exit(1)

    print(f"[输入] {args.image}")
    print(f"[参数] 局部窗口 = {args.win}")

    noise_map = analyze_noise(args.image, win=args.win)

    suspicious_ratio = float((noise_map > 0.5).mean())
    print(f"[统计] shape={noise_map.shape}, max={noise_map.max():.4f}, mean={noise_map.mean():.4f}")
    print(f"[统计] 可疑像素占比(>0.5)={suspicious_ratio:.4%}")

    heat_u8 = (noise_map * 255).clip(0, 255).astype(np.uint8)
    heat_color = cv2.applyColorMap(heat_u8, cv2.COLORMAP_JET)

    if args.output is None:
        out_dir = os.path.join(project_root, "examples", "out")
        os.makedirs(out_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(args.image))[0]
        out_path = os.path.join(out_dir, f"{base}_noise_heatmap.png")
    else:
        os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
        out_path = args.output

    _imwrite(out_path, heat_color)
    print(f"[输出] 热力图已保存 -> {out_path}")
    print("[提示] 越亮（偏红/黄）的区域噪声统计越偏离正常水平，可能为篡改区域。")


if __name__ == "__main__":
    main()
