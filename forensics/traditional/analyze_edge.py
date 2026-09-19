"""边缘异常分析 — 传统线索 4。

思路（自行实现）：
1. 提取图像边缘（Canny/Sobel）；
2. 篡改边界（抠图拼贴边缘）通常伴随异常的边缘强度/方向突变或模糊痕迹；
3. 对边缘图做局部统计，异常区域抬升，归一化 0-1 输出。

⚠️ D12 处置（2026-09-16）：本线索已退出打分（_W_BASE 中权重 0）。
实测自然图像（照片/聊天截图）的 edge 响应（0.026–0.271）反映的是纹理复杂度，
是合成篡改样本（0.0055）的 10–108 倍，曾造成系统性假阳性（72–88 分「严重」档）。
本函数仍正常输出线索图（maps['edge']），供人工复核与阶段 B 重标定；
自适应归一（相对基线）若要引入需 Owner 裁定（碰契约 §5）。
数据：docs/传统引擎假阳性实测记录_20260916.md。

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


def analyze_edge(image_path: str, win: int = 16) -> np.ndarray:
    """返回边缘异常热力图（float32，0-1，越亮越可疑）。

    参数：
        image_path: 输入图片路径
        win:        局部统计窗口大小（默认 16）
    """
    img = read_image_bgr(image_path)
    if img is None:
        # cv2 读中文路径可能失败 → 用 PIL 兜底再转 BGR
        pil = Image.open(image_path).convert("RGB")
        img = cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)

    # 1) 转灰度
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    # 2) Sobel 梯度幅值（反映边缘强度）
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)

    # 3) 段 1 · 归一化（契约 §12.2）：保强度，直接 ÷255 clip 到 [0, 1]
    #    不做"偏离中位密度"自适应变换——自适应属契约 §5 归一口径变更，需 Owner 裁定。
    #    注意：本线索已退出打分（D12，见模块 docstring）——"clean 全图边缘梯度天然低"
    #    的前提只对合成样本成立，自然照片/截图上 edge 均值可达 0.03–0.27（纹理复杂度）。
    return np.clip(mag / 255.0, 0.0, 1.0).astype(np.float32)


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
    """测试入口：对指定图片跑边缘异常分析，保存热力图并打印统计信息。"""
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    default_img = os.path.join(project_root, "examples", "testdata", "tampered_sample.png")
    if not os.path.isfile(default_img):
        default_img = os.path.join(project_root, "examples", "testdata", "clean_sample.png")

    parser = argparse.ArgumentParser(description="边缘异常线索测试")
    parser.add_argument("image", nargs="?", default=default_img, help="待检测图片路径")
    parser.add_argument("-w", "--win", type=int, default=16, help="局部统计窗口大小 (默认 16)")
    parser.add_argument("-o", "--output", default=None, help="热力图输出路径 (默认输出到 out/) ")
    args = parser.parse_args()

    if not os.path.isfile(args.image):
        print(f"[错误] 图片不存在: {args.image}", file=sys.stderr)
        sys.exit(1)

    print(f"[输入] {args.image}")
    print(f"[参数] 局部窗口 = {args.win}")

    edge_map = analyze_edge(args.image, win=args.win)

    suspicious_ratio = float((edge_map > 0.5).mean())
    print(f"[统计] shape={edge_map.shape}, max={edge_map.max():.4f}, mean={edge_map.mean():.4f}")
    print(f"[统计] 可疑像素占比(>0.5)={suspicious_ratio:.4%}")

    heat_u8 = (edge_map * 255).clip(0, 255).astype(np.uint8)
    heat_color = cv2.applyColorMap(heat_u8, cv2.COLORMAP_JET)

    if args.output is None:
        out_dir = os.path.join(project_root, "examples", "out")
        os.makedirs(out_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(args.image))[0]
        out_path = os.path.join(out_dir, f"{base}_edge_heatmap.png")
    else:
        os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
        out_path = args.output

    _imwrite(out_path, heat_color)
    print(f"[输出] 热力图已保存 -> {out_path}")
    print("[提示] 越亮（偏红/黄）的区域边缘密度越偏离正常水平，可能为篡改区域。")


if __name__ == "__main__":
    main()
