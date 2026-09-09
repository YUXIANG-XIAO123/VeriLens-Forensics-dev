# -*- coding: utf-8 -*-
"""
Demo 3 —— 噪声残差不一致定位（Noise Residual / PRNU-lite）
============================================================
任务归属：方向二「图像局部篡改检测」，像素级定位的核心思想之一。
与你们实验室 DFST-UNet 论文里的 HFEM（高频特征提取模块）思想同源：
“取证线索往往藏在高频分量里，而不是 RGB 外观里”。

【原理讲解】
1) 真实照片必然带有传感器噪声（散粒噪声/读出噪声），其统计特性由拍摄设备
   决定，且在全图基本均匀。不同相机/不同处理链(比如 AI 超分、重采样)的
   噪声“底噪水平”不同。
2) 篡改（拼接/移除/补绘）会破坏这种一致性：贴进来的区域要么来自另一台设备
   （噪声水平不同），要么经过重采样/生成（高频被抹平、噪声被破坏）。
3) 提取方法：噪声残差 = 原图 - 去噪图。用 8x8/16x16 局部窗口统计残差的
   标准差，得到“噪声强度图”。真实区域噪声均匀；被篡改区域会出现一个
   “噪声统计异常”的斑块 → 阈值分割即可定位。
4) 深度化：手工去噪器换成可学习的 SRM 滤波器 / 噪声流网络（MVSS-Net、
   NoisePrint、以及 DFST-UNet 的 RGB+频域双流），把“噪声不一致”学成
   端到端可训练的特征，定位更准、对内容不敏感。

局限：整图被统一重压缩/重保存后，残差差异会被抹掉一部分（所以深度方法
还要引入 RGB/DCT 等其他线索做互补）。
"""

import os
import numpy as np
import cv2

# Windows 下 cv2.imwrite 无法写入含中文的路径（静默返回 False）。
# 统一改成 imencode + Python open 写盘，保证任意路径可用。
_orig_imwrite = cv2.imwrite
def _imwrite(path, img):
    ext = os.path.splitext(path)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise IOError("imencode failed: " + path)
    with open(path, "wb") as f:
        f.write(buf.tobytes())
    return True
cv2.imwrite = _imwrite

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
os.makedirs(OUT, exist_ok=True)


def make_content(seed=5):
    """共同的内容底图：保证 host 与 donor 的内容完全一致，
    唯一区别是‘设备噪声底噪’——这是最纯净的噪声不一致实验。"""
    rng = np.random.default_rng(seed)
    H = W = 512
    base = rng.normal(128.0, 60.0, (H, W)).astype(np.float32)
    base = cv2.GaussianBlur(base, (0, 0), 9)
    tex = rng.normal(0.0, 18.0, (H, W)).astype(np.float32)
    base += cv2.GaussianBlur(tex, (0, 0), 1.0)
    for (cx, cy, rx, ry) in [(150, 150, 55, 40), (400, 120, 48, 60),
                             (330, 400, 70, 42), (90, 420, 45, 35)]:
        m = np.zeros((H, W), np.float32)
        cv2.ellipse(m, (cx, cy), (rx, ry), 0, 0, 360, 1, -1)
        base = np.where(m > 0, 70.0, base)
    return np.clip(base, 0, 255).astype(np.uint8)


def add_device_noise(img, sigma, seed):
    """叠加‘设备噪声’：sigma 大 = 高噪声设备；sigma 小 = 低噪/重采样源。"""
    rng = np.random.default_rng(seed)
    return np.clip(img.astype(np.float32) +
                   rng.normal(0.0, sigma, img.shape), 0, 255).astype(np.uint8)


def noise_residual(img):
    """残差 = 原图 - NLMeans 去噪图（近似 PRNU/sensor 噪声）。"""
    den = cv2.fastNlMeansDenoising(img, None, h=12, templateWindowSize=7,
                                   searchWindowSize=21)
    return cv2.absdiff(img, den)


def local_std_map(residual, win=16):
    """用 box 滤波快速算局部窗口标准差。"""
    f = residual.astype(np.float32)
    mean = cv2.boxFilter(f, -1, (win, win))
    sq = cv2.boxFilter(f * f, -1, (win, win))
    return np.sqrt(np.clip(sq - mean * mean, 0, None))


def main():
    # host：设备 A，噪声 sigma=8；篡改用素材来自“低噪/重采样来源” sigma=1.0
    content = make_content(seed=5)
    host = add_device_noise(content, sigma=8.0, seed=11)
    donor = add_device_noise(content, sigma=1.0, seed=22)

    # 把一块“低噪内容”贴进 host（内容完全一致 → RGB 上几乎看不出任何痕迹）
    px, py, pw, ph = 60, 60, 170, 150
    tx, ty = 300, 240
    forged = host.copy()
    mask = np.zeros((ph, pw), np.float32)
    cv2.rectangle(mask, (10, 10), (pw - 10, ph - 10), 1, -1)
    mask = cv2.GaussianBlur(mask, (0, 0), 4)
    roi = forged[ty:ty + ph, tx:tx + pw].astype(np.float32)
    roi = donor[py:py + ph, px:px + pw].astype(np.float32) * mask + roi * (1 - mask)
    forged[ty:ty + ph, tx:tx + pw] = roi.astype(np.uint8)

    cv2.imwrite(os.path.join(OUT, "09_host_noisy.png"), host)
    cv2.imwrite(os.path.join(OUT, "10_forged_noise_imbalance.png"), forged)
    forged_color = cv2.cvtColor(forged, cv2.COLOR_GRAY2BGR)   # 用于彩色标注输出

    # 噪声残差定位
    res = noise_residual(forged)
    stdmap = local_std_map(res, win=16)
    stdmap_u8 = cv2.normalize(stdmap, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    thr = np.percentile(stdmap, 25)          # 篡改区更平滑 → 噪声 std 更低
    suspect = (stdmap < thr).astype(np.uint8) * 255
    # 取最大连通域，去掉零碎噪声
    n, lab, stats, _ = cv2.connectedComponentsWithStats(suspect, 8)
    if n > 1:
        big = 1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])
        suspect = (lab == big).astype(np.uint8) * 255

    overlay = forged_color.copy()
    hot = np.zeros_like(overlay)
    hot[..., 2] = 255
    overlay = cv2.addWeighted(overlay, 1.0, cv2.bitwise_and(hot, hot, mask=suspect), 0.55, 0)
    cv2.rectangle(overlay, (tx, ty), (tx + pw, ty + ph), (0, 255, 0), 2)

    cv2.imwrite(os.path.join(OUT, "11_noise_residual.png"), cv2.normalize(res, None, 0, 255, cv2.NORM_MINMAX))
    cv2.imwrite(os.path.join(OUT, "12_noise_std_map.png"), stdmap_u8)
    cv2.imwrite(os.path.join(OUT, "13_noise_based_localization.png"), overlay)

    gt = np.zeros_like(suspect)
    gt[ty:ty + ph, tx:tx + pw] = 255
    inter = np.logical_and(suspect > 0, gt > 0).sum()
    union = np.logical_or(suspect > 0, gt > 0).sum()
    print("[EVAL] noise-residual localization IoU = %.3f (threshold=%.1f)"
          % (inter / max(1, union), thr))
    print("[INFO] region noise std: host=%.2f  spliced=%.2f  (期望：拼接区明显更低)"
          % (stdmap[ty - 40:ty, tx:tx + pw].mean(), stdmap[ty:ty + ph, tx:tx + pw].mean()))
    print("[SAVE] outputs ->", OUT)


if __name__ == "__main__":
    main()
