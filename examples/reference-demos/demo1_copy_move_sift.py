# -*- coding: utf-8 -*-
"""
Demo 1 —— Copy-Move（复制-移动）篡改检测：SIFT 特征匹配法
========================================================
任务归属：方向二「图像局部篡改检测」中最经典的一个子问题。

【原理讲解】
1) 篡改动作：攻击者在同一张图内，把 A 处的一块区域“复制”后“粘贴”到 B 处
   （例如用物体遮挡另一物体）。因为像素来自同一张图，颜色、噪声都很一致，
   人眼和简单的像素差都很难发现。
2) 取证思路：既然是“复制”，那么图里会同时出现两块几乎一样的纹理/内容。
   提取局部特征点（SIFT：尺度不变特征）后，对“图与图自身”做特征匹配，
   原块(A)的特征点会和自己(0偏移)匹配，也会和复制块(B)的特征点匹配。
   把匹配点对的“坐标差（位移向量）”做统计直方图，非零位移的峰值就是
   复制-粘贴使用的平移量 (dx, dy)。
3) 定位：峰值位移 + 那些“支持该位移”的匹配点对，自然就指出了源块和目标块。
4) 局限（为什么后来要上深度学习）：若篡改时做了缩放/旋转/JPEG重压缩/模糊
   等“反取证”后处理，SIFT 匹配会大量丢失；深度学习直接学习“局部统计异常”，
   能做到像素级定位且对多种篡改统一建模（这就是 DFST-UNet 那类工作的价值）。

参考经典工作：Amerini et al., "A SIFT-Based Forensic Method for Copy-Move
Attack Detection and Transformation Recovery", IEEE TIFS 2011。
"""

import os
import numpy as np
import cv2

# Windows 下 cv2.imwrite 无法写入含中文的路径（静默返回 False）。
# 这里统一改成 imencode + Python open 写盘，保证任意路径可用。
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


def make_scene(size=512, seed=7):
    """合成一张‘看起来像照片’的场景图：平滑地形 + 高频草纹 + 若干物体。
    只依赖 numpy/cv2，不联网下载任何数据，保证在任何机器上可复现。"""
    rng = np.random.default_rng(seed)
    H = W = size
    # 低频“地形”
    base = rng.normal(125.0, 45.0, (H, W)).astype(np.float32)
    base = cv2.GaussianBlur(base, (0, 0), 10)
    # 高频纹理（草/沙），保证 SIFT 有足够关键点
    tex = rng.normal(0.0, 22.0, (H, W)).astype(np.float32)
    base = base + cv2.GaussianBlur(tex, (0, 0), 1.2)
    # 放置几个有明显边缘的“物体”（椭圆 + 强对比环形边缘）
    for (cx, cy, rx, ry, val) in [(150, 150, 52, 38, 30),
                                  (400, 130, 46, 55, 210),
                                  (320, 385, 66, 42, 60),
                                  (95, 400, 40, 32, 225)]:
        m = np.zeros((H, W), np.float32)
        cv2.ellipse(m, (cx, cy), (rx, ry), 0, 0, 360, 1, -1)
        ring = np.zeros((H, W), np.float32)
        cv2.ellipse(ring, (cx, cy), (rx + 4, ry + 4), 0, 0, 360, 1, -1)
        m = np.clip(m - ring, 0, 1)
        obj = val + rng.normal(0.0, 28.0, (H, W)).astype(np.float32)
        base = base * (1 - m) + obj * m
    base = np.clip(base, 0, 255)
    img = base.astype(np.uint8)
    # 模拟传感器散粒噪声
    img = np.clip(img.astype(np.int16) +
                  rng.normal(0.0, 5.0, img.shape), 0, 255).astype(np.uint8)
    return img


def copy_move_forge(img, src=(105, 105, 120, 120), dx=225, dy=135):
    """篡改：把 src=(x,y,w,h) 区域复制到 (x+dx, y+dy)。"""
    forged = img.copy()
    x, y, w, h = src
    patch = forged[y:y + h, x:x + w].copy()
    forged[y + dy:y + dy + h, x + dx:x + dx + w] = patch
    return forged, (x + dx, y + dy, w, h)


def detect_cmfd(img, dist_thr=45.0, min_support=6):
    """SIFT 自匹配 + 位移直方图投票 的 copy-move 检测。
    注意：不能直接对“图匹配图”做 Lowe 比率测试——因为每个特征点的最近邻
    就是它自己(距离0)，孪生块的特征点也几乎为 0，比率测试会把它们全部滤掉。
    正确做法：取“非自身索引”的最近邻，用绝对距离阈值 + 位移投票。"""
    sift = cv2.SIFT_create(nfeatures=4000, contrastThreshold=0.025)
    kp, des = sift.detectAndCompute(img, None)
    if des is None:
        return None, None, []
    bf = cv2.BFMatcher(cv2.NORM_L2)
    knn = bf.knnMatch(des, des, k=2)
    pairs = []                      # (偏移向量, 关键点对下标)
    for mlist in knn:
        # 最近邻中排除“自己匹配自己”
        best = next((m for m in sorted(mlist, key=lambda m: m.distance)
                     if m.queryIdx != m.trainIdx), None)
        if best is None or best.distance > dist_thr:   # 距离过大=不是同一纹理
            continue
        p1 = np.array(kp[best.queryIdx].pt)
        p2 = np.array(kp[best.trainIdx].pt)
        d = p2 - p1
        if np.linalg.norm(d) > 20:          # 去掉过近的噪声匹配
            pairs.append((d, best.queryIdx, best.trainIdx))
    if len(pairs) < min_support:
        return kp, des, []
    # 位移量化投票（block 大小 6px）
    votes = {}
    for d, qi, ti in pairs:
        key = (int(round(d[0] / 6.0)) * 6, int(round(d[1] / 6.0)) * 6)
        votes.setdefault(key, []).append((qi, ti))
    best = max(votes.items(), key=lambda kv: len(kv[1]))
    (dxq, dyq), inliers = best
    if len(inliers) < min_support:
        return kp, des, []
    return kp, des, [(d, qi, ti) for d, qi, ti in pairs
                     if (int(round(d[0] / 6.0)) * 6, int(round(d[1] / 6.0)) * 6) == (dxq, dyq)]


def main():
    scene = make_scene()
    forged, gt_dst = copy_move_forge(scene)
    kp, des, inliers = detect_cmfd(forged)

    cv2.imwrite(os.path.join(OUT, "01_scene.png"), scene)
    cv2.imwrite(os.path.join(OUT, "02_forged.png"), forged)

    annot = forged.copy()
    sx, sy, sw, sh = (105, 105, 120, 120)
    # 绿色虚线框 = 已知真值源块(GT source)，仅用于展示真值
    cv2.rectangle(annot, (sx, sy), (sx + sw, sy + sh), (0, 255, 0), 2, cv2.LINE_AA)
    print("[GT ] src rect =", (sx, sy, sw, sh), " dst rect =", gt_dst)

    if inliers is None or len(inliers) == 0:
        print("[FAIL] no duplicated-region matches found (try increasing texture).")
        return

    # 估计位移 = 匹配对位移众数
    disp = np.mean([d for d, _, _ in inliers], axis=0)
    pred_dst = (sx + disp[0], sy + disp[1], sw, sh)
    print("[DET] duplicated matches = %d, estimated shift = (%.1f, %.1f)"
          % (len(inliers), disp[0], disp[1]))
    print("[DET] predicted dst rect =", tuple(round(v, 1) for v in pred_dst))

    # IoU（定位精度）
    gx, gy, gw, gh = gt_dst
    px, py, pw, ph = pred_dst
    ix0, iy0 = max(gx, px), max(gy, py)
    ix1, iy1 = min(gx + gw, px + pw), min(gy + gh, py + ph)
    inter = max(0, ix1 - ix0) * max(0, iy1 - iy0)
    union = gw * gh + pw * ph - inter
    print("[EVAL] predicted-vs-GT dst IoU = %.3f" % (inter / union))

    # 可视化：红色圆圈=目标块特征点，绿色圆圈=源块特征点，连线表示匹配
    for d, qi, ti in inliers:
        p1 = tuple(int(v) for v in kp[qi].pt)
        p2 = tuple(int(v) for v in kp[ti].pt)
        cv2.line(annot, p1, p2, (255, 255, 0), 1, cv2.LINE_AA)
        cv2.circle(annot, p1, 5, (0, 200, 255), -1, cv2.LINE_AA)
        cv2.circle(annot, p2, 5, (0, 0, 255), -1, cv2.LINE_AA)
    cv2.rectangle(annot, (int(pred_dst[0]), int(pred_dst[1])),
                  (int(pred_dst[0] + pw), int(pred_dst[1] + ph)),
                  (0, 0, 255), 2)
    cv2.putText(annot, "DETECTED shift=(%.0f,%.0f)" % (float(disp[0]), float(disp[1])),
                (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2, cv2.LINE_AA)
    cv2.imwrite(os.path.join(OUT, "03_cmfd_result.png"), annot)
    print("[SAVE] outputs ->", OUT)


if __name__ == "__main__":
    main()
