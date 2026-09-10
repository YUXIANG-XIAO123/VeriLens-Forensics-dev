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

import argparse
import os
import sys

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

    # 4) 段 1 · 归一化（契约 §12.2）：保强度，直接 ÷255 clip 到 [0, 1]
    #    不做 99 分位自适应归一化——clean 全图响应天然低，tampered 局部异常天然高，
    #    绝对值差异正是段 2 score_from_map 的 tail_mean 区分信号。
    return np.clip(diff / 255.0, 0.0, 1.0).astype(np.float32)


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
    """测试入口：对指定图片跑 ELA，保存热力图并打印统计信息。"""
    # 默认测试图：优先篡改样本，其次干净样本
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    default_img = os.path.join(project_root, "examples", "testdata", "tampered_sample.png")
    if not os.path.isfile(default_img):
        default_img = os.path.join(project_root, "examples", "testdata", "clean_sample.png")

    parser = argparse.ArgumentParser(description="ELA（误差级别分析）线索测试")
    parser.add_argument("image", nargs="?", default=default_img, help="待检测图片路径")
    parser.add_argument("-q", "--quality", type=int, default=90, help="重存 JPEG 质量 (默认 90)")
    parser.add_argument("-o", "--output", default=None, help="热力图输出路径 (默认输出到 out/) ")
    args = parser.parse_args()

    if not os.path.isfile(args.image):
        print(f"[错误] 图片不存在: {args.image}", file=sys.stderr)
        sys.exit(1)

    print(f"[输入] {args.image}")
    print(f"[参数] JPEG 重存质量 = {args.quality}")

    ela_map = analyze_ela(args.image, quality=args.quality)

    # 统计信息
    hi_val = float(np.percentile(ela_map, 99))
    suspicious_ratio = float((ela_map > 0.5).mean())
    print(f"[统计] shape={ela_map.shape}, max={ela_map.max():.4f}, mean={ela_map.mean():.4f}")
    print(f"[统计] 99 分位={hi_val:.4f}, 可疑像素占比(>0.5)={suspicious_ratio:.4%}")

    # 保存热力图（伪彩色，便于目视）
    heat_u8 = (ela_map * 255).clip(0, 255).astype(np.uint8)
    heat_color = cv2.applyColorMap(heat_u8, cv2.COLORMAP_JET)

    if args.output is None:
        out_dir = os.path.join(project_root, "examples", "out")
        os.makedirs(out_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(args.image))[0]
        out_path = os.path.join(out_dir, f"{base}_ela_heatmap.png")
    else:
        os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
        out_path = args.output

    _imwrite(out_path, heat_color)
    print(f"[输出] 热力图已保存 -> {out_path}")
    print("[提示] 越亮（偏红/黄）的区域 JPEG 压缩历史越异常，可能为篡改区域。")


if __name__ == "__main__":
    main()
