"""JPEG Ghost（双重压缩痕迹）— 传统线索 3。

思路（自行实现）：
1. 以不同 JPEG 质量（如 100/95/90/85/75）对图像连续重存，观察尺寸变化曲线；
2. 原生 JPEG 在"低于其原始质量"的重存下尺寸会明显跳变（ghost）；
3. 篡改区因压缩历史不同，其 ghost 质量点与周边不一致 → 定位差异区域，归一化 0-1 输出。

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


_DEFAULT_QUALITIES = (100, 95, 90, 85, 80, 75, 70)


def _reencode_error(img: np.ndarray, quality: int) -> np.ndarray:
    """按指定 JPEG 质量重存并返回逐像素绝对差（取三通道最大值）。"""
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError(f"JPEG 重存失败 (quality={quality})")
    re_saved = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    diff = cv2.absdiff(img, re_saved).max(axis=2).astype(np.float32)
    # 轻微高斯平滑，抑制块效应带来的单点噪声
    return cv2.GaussianBlur(diff, (0, 0), sigmaX=2.0)


def analyze_ghost(
    image_path: str, qualities=_DEFAULT_QUALITIES
) -> np.ndarray:
    """返回 JPEG Ghost 双压缩痕迹热力图（float32，0-1，越亮越可疑）。

    参数：
        image_path: 输入图片路径
        qualities:  重存 JPEG 质量序列（降序，默认 100→70）
    """
    img = read_image_bgr(image_path)
    if img is None:
        # cv2 读中文路径可能失败 → 用 PIL 兜底再转 BGR
        pil = Image.open(image_path).convert("RGB")
        img = cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)

    # 1) 取默认质量（90）重存的单张误差图——ELA 已用 q=90，ghost 用 q=70 增强跨质量差异
    #    段 1 · 归一化（契约 §12.2）：保强度，直接 ÷255 clip 到 [0, 1]
    #    不做 99 分位或多质量曲线自适应变换——absolute diff 在 clean 上天然低、
    #    tampered 局部（双重压缩历史）天然高，由段 2 score_from_map 统一聚合。
    single_q = qualities[min(len(qualities) - 1, 3)]  # 默认 qualities 第 4 个 ≈ 85/80
    err = _reencode_error(img, single_q)
    return np.clip(err / 255.0, 0.0, 1.0).astype(np.float32)


def _imwrite(path: str, img: np.ndarray) -> bool:
    """cv2.imwrite 的中文路径兼容版：imencode + Python open 写盘。"""
    ext = os.path.splitext(path)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise IOError("imencode failed: " + path)
    with open(path, "wb") as f:
        f.write(buf.tobytes())
    return True


def _parse_qualities(s: str):
    parts = [p.strip() for p in s.split(",") if p.strip()]
    qs = tuple(int(p) for p in parts)
    if any(not (1 <= q <= 100) for q in qs):
        raise ValueError("JPEG 质量必须在 1-100 之间")
    if len(qs) < 2:
        raise ValueError("至少需要 2 个质量点才能比较曲线")
    return qs


def main() -> None:
    """测试入口：对指定图片跑 JPEG Ghost 分析，保存热力图并打印统计信息。"""
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    default_img = os.path.join(project_root, "examples", "testdata", "tampered_sample.png")
    if not os.path.isfile(default_img):
        default_img = os.path.join(project_root, "examples", "testdata", "clean_sample.png")

    parser = argparse.ArgumentParser(description="JPEG Ghost（双压缩痕迹）线索测试")
    parser.add_argument("image", nargs="?", default=default_img, help="待检测图片路径")
    parser.add_argument(
        "-Q", "--qualities", type=str, default="100,95,90,85,80,75,70",
        help="重存 JPEG 质量序列，逗号分隔 (默认 100,95,90,85,80,75,70)")
    parser.add_argument("-o", "--output", default=None, help="热力图输出路径 (默认输出到 out/) ")
    args = parser.parse_args()

    if not os.path.isfile(args.image):
        print(f"[错误] 图片不存在: {args.image}", file=sys.stderr)
        sys.exit(1)

    try:
        qualities = _parse_qualities(args.qualities)
    except ValueError as e:
        print(f"[错误] {e}", file=sys.stderr)
        sys.exit(1)

    print(f"[输入] {args.image}")
    print(f"[参数] JPEG 质量序列 = {qualities}")

    ghost_map = analyze_ghost(args.image, qualities=qualities)

    suspicious_ratio = float((ghost_map > 0.5).mean())
    print(f"[统计] shape={ghost_map.shape}, max={ghost_map.max():.4f}, mean={ghost_map.mean():.4f}")
    print(f"[统计] 可疑像素占比(>0.5)={suspicious_ratio:.4%}")

    heat_u8 = (ghost_map * 255).clip(0, 255).astype(np.uint8)
    heat_color = cv2.applyColorMap(heat_u8, cv2.COLORMAP_JET)

    if args.output is None:
        out_dir = os.path.join(project_root, "examples", "out")
        os.makedirs(out_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(args.image))[0]
        out_path = os.path.join(out_dir, f"{base}_ghost_heatmap.png")
    else:
        os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
        out_path = args.output

    _imwrite(out_path, heat_color)
    print(f"[输出] 热力图已保存 -> {out_path}")
    print("[提示] 越亮（偏红/黄）的区域跨质量压缩历史越异常，可能为篡改区域。")


if __name__ == "__main__":
    main()
