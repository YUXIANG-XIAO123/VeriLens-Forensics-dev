"""Q3 篡改类型判别：从二值掩膜与原图提取形态特征，判别整图最可疑类型。

设计边界（对齐设计稿 2026-09-28）：
- 只输出整图级类型，不做区域级类型标注。
- 两道闸门：总分门槛（final > 25）+ 逐类门槛（跑分达标的类才开放）。
- 模型缺失、依赖缺失、特征异常一律降级为 unknown，绝不抛异常。
- 运行时不依赖 scikit-learn：模型以 JSON 系数形式加载，推理用 numpy。
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL_PATH = _PROJECT_ROOT / "weights" / "type_clf.json"

# 总分门槛：融合 final 必须大于该值（即进入「中」档及以上）才输出类型。
# 依据：产品说明书 4.3 档位表（<=12 低 / <=25 轻度 / <=45 中 / <=70 高 / >70 严重）。
TYPE_SCORE_FLOOR = 25

# 逐类开放清单：仅固定测试集上精度 >= 0.80 且支持样本 >= 20 的类才列入。
# 依据：docs/Q3类型判别_跑分表_20260928.md（120 张固定测试集，每组 24 张）
#   inpaint     precision 0.960 → 开放
#   insertion   precision 0.913 → 开放
#   splice 0.750 / replacement 0.710 / copy_move 0.667 → 未达标，运行时输出 unknown
# 未列入的类在运行时返回 unknown；放宽清单须先有新的跑分表支撑。
OPEN_TYPES = ("inpaint", "insertion")

FEATURE_NAMES = (
    "n_components",        # 连通域个数
    "area_frac_max",       # 最大连通域面积占比
    "area_frac_total",     # 全部连通域面积占比
    "area_cv",             # 连通域面积变异系数
    "shape_sim_max",       # 连通域轮廓两两相似度最大值（同图复制判据）
    "shape_sim_mean",      # 同上，均值
    "laplacian_ratio",     # 掩膜内高频能量 / 全图高频能量（修补填充更平滑）
    "boundary_edge_mean",  # 掩膜边界带边缘密度均值（拼接接缝断裂）
    "boundary_edge_std",   # 同上，标准差
    "touches_border",      # 掩膜贴图边比例
    "edge_density_ratio",  # 掩膜内边缘密度 / 全图边缘密度（文字区域代理）
    "lab_color_delta",     # 掩膜内外 Lab 平均色差
    "brightness_delta",    # 掩膜内外亮度差
    "compactness_mean",    # 连通域紧致度（周长^2/面积）均值
    "rect_fill_mean",      # 连通域外接矩形填充率均值
    "centroid_spread",     # 连通域质心两两距离均值（按对角线归一）
)


def _to_gray(image: np.ndarray) -> np.ndarray:
    arr = np.asarray(image)
    if arr.ndim == 3 and arr.shape[2] >= 3:
        return cv2.cvtColor(arr[:, :, :3], cv2.COLOR_RGB2GRAY)
    return arr.astype(np.uint8)


def _to_lab(image: np.ndarray) -> np.ndarray:
    arr = np.asarray(image)
    if arr.ndim == 3 and arr.shape[2] >= 3:
        return cv2.cvtColor(arr[:, :, :3], cv2.COLOR_RGB2LAB).astype(np.float32)
    g = arr.astype(np.uint8)
    return cv2.cvtColor(g, cv2.COLOR_GRAY2RGB).astype(np.uint8)


def _empty_features() -> np.ndarray:
    return np.zeros((len(FEATURE_NAMES),), dtype=np.float64)


def _contour_similarity(mask_bool: np.ndarray, labels: np.ndarray,
                        comp_ids: list[int]) -> tuple[float, float]:
    """两两轮廓相似度（cv2.matchShapes，返回值越小越像）。空或单块时返回 0。"""
    if len(comp_ids) < 2:
        return 0.0, 0.0
    contours = []
    for cid in comp_ids:
        comp = (labels == cid).astype(np.uint8) * 255
        cnts, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if cnts:
            contours.append(max(cnts, key=cv2.contourArea))
    sims = []
    for i in range(len(contours)):
        for j in range(i + 1, len(contours)):
            d = cv2.matchShapes(contours[i], contours[j], cv2.CONTOURS_MATCH_I1, 0.0)
            sims.append(1.0 / (1.0 + float(d)))
    if not sims:
        return 0.0, 0.0
    return float(max(sims)), float(sum(sims) / len(sims))


def extract_features(mask: np.ndarray, image: np.ndarray) -> np.ndarray:
    """从二值掩膜与原图提取特征向量（长度 = len(FEATURE_NAMES)）。"""
    m = (np.asarray(mask) > 127)
    if m.ndim != 2:
        return _empty_features()
    h, w = m.shape
    gray = _to_gray(image)
    if gray.shape[:2] != (h, w):
        gray = cv2.resize(gray, (w, h), interpolation=cv2.INTER_AREA)
    total_px = float(h * w)
    if not m.any():
        return _empty_features()

    n_lab, labels, stats, centroids = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    if n_lab <= 1:
        return _empty_features()
    areas = stats[1:, cv2.CC_STAT_AREA].astype(np.float64)
    comp_ids = [c for c in range(1, n_lab) if stats[c, cv2.CC_STAT_AREA] > 0]
    areas = areas[areas > 0]
    if areas.size == 0 or not comp_ids:
        return _empty_features()

    n_components = float(areas.size)
    area_frac_max = float(areas.max() / total_px)
    area_frac_total = float(areas.sum() / total_px)
    area_cv = float(areas.std() / areas.mean()) if areas.mean() > 0 else 0.0

    keep = sorted(comp_ids, key=lambda c: -stats[c, cv2.CC_STAT_AREA])[:8]
    shape_sim_max, shape_sim_mean = _contour_similarity(m, labels, keep)

    lap = cv2.Laplacian(gray, cv2.CV_32F)
    lap_in = float(lap[m].var())
    lap_all = float(lap.var())
    laplacian_ratio = float(lap_in / lap_all) if lap_all > 1e-6 else 0.0

    edges = cv2.Canny(gray, 60, 160)
    band = cv2.dilate(m.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=1).astype(bool) & ~m
    if band.any():
        band_vals = edges[band].astype(np.float64) / 255.0
        boundary_edge_mean = float(band_vals.mean())
        boundary_edge_std = float(band_vals.std())
    else:
        boundary_edge_mean = boundary_edge_std = 0.0

    border_px = int(m[0, :].sum() + m[-1, :].sum() + m[:, 0].sum() + m[:, -1].sum())
    border_total = float(2 * (h + w))
    touches_border = float(border_px / border_total) if border_total > 0 else 0.0

    edge_all = float(edges.mean()) / 255.0
    edge_in = float(edges[m].mean()) / 255.0
    edge_density_ratio = float(edge_in / edge_all) if edge_all > 1e-6 else 0.0

    lab = _to_lab(np.asarray(image))
    if lab.shape[:2] != (h, w):
        lab = cv2.resize(lab, (w, h), interpolation=cv2.INTER_AREA)
    bg = ~m
    if bg.any():
        lab_color_delta = float(np.abs(lab[m].mean(axis=0) - lab[bg].mean(axis=0)).mean())
    else:
        lab_color_delta = 0.0
    g_f = gray.astype(np.float64)
    brightness_delta = float(g_f[m].mean() - (g_f[bg].mean() if bg.any() else g_f.mean()))

    compact = []
    rect_fill = []
    for cid in keep:
        comp = (labels == cid).astype(np.uint8)
        cnts, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not cnts:
            continue
        cnt = max(cnts, key=cv2.contourArea)
        a = float(cv2.contourArea(cnt))
        p = float(cv2.arcLength(cnt, True))
        if a > 0:
            compact.append(p * p / a)
        bw = float(stats[cid, cv2.CC_STAT_WIDTH])
        bh = float(stats[cid, cv2.CC_STAT_HEIGHT])
        if bw > 0 and bh > 0:
            rect_fill.append(a / (bw * bh))
    compactness_mean = float(np.mean(compact)) if compact else 0.0
    rect_fill_mean = float(np.mean(rect_fill)) if rect_fill else 0.0

    cen = centroids[keep] if keep else np.zeros((0, 2))
    if len(cen) >= 2:
        d = []
        for i in range(len(cen)):
            for j in range(i + 1, len(cen)):
                d.append(float(np.hypot(*(cen[i] - cen[j]))))
        centroid_spread = float(np.mean(d) / np.hypot(h, w))
    else:
        centroid_spread = 0.0

    vec = np.asarray([
        n_components, area_frac_max, area_frac_total, area_cv,
        shape_sim_max, shape_sim_mean, laplacian_ratio,
        boundary_edge_mean, boundary_edge_std, touches_border,
        edge_density_ratio, lab_color_delta, brightness_delta,
        compactness_mean, rect_fill_mean, centroid_spread,
    ], dtype=np.float64)
    return np.nan_to_num(vec, nan=0.0, posinf=0.0, neginf=0.0)


def load_model(path: str | Path | None = None) -> dict | None:
    """加载 JSON 系数模型；缺失、损坏或特征名不匹配时返回 None。"""
    p = Path(path) if path else DEFAULT_MODEL_PATH
    try:
        if not p.is_file():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if list(data.get("features", [])) != list(FEATURE_NAMES):
        return None
    for key in ("mean", "scale", "coef", "intercept", "classes"):
        if key not in data:
            return None
    return data


def _softmax(z: np.ndarray) -> np.ndarray:
    z = z - np.max(z)
    e = np.exp(z)
    return e / e.sum()


def classify(mask: np.ndarray, image: np.ndarray, score: float | None,
             model: dict | None = None) -> dict:
    """判别整图最可疑类型。

    返回 {"type": str, "confidence": float | None, "reason": str}，
    任一道闸门不通过时返回 type="unknown"，且绝不抛异常。
    """
    try:
        if score is None or float(score) <= TYPE_SCORE_FLOOR:
            return {"type": "unknown", "confidence": None,
                    "reason": f"总分未达类型输出门槛（需 > {TYPE_SCORE_FLOOR}）"}
        mdl = model if model is not None else load_model()
        if mdl is None:
            return {"type": "unknown", "confidence": None, "reason": "类型模型未就绪"}
        x = extract_features(mask, image)
        z0 = (x - np.asarray(mdl["mean"], dtype=np.float64)) / np.asarray(mdl["scale"], dtype=np.float64)
        logits = z0 @ np.asarray(mdl["coef"], dtype=np.float64).T + np.asarray(mdl["intercept"], dtype=np.float64)
        probs = _softmax(logits)
        idx = int(np.argmax(probs))
        label = str(mdl["classes"][idx])
        conf = float(probs[idx])
        if label not in OPEN_TYPES:
            return {"type": "unknown", "confidence": None,
                    "reason": f"该类未通过逐类门槛，不对外输出（{label}）"}
        return {"type": label, "confidence": round(conf, 4),
                "reason": f"掩膜形态特征判别（置信度 {conf:.2f}）"}
    except Exception as exc:  # Fail Gracefully：类型失败不影响主结论
        return {"type": "unknown", "confidence": None, "reason": f"类型判别异常：{exc}"}
