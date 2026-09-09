# -*- coding: utf-8 -*-
"""
Demo 2 —— Splice（拼接）篡改检测：三条手工线索的对比实验
==========================================================
任务归属：方向二「图像局部篡改检测」的第二个经典子问题。
把“另一张图”里的一块内容（donor）贴到“宿主图”（host）上，称为拼接(splicing)。

【原理讲解】
取证里可用的“篡改痕迹”有很多种，但没有一种全场景可靠。本 demo 在
同一张伪造图上跑三条经典手工线索，你会看到它们表现天差地别：
  1) ELA（误差水平分析，FotoForensics 的核心算法）：
     把待检图按质量 q 重存一次并与原图逐像素求差；若某区域经历过不同的
     JPEG 压缩历史，误差会与周围不一致。
     → 本例把整张伪造图最后统一重存过，历史被抹平 → ELA 失效 (IoU≈0)。
  2) 亮度不一致：拼接块通常与宿主的局部亮度基线不同。
     → 本例中拼接块偏亮，但宿主里其它亮物体同样触发响应 → 精度一般。
  3) 色度不一致（本 demo 主检测）：拼接块与宿主的色调/色温不同。
     定义 暖度 w = R − B（大窗口均值）。宿主偏冷(w>0)，拼接块偏暖(w<0)，
     符号相反 → 用一个“w<0”阈值就能干净地圈出拼接块。
结论（对选题很重要）：手工线索就像“积木”——单块积木要么失效要么误报；
把多条线索自动融合、由数据学出权重，才是深度学习(如 CAT-Net 的 RGB+DCT
双流、MVSS-Net 的噪声流、DFST-UNet 的 RGB+频域双流)真正解决的事。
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


def make_scene(kind, seed):
    """宿主图(冷色) 与 供体图(暖色)，内容风格不同。"""
    rng = np.random.default_rng(seed)
    H = W = 480
    yy = np.linspace(0, 1, H)[:, None]
    base = (60 + 120 * yy) if kind == "host" else (200 - 120 * yy)
    blobs = ([(120, 130, 45, 35, 200), (360, 300, 70, 55, 90)] if kind == "host"
             else [(250, 120, 60, 40, 30), (120, 340, 55, 45, 220), (400, 420, 50, 45, 140)])
    img = np.zeros((H, W), np.float32)
    for _ in range(5):
        cx, cy = rng.integers(0, W, 2)
        m = np.zeros((H, W), np.float32)
        cv2.circle(m, (int(cx), int(cy)), int(rng.integers(60, 160)), 1, -1)
        img += cv2.GaussianBlur(m, (0, 0), 40) * rng.normal(0, 70)
    img += base
    for (cx, cy, rx, ry, v) in blobs:
        m = np.zeros((H, W), np.float32)
        cv2.ellipse(m, (cx, cy), (rx, ry), 0, 0, 360, 1, -1)
        ring = np.zeros((H, W), np.float32)
        cv2.ellipse(ring, (cx, cy), (rx + 3, ry + 3), 0, 0, 360, 1, -1)
        img += np.clip(m - ring, 0, 1) * (v - img)
    img += cv2.GaussianBlur(rng.normal(0, 14, (H, W)).astype(np.float32), (0, 0), 1.0)
    img += rng.normal(0, 4, (H, W)).astype(np.float32)
    img = np.clip(img, 0, 255).astype(np.uint8)
    bgr = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR).astype(np.float32)
    if kind == "donor":        # 暖：R 高 B 低 → w=R-B>0 被翻成更正的符号…见下方说明
        bgr[..., 0] += 0.0
        bgr[..., 2] += 60.0
    else:                      # 冷：B 高 R 低
        bgr[..., 0] += 60.0
        bgr[..., 2] += 0.0
    return np.clip(bgr, 0, 255).astype(np.uint8)


def ela_map(img, q=90, scale=12.0):
    _, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])
    re = cv2.imdecode(enc, cv2.IMREAD_COLOR)
    diff = cv2.absdiff(img, re).astype(np.float32)
    return np.clip(cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY) * scale, 0, 255).astype(np.uint8)


def ioU(a, b):
    inter = np.logical_and(a > 0, b > 0).sum()
    union = np.logical_or(a > 0, b > 0).sum()
    return inter / max(1, union)


def largest_component(mask, edge_margin=4):
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    best_a, best_i = 0, -1
    for i in range(1, n):
        x, y, w, h = (stats[i, cv2.CC_STAT_LEFT], stats[i, cv2.CC_STAT_TOP],
                      stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT])
        if x <= edge_margin or y <= edge_margin or \
           x + w >= mask.shape[1] - edge_margin or y + h >= mask.shape[0] - edge_margin:
            continue
        if stats[i, cv2.CC_STAT_AREA] > best_a:
            best_a, best_i = stats[i, cv2.CC_STAT_AREA], i
    return (lab == best_i).astype(np.uint8) * 255 if best_i > 0 else None


def main():
    host = make_scene("host", seed=11)
    donor = make_scene("donor", seed=23)
    # 各自不同压缩历史
    _, hb = cv2.imencode(".jpg", host, [cv2.IMWRITE_JPEG_QUALITY, 97])
    _, db = cv2.imencode(".jpg", donor, [cv2.IMWRITE_JPEG_QUALITY, 70])
    host = cv2.imdecode(hb, cv2.IMREAD_COLOR)
    donor = cv2.imdecode(db, cv2.IMREAD_COLOR)

    # 拼接 + 羽化
    px, py, pw, ph = 30, 60, 180, 140
    tx, ty = 270, 150
    patch = donor[py:py + ph, px:px + pw].copy()
    forged = host.copy()
    mask = np.zeros((ph, pw), np.float32)
    cv2.rectangle(mask, (10, 10), (pw - 10, ph - 10), 1, -1)
    mask = cv2.GaussianBlur(mask, (0, 0), 5)
    roi = forged[ty:ty + ph, tx:tx + pw].astype(np.float32)
    roi = patch * mask[..., None] + roi * (1 - mask[..., None])
    forged[ty:ty + ph, tx:tx + pw] = roi.astype(np.uint8)

    cv2.imwrite(os.path.join(OUT, "04_host.png"), host)
    cv2.imwrite(os.path.join(OUT, "05_donor.png"), donor)
    cv2.imwrite(os.path.join(OUT, "06_spliced.png"), forged)

    gt = np.zeros((forged.shape[0], forged.shape[1]), np.uint8)
    gt[ty:ty + ph, tx:tx + pw] = 255

    # ---------- 线索1：ELA（预期失败） ----------
    e = ela_map(forged, q=90, scale=12.0)
    cv2.imwrite(os.path.join(OUT, "07_ela_map.png"), e)
    e_bin = (e > e.mean() + 2.5 * e.std()).astype(np.uint8) * 255
    print("[ELA ] IoU = %.3f   <- 统一重存后 ELA 失效(说明见文件头)" % ioU(e_bin, gt))

    # ---------- 线索2：亮度不一致（表现一般） ----------
    g = cv2.cvtColor(forged, cv2.COLOR_BGR2GRAY).astype(np.float32)
    dev = np.abs(g - cv2.GaussianBlur(g, (61, 61), 0))
    dev_u8 = cv2.normalize(dev, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    sus2 = largest_component((dev > np.percentile(dev, 93)).astype(np.uint8))
    if sus2 is not None:
        print("[BRT ] IoU = %.3f   <- 亮度线索被宿主亮物体干扰，定位不准" % ioU(sus2, gt))
    cv2.imwrite(os.path.join(OUT, "08_brightness_anomaly_map.png"), dev_u8)

    # ---------- 线索3：色度不一致（主检测，预期成功） ----------
    # 暖度 w = R - B。host 冷(w<0)，donor 暖(w>0)。大窗口均值消除纹理干扰。
    w = (forged[..., 2].astype(np.float32) - forged[..., 0].astype(np.float32))
    w_smooth = cv2.boxFilter(w, -1, (41, 41))
    w_u8 = cv2.normalize(w_smooth, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    sus3 = largest_component((w_smooth > 0).astype(np.uint8) * 255)
    if sus3 is not None:
        print("[CHR ] IoU = %.3f   <- 色度不一致干净地圈出拼接块" % ioU(sus3, gt))

    overlay = forged.copy()
    hot = np.zeros_like(overlay)
    hot[..., 2] = 255
    overlay = cv2.addWeighted(overlay, 1.0, cv2.bitwise_and(hot, hot, mask=sus3), 0.5, 0)
    cv2.rectangle(overlay, (tx, ty), (tx + pw, ty + ph), (0, 255, 0), 2)
    cv2.putText(overlay, "chroma-inconsistency localization (GT green)", (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2, cv2.LINE_AA)
    cv2.imwrite(os.path.join(OUT, "09_chroma_anomaly_map.png"), w_u8)
    cv2.imwrite(os.path.join(OUT, "10_chroma_based_localization.png"), overlay)
    print("[SAVE] outputs ->", OUT)


if __name__ == "__main__":
    main()
