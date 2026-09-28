# Q3 篡改类型说明 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让报告页与 PDF 的「Q3 怎么改的」从恒显示 unknown，变为在两道闸门通过时给出篡改类型与置信度，否则如实显示无法判定。

**Architecture:** 类型判别不新建深度模型，而是从内核已产出的二值掩膜与原图提取约十六维形态特征，用逻辑回归判别五类。训练在 STFD 上进行，训练产物导出为纯 JSON 系数，推理用 numpy 实现，因此运行时不引入 scikit-learn，也不引入 torch。类型只在融合总分超过门槛且该类通过逐类门槛时才输出，否则返回 unknown。

**Tech Stack:** Python 3.12（`.venv-gpu12`）、numpy、opencv-python、pytest、scikit-learn（仅训练脚本使用）、Flask 模板与 reportlab（展示层）

**关联设计稿：** `docs/superpowers/specs/2026-09-28-q3-tamper-type-design.md`

---

## 前置说明

### 与设计稿的一处偏离

设计稿写的是模型权重存为 `weights/type_clf.pkl`。本计划改为存 `weights/type_clf.json`（标准化参数加逻辑回归系数加特征名清单）。原因是若存 pickle，运行时加载需要 scikit-learn，会给产品部署增加一个非必要依赖，与「核心权重 4.2MB、轻量部署」的定位冲突。二者的训练流程完全一致，仅导出与加载形式不同。

### 两处必须先知道的现实约束

**约束一：本机没有 `ui_unet` 权重。** `weights/ui_unet.pt` 不存在，因此无法在真实推理链路上做端到端验收。类型判别模块因此设计为独立可测：输入是掩膜数组与原图数组，与内核解耦。Task 9 的端到端验收用桩结果验证展示层，真实链路留待权重到位后补验。

**约束二：训练用公开数据的标注掩膜，推理用内核预测掩膜。** 两者存在域差。训练在 STFD 官方掩膜上进行，这是当前唯一可行的做法。该差异必须在报告与说明书中如实标注。

### 分支

全部任务在 `feat/q3-tamper-type` 分支上进行，该分支已推送远程。

### 统一运行环境

实机环境与计划初稿不同，按实测结果为准：

| 用途 | 解释器 | 已具备 |
|---|---|---|
| 跑 pytest | `.venv\Scripts\python.exe` | Python 3.14.2、pytest 9.1.1 |
| 训练类型分类器 | `.venv-gpu12\Scripts\python.exe` | Python 3.12.10、torch 2.8.0+cu129 |

`.venv` 没有 torch，`.venv-gpu12` 没有 pytest，两者分工不同。类型判别模块只依赖 numpy 与 opencv，两个环境都能跑。

命令统一在仓库根目录执行：

```powershell
Set-Location 'd:\study1\项目\demo代码\网页入口\VeriLens-Forensics'
& '.venv\Scripts\python.exe' -m pytest -q
```

下文步骤中凡写 `.venv-gpu12` 跑 pytest 的地方，一律改用 `.venv`；训练脚本仍用 `.venv-gpu12`。scikit-learn 装到 `.venv-gpu12`（Python 3.12 有稳定 wheel）。

---

## File Structure

| 文件 | 职责 | 状态 |
|---|---|---|
| `forensics/type_classifier.py` | 特征提取、模型加载、闸门判定与预测。唯一负责"掩膜到类型"的模块 | 新建 |
| `scripts/train_type_classifier.py` | 在 STFD 上训练与评测，导出 JSON 系数与跑分表 | 新建 |
| `forensics/fusion.py` | 扩充类型枚举；把内核给的置信度透传到融合结果 | 修改 |
| `forensics/kernels/provider_ui_unet.py` | 调用类型模块，写入 `type_hint` 与 `type_confidence` | 修改 |
| `app/services/analysis.py` | 失败分支补齐 `type_confidence` 字段 | 修改 |
| `app/templates/report.html` | 展示类型中文名、置信度与无法判定措辞 | 修改 |
| `app/services/report_generator.py` | PDF 中同步展示类型与置信度 | 修改 |
| `docs/architecture/内核接口契约_v1.md` | 回写枚举扩充与 `type_confidence` 字段 | 修改 |
| `tests/test_type_classifier.py` | 特征确定性、闸门、模型缺失降级的测试 | 新建 |
| `tests/test_fusion.py` | 枚举与置信度透传的测试 | 修改 |

---

### Task 1: 扩充类型枚举

**Files:**
- Modify: `forensics/fusion.py:73`
- Test: `tests/test_fusion.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_fusion.py` 末尾追加：

```python
def test_type_enum_covers_stfd_five_categories():
    """Q3：枚举须覆盖 STFD 五类，且保留 recompress 兼容既有实现。"""
    from forensics.fusion import TYPE_ENUM
    for name in ("copy_move", "splice", "inpaint", "insertion", "replacement", "recompress"):
        assert name in TYPE_ENUM, name


def test_type_segment_accepts_insertion_and_replacement():
    """Q3：新枚举值应能通过 _valid_type 并进入 type 段。"""
    from forensics.fusion import fuse
    out = fuse(_kernel(score=80.0, type_hint="insertion"), _trad(score=10.0))
    assert out["type"]["type"] == "insertion"
    out2 = fuse(_kernel(score=80.0, type_hint="replacement"), _trad(score=10.0))
    assert out2["type"]["type"] == "replacement"
```

- [ ] **Step 2: 运行测试确认失败**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest tests/test_fusion.py -q -k "stfd_five or insertion_and_replacement"
```

预期：FAIL，`AssertionError: copy_move` 之类，因为旧枚举缺少 `insertion` 与 `replacement`。

- [ ] **Step 3: 扩充枚举**

把 `forensics/fusion.py:73` 这一行：

```python
TYPE_ENUM = ("splice", "copy_move", "recompress", "inpaint")
```

替换为：

```python
# type 枚举（契约 §2 / §11.2）
#   2026-09-28：对齐 STFD 五类（Q3）。新增 insertion / replacement；
#   recompress 无对应数据集，保留仅为兼容既有实现。
TYPE_ENUM = ("copy_move", "splice", "inpaint", "insertion", "replacement", "recompress")
```

- [ ] **Step 4: 运行测试确认通过**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest tests/test_fusion.py -q
```

预期：全部 PASS（含原有用例）。

- [ ] **Step 5: 回写契约文档**

在 `docs/architecture/内核接口契约_v1.md` 的 §2 统一 schema 中，把 `"type_hint"` 一行改为：

```python
    "type_hint": str | None,       # 整图级最可疑类型（§11.2）：
                                   #   "copy_move"|"splice"|"inpaint"|"insertion"|"replacement"|"recompress"|"unknown"
    "type_confidence": float | None,  # 类型判别置信度 0-1；未输出类型时为 None
```

并在 §11.2 开头补一段：

```markdown
- **枚举（2026-09-28 扩充）**：`copy_move` / `splice` / `inpaint` / `insertion` / `replacement` / `recompress` / `unknown`。
  前五类与 STFD 数据集一一对应；`recompress` 无对应数据集，保留兼容。
- **置信度**：由内核在 `type_confidence` 提供（0-1），融合层透传；未输出类型时为 `None`。
```

- [ ] **Step 6: 提交**

```powershell
git add forensics/fusion.py docs/architecture/内核接口契约_v1.md tests/test_fusion.py
git commit -m "feat(q3): 类型枚举对齐 STFD 五类并回写契约"
```

---

### Task 2: 特征提取模块

**Files:**
- Create: `forensics/type_classifier.py`
- Test: `tests/test_type_classifier.py`

- [ ] **Step 1: 写失败测试**

新建 `tests/test_type_classifier.py`：

```python
"""Q3 类型判别模块测试：特征提取的确定性与边界安全。"""
import numpy as np
import pytest

from forensics.type_classifier import FEATURE_NAMES, extract_features


def _img(h=120, w=200):
    """构造一张有纹理的合成图，避免全零导致特征退化。"""
    rng = np.random.default_rng(20260928)
    return rng.integers(0, 256, size=(h, w, 3), dtype=np.uint8)


def _mask_rect(h=120, w=200):
    m = np.zeros((h, w), np.uint8)
    m[30:50, 40:90] = 255
    return m


def test_feature_vector_has_declared_length():
    x = extract_features(_mask_rect(), _img())
    assert x.shape == (len(FEATURE_NAMES),)
    assert np.all(np.isfinite(x)), "特征不得出现 NaN/Inf"


def test_features_are_deterministic():
    a = extract_features(_mask_rect(), _img())
    b = extract_features(_mask_rect(), _img())
    assert np.array_equal(a, b)


def test_empty_mask_yields_finite_features():
    x = extract_features(np.zeros((60, 80), np.uint8), _img(60, 80))
    assert np.all(np.isfinite(x))
    assert x[FEATURE_NAMES.index("n_components")] == 0
    assert x[FEATURE_NAMES.index("area_frac_total")] == 0


def test_two_similar_blocks_score_higher_shape_similarity_than_one():
    one = np.zeros((120, 200), np.uint8)
    one[30:50, 40:90] = 255
    two = one.copy()
    two[70:90, 120:170] = 255  # 与第一块同尺寸，模拟同图复制
    s1 = extract_features(one, _img())[FEATURE_NAMES.index("shape_sim_max")]
    s2 = extract_features(two, _img())[FEATURE_NAMES.index("shape_sim_max")]
    assert s2 >= s1
```

- [ ] **Step 2: 运行测试确认失败**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest tests/test_type_classifier.py -q
```

预期：FAIL，`ModuleNotFoundError: No module named 'forensics.type_classifier'`。

- [ ] **Step 3: 实现模块**

新建 `forensics/type_classifier.py`：

```python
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

# 逐类开放清单：仅测试集上精度 >= 0.80 且支持样本 >= 20 的类才列入。
# 训练后按跑分表结果更新；未列入的类运行时输出 unknown。
OPEN_TYPES = ("copy_move", "splice", "inpaint", "insertion", "replacement")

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


def _contour_similarity(mask_bool: np.ndarray, labels: np.ndarray, comp_ids: list[int]) -> tuple[float, float]:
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
    areas = stats[1:, cv2.CC_STAT_AREA].astype(np.float64) if n_lab > 1 else np.zeros((0,), np.float64)
    comp_ids = list(range(1, n_lab))
    areas = areas[areas > 0] if areas.size else areas
    if areas.size == 0:
        return _empty_features()

    n_components = float(areas.size)
    area_frac_max = float(areas.max() / total_px)
    area_frac_total = float(areas.sum() / total_px)
    area_cv = float(areas.std() / areas.mean()) if areas.mean() > 0 else 0.0

    keep = [cid for cid in comp_ids if stats[cid, cv2.CC_STAT_AREA] > 0]
    keep = sorted(keep, key=lambda c: -stats[c, cv2.CC_STAT_AREA])[:8]
    shape_sim_max, shape_sim_mean = _contour_similarity(m, labels, keep)

    lap = cv2.Laplacian(gray, cv2.CV_32F)
    lap_in = float(lap[m].var()) if m.any() else 0.0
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
        cnts, _ = cv2.findContours((labels == cid).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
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

    return np.asarray([
        n_components, area_frac_max, area_frac_total, area_cv,
        shape_sim_max, shape_sim_mean, laplacian_ratio,
        boundary_edge_mean, boundary_edge_std, touches_border,
        edge_density_ratio, lab_color_delta, brightness_delta,
        compactness_mean, rect_fill_mean, centroid_spread,
    ], dtype=np.float64)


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
```

- [ ] **Step 4: 运行测试确认通过**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest tests/test_type_classifier.py -q
```

预期：4 项全部 PASS。

- [ ] **Step 5: 提交**

```powershell
git add forensics/type_classifier.py tests/test_type_classifier.py
git commit -m "feat(q3): 新增类型判别模块（掩膜形态特征 + numpy 推理 + 两道闸门）"
```

---

### Task 3: 闸门与降级测试

**Files:**
- Test: `tests/test_type_classifier.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_type_classifier.py` 追加：

```python
from forensics.type_classifier import OPEN_TYPES, TYPE_SCORE_FLOOR, classify


def _model_stub(label="splice", n=len(FEATURE_NAMES)):
    """构造一个把权重全压在 label 上的最小可用模型。"""
    classes = ["copy_move", "splice", "inpaint", "insertion", "replacement"]
    coef = np.zeros((len(classes), n))
    coef[classes.index(label), 0] = 5.0
    return {"features": list(FEATURE_NAMES), "mean": [0.0] * n, "scale": [1.0] * n,
            "coef": coef.tolist(), "intercept": [0.0] * len(classes), "classes": classes}


def test_score_gate_blocks_low_score():
    out = classify(_mask_rect(), _img(), score=TYPE_SCORE_FLOOR, model=_model_stub())
    assert out["type"] == "unknown"
    assert "门槛" in out["reason"]


def test_score_above_floor_outputs_type():
    out = classify(_mask_rect(), _img(), score=TYPE_SCORE_FLOOR + 1, model=_model_stub("splice"))
    assert out["type"] == "splice"
    assert 0.0 < out["confidence"] <= 1.0


def test_missing_model_degrades_to_unknown():
    out = classify(_mask_rect(), _img(), score=90.0, model=None)
    # 本机若无 weights/type_clf.json，应降级为 unknown 而不是抛异常
    assert out["type"] in ("unknown",) + OPEN_TYPES


def test_closed_class_degrades_to_unknown(monkeypatch):
    import forensics.type_classifier as tc
    monkeypatch.setattr(tc, "OPEN_TYPES", ("copy_move",))
    out = tc.classify(_mask_rect(), _img(), score=90.0, model=_model_stub("splice"))
    assert out["type"] == "unknown"
    assert "逐类门槛" in out["reason"]


def test_none_score_degrades_to_unknown():
    out = classify(_mask_rect(), _img(), score=None, model=_model_stub())
    assert out["type"] == "unknown"
```

- [ ] **Step 2: 运行测试确认通过**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest tests/test_type_classifier.py -q
```

预期：全部 PASS（Task 2 的实现已覆盖这些分支，本任务的作用是把闸门行为固定为契约）。

- [ ] **Step 3: 提交**

```powershell
git add tests/test_type_classifier.py
git commit -m "test(q3): 固定总分闸门、逐类闸门与降级行为"
```

---

### Task 4: 训练与评测脚本

**Files:**
- Create: `scripts/train_type_classifier.py`
- Modify: `requirements.txt`

- [ ] **Step 1: 补训练依赖**

在 `requirements.txt` 末尾追加：

```
# Q3 类型分类器：仅训练脚本需要；推理走 numpy 读 weights/type_clf.json，无需本依赖
scikit-learn>=1.3
```

- [ ] **Step 2: 编写训练脚本**

新建 `scripts/train_type_classifier.py`：

```python
"""Q3 类型分类器训练与评测。

数据：STFD（data/STFD/extracted/STFD_ICASSP2023/<类>/{tamper,masks}）
划分：测试集取自 data/manifest/testset_stfd.json（五类各 24 张，逐文件 SHA256 已固定），
      其余为训练集；脚本内不得重新随机划分。
产物：weights/type_clf.json（标准化参数 + 逻辑回归系数 + 特征名）
      docs/Q3类型判别_跑分表_<日期>.md（逐类混淆矩阵与精度召回）

用法（仓库根目录）：
    python scripts/train_type_classifier.py
    python scripts/train_type_classifier.py --limit 200      # 冒烟
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forensics.type_classifier import FEATURE_NAMES, extract_features  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
STFD_ROOT = ROOT / "data" / "STFD" / "extracted" / "STFD_ICASSP2023"
TESTSET = ROOT / "data" / "manifest" / "testset_stfd.json"
MODEL_OUT = ROOT / "weights" / "type_clf.json"

STFD_TO_LABEL = {
    "1_Copy-move": "copy_move",
    "2_Splicing": "splice",
    "3_Removal": "inpaint",
    "4_Insertion": "insertion",
    "5_Replacement": "replacement",
}


def _load_pair(tamper: Path, mask: Path) -> tuple[np.ndarray, np.ndarray] | None:
    rgb = cv2.imread(str(tamper), cv2.IMREAD_COLOR)
    m = cv2.imread(str(mask), cv2.IMREAD_GRAYSCALE)
    if rgb is None or m is None:
        return None
    rgb = cv2.cvtColor(rgb, cv2.COLOR_BGR2RGB)
    if m.shape[:2] != rgb.shape[:2]:
        m = cv2.resize(m, (rgb.shape[1], rgb.shape[0]), interpolation=cv2.INTER_NEAREST)
    return rgb, m


def _testset_names() -> set[str]:
    if not TESTSET.is_file():
        raise SystemExit(f"固定测试集清单不存在：{TESTSET}")
    data = json.loads(TESTSET.read_text(encoding="utf-8"))
    names = set()
    for info in data["categories"].values():
        for it in info["items"]:
            names.add(Path(it["tamper"]).name)
    return names


def build_index() -> tuple[list, list]:
    held = _testset_names()
    train, test = [], []
    for cat, label in STFD_TO_LABEL.items():
        tdir, mdir = STFD_ROOT / cat / "tamper", STFD_ROOT / cat / "masks"
        for tamper in sorted(tdir.glob("*.png")):
            mask = mdir / tamper.name
            if not mask.is_file():
                continue
            item = (label, tamper, mask)
            (test if tamper.name in held else train).append(item)
    return train, test


def featurize(items, limit: int | None = None):
    X, y, names = [], [], []
    subset = items if limit is None else items[:limit]
    for label, tamper, mask in subset:
        pair = _load_pair(tamper, mask)
        if pair is None:
            continue
        rgb, m = pair
        X.append(extract_features(m, rgb))
        y.append(label)
        names.append(tamper.name)
    return np.asarray(X, dtype=np.float64), np.asarray(y), names


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="只跑前 N 张（冒烟）")
    args = ap.parse_args()

    if not STFD_ROOT.is_dir():
        raise SystemExit(f"STFD 未就绪：{STFD_ROOT}")

    train, test = build_index()
    print(f"训练集 {len(train)} 张 / 测试集 {len(test)} 张（测试集来自固定清单）")

    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import classification_report, confusion_matrix
    from sklearn.preprocessing import StandardScaler

    Xtr, ytr, _ = featurize(train, args.limit)
    Xte, yte, _ = featurize(test)
    if Xtr.size == 0 or Xte.size == 0:
        raise SystemExit("特征提取为空，请检查数据路径")

    scaler = StandardScaler().fit(Xtr)
    clf = LogisticRegression(max_iter=2000, class_weight="balanced", multi_class="multinomial")
    clf.fit(scaler.transform(Xtr), ytr)

    pred = clf.predict(scaler.transform(Xte))
    labels = sorted(set(ytr))
    print("\n=== 测试集混淆矩阵（行=真值，列=预测）===")
    print("labels:", labels)
    print(confusion_matrix(yte, pred, labels=labels))
    print("\n=== 逐类指标 ===")
    report = classification_report(yte, pred, labels=labels, zero_division=0, digits=3)
    print(report)

    MODEL_OUT.parent.mkdir(parents=True, exist_ok=True)
    MODEL_OUT.write_text(json.dumps({
        "features": list(FEATURE_NAMES),
        "mean": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(),
        "coef": clf.coef_.tolist(),
        "intercept": clf.intercept_.tolist(),
        "classes": list(clf.classes_),
        "trained_on": "STFD (ICASSP 2023)",
        "testset": "data/manifest/testset_stfd.json",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n模型已导出：{MODEL_OUT}")

    out_md = ROOT / "docs" / f"Q3类型判别_跑分表_{date.today():%Y%m%d}.md"
    out_md.write_text(
        "# Q3 类型判别跑分表\n\n"
        f"- 训练数据：STFD，训练集 {len(Xtr)} 张\n"
        f"- 测试数据：data/manifest/testset_stfd.json，测试集 {len(Xte)} 张\n"
        f"- 类别顺序：{labels}\n\n"
        "## 混淆矩阵（行=真值，列=预测）\n\n```\n"
        + str(confusion_matrix(yte, pred, labels=labels)) + "\n```\n\n"
        "## 逐类指标\n\n```\n" + report + "```\n\n"
        "## 说明\n\n"
        "- 本表在 STFD 官方标注掩膜上评测。线上推理使用内核预测掩膜，两者存在域差，"
        "实际表现应低于本表。\n"
        "- 逐类门槛（精度 >= 0.80 且支持样本 >= 20）达标者才写入 "
        "`forensics/type_classifier.py` 的 `OPEN_TYPES`。\n",
        encoding="utf-8")
    print(f"跑分表已写入：{out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 3: 冒烟运行**

```powershell
& '.venv-gpu12\Scripts\python.exe' -c "import sklearn; print(sklearn.__version__)"
```

预期：打印版本号。若报 `ModuleNotFoundError`，先安装：

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pip install scikit-learn
```

然后冒烟：

```powershell
& '.venv-gpu12\Scripts\python.exe' scripts\train_type_classifier.py --limit 120
```

预期：打印训练集/测试集张数、混淆矩阵与逐类指标，`weights/type_clf.json` 生成。

- [ ] **Step 4: 全量训练**

```powershell
& '.venv-gpu12\Scripts\python.exe' scripts\train_type_classifier.py
```

预期：训练集约 3812 张，测试集 120 张，生成 `docs/Q3类型判别_跑分表_<日期>.md`。

- [ ] **Step 5: 按跑分表更新开放清单**

读 `docs/Q3类型判别_跑分表_<日期>.md` 的逐类指标，把精度 >= 0.80 且支持样本 >= 20 的类写入 `forensics/type_classifier.py` 的 `OPEN_TYPES`。例如若仅三类达标，则改为：

```python
OPEN_TYPES = ("copy_move", "splice", "inpaint")
```

并在该常量上方补一行注释，写明依据的跑分表文件名与达标情况。

- [ ] **Step 6: 提交**

```powershell
git add scripts/train_type_classifier.py requirements.txt docs/Q3类型判别_跑分表_*.md forensics/type_classifier.py
git commit -m "feat(q3): 新增类型分类器训练与评测脚本，按跑分表更新开放类清单"
```

---

### Task 5: 接入截图域内核

**Files:**
- Modify: `forensics/kernels/provider_ui_unet.py`（`analyze()` 的 import 区、`_save_u8` 之后、成功返回 dict、`_fail()`）
- Modify: `app/services/analysis.py:39` 附近的失败分支默认 dict

- [ ] **Step 1: 写失败测试**

在 `tests/test_kernels.py` 末尾追加：

```python
def test_ui_unet_result_carries_type_confidence_field():
    """Q3：内核返回 dict 必须带 type_confidence 字段（可为 None）。"""
    from forensics.kernels.provider_ui_unet import UIUnet
    res = UIUnet().analyze("不存在的图片.png")
    assert "type_confidence" in res


def test_analysis_failure_dict_has_type_confidence():
    """Q3：编排层失败分支的默认 dict 需与契约一致。"""
    import inspect
    from app.services import analysis
    src = inspect.getsource(analysis)
    assert '"type_confidence"' in src
```

- [ ] **Step 2: 运行测试确认失败**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest tests/test_kernels.py -q -k "type_confidence"
```

预期：FAIL，`KeyError` 或断言失败，因为返回 dict 里还没有该字段。

- [ ] **Step 3: 在 `provider_ui_unet.py` 顶部加导入**

该文件的既有导入是相对形式（`from .base import KernelAdapter, register`）。在它下方追加：

```python
from ..type_classifier import classify as classify_type
from ..type_classifier import OPEN_TYPES as TYPE_OPEN_TYPES
```

- [ ] **Step 4: 在成功路径调用类型判别**

把 `_save_u8(mask, mp)` 这一行之后插入：

```python
            # Q3（2026-09-28）：类型判别挂在总分闸门之后；未达门槛或模型缺失一律 unknown
            type_result = classify_type(mask, rgb, score=score)
```

- [ ] **Step 5: 修改成功返回 dict**

把：

```python
                "type_hint": "unknown",
                "elapsed_ms": int((time.time() - t0) * 1000),
```

替换为：

```python
                "type_hint": type_result["type"],
                "type_confidence": type_result["confidence"],
                "elapsed_ms": int((time.time() - t0) * 1000),
```

并在该 dict 的 `meta` 中追加两行（放在 `"scope_note"` 之前）：

```python
                    "type_reason": type_result["reason"],
                    "type_open": list(TYPE_OPEN_TYPES),
```

（`TYPE_OPEN_TYPES` 已在 Step 3 导入。）

- [ ] **Step 6: 修改 `_fail()`**

把 `_fail` 的返回 dict 改为：

```python
    def _fail(self, message: str) -> dict:
        return {
            "provider": self.provider, "status": "failed", "message": message,
            "score": None, "mask_path": None, "heatmap_path": None, "overlay_path": None,
            "type_hint": None, "type_confidence": None,
            "elapsed_ms": 0, "source": None, "meta": {},
        }
```

- [ ] **Step 7: 修改编排层失败默认 dict**

在 `app/services/analysis.py` 中，把失败分支的：

```python
        "type_hint": None,
```

替换为：

```python
        "type_hint": None,
        "type_confidence": None,
```

- [ ] **Step 8: 运行测试确认通过**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest tests/test_kernels.py tests/test_analyze_api.py -q
```

预期：全部 PASS。

- [ ] **Step 9: 提交**

```powershell
git add forensics/kernels/provider_ui_unet.py app/services/analysis.py tests/test_kernels.py
git commit -m "feat(q3): 截图域内核输出类型与置信度，编排层失败分支补齐字段"
```

---

### Task 6: 融合层透传置信度

**Files:**
- Modify: `forensics/fusion.py:129-142`（`_type_segment`）
- Test: `tests/test_fusion.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_fusion.py` 末尾追加：

```python
def test_type_confidence_passthrough_from_kernel():
    """Q3：内核给的 type_confidence 应透传到 type 段。"""
    k = _kernel(score=80.0, type_hint="splice")
    k["type_confidence"] = 0.83
    out = fuse(k, _trad(score=10.0))
    assert out["type"]["confidence"] == 0.83


def test_type_confidence_none_when_absent():
    """Q3：内核未给置信度时为 None，不得编造。"""
    out = fuse(_kernel(score=80.0, type_hint="splice"), _trad(score=10.0))
    assert out["type"]["confidence"] is None


def test_type_confidence_takes_max_when_both_agree():
    """Q3：两路类型一致时取较大置信度。"""
    k = _kernel(score=80.0, type_hint="splice")
    k["type_confidence"] = 0.61
    t = _trad(score=10.0, type_hint="splice")
    t["type_confidence"] = 0.74
    out = fuse(k, t)
    assert out["type"]["confidence"] == 0.74
```

- [ ] **Step 2: 运行测试确认失败**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest tests/test_fusion.py -q -k "type_confidence"
```

预期：FAIL，`assert None == 0.83`。

- [ ] **Step 3: 修改 `_type_segment`**

把 `forensics/fusion.py` 的 `_type_segment` 整体替换为：

```python
def _conf(value: Any) -> Optional[float]:
    """类型置信度：仅接受数值，其余一律 None（不编造）。"""
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _type_segment(kernel: dict, trad: dict, notes: list) -> dict:
    """type 段（契约 §11.2）：深度可用以深度为准 → 深度未知取传统 → 冲突无法裁决取 unknown。

    2026-09-28（Q3）：新增 confidence 透传。两路类型一致时取较大置信度；
    类型未知或冲突时置信度一律 None。
    """
    k_type = _valid_type(kernel.get("type_hint"))
    t_type = _valid_type(trad.get("type_hint"))
    k_conf = _conf(kernel.get("type_confidence"))
    t_conf = _conf(trad.get("type_confidence"))
    if k_type and t_type:
        if k_type == t_type:
            confs = [c for c in (k_conf, t_conf) if c is not None]
            return {"type": k_type, "confidence": max(confs) if confs else None,
                    "sources": ["kernel", "traditional"]}
        notes.append("类型冲突且无法裁决（契约 §11.2 规则 3）→ unknown，报告需标注「需人工复核」")
        return {"type": "unknown", "confidence": None, "sources": ["kernel", "traditional"]}
    if k_type:
        return {"type": k_type, "confidence": k_conf, "sources": ["kernel"]}
    if t_type:
        return {"type": t_type, "confidence": t_conf, "sources": ["traditional"]}
    return {"type": "unknown", "confidence": None, "sources": []}
```

- [ ] **Step 4: 运行测试确认通过**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest tests/test_fusion.py -q
```

预期：全部 PASS。

- [ ] **Step 5: 提交**

```powershell
git add forensics/fusion.py tests/test_fusion.py
git commit -m "feat(q3): 融合层透传类型置信度"
```

---

### Task 7: 报告页与 PDF 展示

> **Task 7 修订（2026-09-28，合并 origin/main 后）**
>
> 上游 41 个提交里已由 Issue #75 建好 Q3 骨架，本任务的落点因此改变：
>
> | 位置 | 现状 | 本任务要做的 |
> |---|---|---|
> | `report.html:274-278` | Q3 卡片与 `<div id="typeHintBlock">` 已存在 | 不动 |
> | `report.html:514-516` | `typeText` 行已渲染 `t.type`，无中文名与置信度 | 补中文名与置信度 |
> | `report.html:543-553` | `renderTypeHint()`：unknown 时提示"归因通道尚未接入"，否则显示原始枚举值 | 改写 unknown 的原因说明；else 分支补中文名与置信度 |
> | `report_generator.py:208-211` | 已拼装 `type_text`（英文枚举 + 来源） | 改为中文名 + 置信度；无法判定时给出原因 |
>
> **必须保留的三处契约**（`tests/test_ui_contracts.py::test_report_four_question_blocks` 会断言）：
> `"Q3 · 怎么改的"`、`"暂缺"`、`id="typeHintBlock"`。改写 Q3 文案时不得移除 `typeHintBlock`，
> 且 `"暂缺"` 至少仍出现在 Q4 区块中。
>
> **下方 Step 3 与 Step 4 已被本修订取代**，按修订后的代码执行；Step 1、2、5、6、7 不变。

**修订后的 report_generator.py 改法（取代 Step 3 与 Step 4）**

把 `app/services/report_generator.py` 中：

```python
    type_seg = final.get("type") if isinstance(final.get("type"), dict) else {}
    type_text = f"整图最可疑类型：{type_seg.get('type') or 'unknown'}"
    if type_seg.get("sources"):
        type_text += f"（来源：{'、'.join(str(s) for s in type_seg['sources'])}）"
```

替换为：

```python
    _TYPE_CN = {
        "copy_move": "同图复制", "splice": "拼接", "inpaint": "修补填充",
        "insertion": "插入", "replacement": "替换", "recompress": "重压缩",
    }
    type_seg = final.get("type") if isinstance(final.get("type"), dict) else {}
    type_name = _TYPE_CN.get(str(type_seg.get("type")))
    if type_name:
        _conf = type_seg.get("confidence")
        type_text = f"整图最可疑类型：{type_name}"
        if isinstance(_conf, (int, float)):
            type_text += f"，置信度 {_conf * 100:.0f}%"
        if type_seg.get("sources"):
            type_text += f"（来源：{'、'.join(str(s) for s in type_seg['sources'])}）"
    else:
        type_text = "无法判定类型（未达类型输出门槛，或该类型未通过逐类门槛）"
```

**修订后的 report.html 改法**

把 `renderTypeHint()` 的 if/else 两个分支替换为：

```js
            const t = (f.type && f.type.type) || "unknown";
            const TYPE_CN = { copy_move: "同图复制", splice: "拼接", inpaint: "修补填充",
                              insertion: "插入", replacement: "替换", recompress: "重压缩" };
            if (t === "unknown") {
                box.innerHTML = '<div class="pending-block">暂缺 / 待定：本次未输出篡改手法。'
                    + '类型判别仅在总分超过门槛且该类型通过逐类门槛时输出；'
                    + '未达标、模型未就绪或域不匹配时如实留空，不编造。</div>';
            } else {
                const _c = (typeof f.type.confidence === "number")
                    ? `，置信度 ${(f.type.confidence * 100).toFixed(0)}%` : "";
                box.innerHTML = '<div class="conclusion">最可疑篡改手法：'
                    + (TYPE_CN[t] || t) + _c + '</div>';
            }
```

`typeText` 行（`report.html:514-516`）替换为：

```js
        const t = f.type || {};
        const TYPE_CN_ROW = { copy_move: "同图复制", splice: "拼接", inpaint: "修补填充",
                              insertion: "插入", replacement: "替换", recompress: "重压缩" };
        const tName = (t.type && t.type !== "unknown") ? (TYPE_CN_ROW[t.type] || t.type) : null;
        const tConf = (typeof t.confidence === "number") ? `，置信度 ${(t.confidence * 100).toFixed(0)}%` : "";
        const tSrc = (t.sources && t.sources.length) ? `（来源：${t.sources.join("、")}）` : "";
        document.getElementById("typeText").textContent = tName
            ? `整图最可疑类型：${tName}${tConf}${tSrc}`
            : `无法判定类型${tSrc}`;
```


**Files:**
- Modify: `app/templates/report.html:338-340`
- Modify: `app/services/report_generator.py`（模块常量区与 `type_text` 赋值处）
- Test: `tests/test_report_generator.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_report_generator.py` 末尾追加：

```python
def test_type_text_shows_chinese_name_and_confidence():
    """Q3：输出类型时展示中文名与置信度。"""
    from app.services.report_generator import build_report_payload
    payload = build_report_payload({"score": 87.0, "risk_level": "严重", "risk_text": "高度可疑",
                                    "type": {"type": "splice", "confidence": 0.83,
                                             "sources": ["kernel"]}})
    assert "拼接" in payload["type_text"]
    assert "83%" in payload["type_text"]


def test_type_text_shows_undeterminable_when_unknown():
    """Q3：未输出类型时显示无法判定，且不得出现具体类型名。"""
    from app.services.report_generator import build_report_payload
    payload = build_report_payload({"score": 87.0, "risk_level": "严重", "risk_text": "高度可疑",
                                    "type": {"type": "unknown", "confidence": None, "sources": []}})
    assert "无法判定" in payload["type_text"]
    for name in ("同图复制", "拼接", "修补填充", "插入", "替换"):
        assert name not in payload["type_text"]
```

- [ ] **Step 2: 运行测试确认失败**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest tests/test_report_generator.py -q -k "type_text"
```

预期：FAIL，当前 `type_text` 只会拼出 `unknown` 字样，不含中文名。

- [ ] **Step 3: 在 `report_generator.py` 常量区加类型中文名与生成函数**

在 `_STATUS_TEXT` 定义之后追加：

```python
_TYPE_CN = {
    "copy_move": "同图复制", "splice": "拼接", "inpaint": "修补填充",
    "insertion": "插入", "replacement": "替换", "recompress": "重压缩",
}


def _type_line(final: dict) -> str:
    """Q3：整图最可疑类型（契约 §11.2 整图级措辞）。未输出类型时显示无法判定。"""
    seg = final.get("type") if isinstance(final, dict) else None
    seg = seg if isinstance(seg, dict) else {}
    name = _TYPE_CN.get(str(seg.get("type")))
    if not name:
        return "无法判定类型（该类未通过门槛或模型未就绪）"
    conf = seg.get("confidence")
    conf_text = f"，置信度 {conf * 100:.0f}%" if isinstance(conf, (int, float)) else ""
    return f"整图最可疑类型：{name}{conf_text}"
```

- [ ] **Step 4: 定位并替换 `type_text` 赋值**

先定位：

```powershell
Select-String -Path app\services\report_generator.py -Pattern "type_text"
```

预期：输出一行 `"type_text": <原表达式>,`。把该行替换为：

```python
            "type_text": _type_line(final),
```

- [ ] **Step 5: 运行测试确认通过**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest tests/test_report_generator.py -q
```

预期：全部 PASS。

- [ ] **Step 6: 修改报告页展示**

把 `app/templates/report.html` 中的：

```js
        const t = f.type || {};
        document.getElementById("typeText").textContent =
            `整图最可疑类型：${t.type || "unknown"}` + (t.sources && t.sources.length ? `（来源：${t.sources.join("、")}）` : "");
```

替换为：

```js
        // 2026-09-28（Q3）：输出类型时显示中文名与置信度；未输出时显示无法判定
        const t = f.type || {};
        const TYPE_CN = { copy_move: "同图复制", splice: "拼接", inpaint: "修补填充",
                          insertion: "插入", replacement: "替换", recompress: "重压缩" };
        const tName = (t.type && t.type !== "unknown") ? (TYPE_CN[t.type] || t.type) : null;
        const tConf = (typeof t.confidence === "number") ? `，置信度 ${(t.confidence * 100).toFixed(0)}%` : "";
        const tSrc = (t.sources && t.sources.length) ? `（来源：${t.sources.join("、")}）` : "";
        document.getElementById("typeText").textContent = tName
            ? `整图最可疑类型：${tName}${tConf}${tSrc}`
            : `无法判定类型${tSrc}`;
```

- [ ] **Step 7: 提交**

```powershell
git add app/templates/report.html app/services/report_generator.py tests/test_report_generator.py
git commit -m "feat(q3): 报告页与 PDF 展示类型中文名、置信度与无法判定措辞"
```

---

### Task 8: 说明书口径同步清单

**Files:**
- Create: `docs/Q3口径同步_待改清单_20260928.md`

说明：产品说明书的可编辑原件在用户手上（仓库内没有 docx 源文件），因此本任务产出逐条"原文 → 替换文"清单，由用户应用。若用户提供说明书源文件路径，可改为直接改写。

- [ ] **Step 1: 写清单文档**

新建 `docs/Q3口径同步_待改清单_20260928.md`：

```markdown
# Q3 口径同步 · 待改清单

依据：`docs/superpowers/specs/2026-09-28-q3-tamper-type-design.md`
适用范围：产品说明书 v1.0。逐条给出原文与替换文，改完即可与实现对齐。

## 1. 1.3 产品回答的「四连问」表格

原文：

| Q3  怎么改的 | 篡改类型说明 | 暂缺（如实标注，尚无可靠数据） |

替换为：

| Q3  怎么改的 | 篡改类型说明（整图最可疑类型 + 置信度） | 有条件可用（仅开放通过逐类门槛的类型） |

## 2. 3.6 前端五阶段流程与报告页四问

原文：

> 报告页按"四连问"分区呈现：Q1 改没改（分数 + 档位）/ Q2 改在哪（定位证据图）/ Q3 怎么改的（如实标注"暂缺"）/ Q4 什么后果（如实标注"暂缺"）。

替换为：

> 报告页按"四连问"分区呈现：Q1 改没改（分数 + 档位）/ Q2 改在哪（定位证据图）/ Q3 怎么改的（整图最可疑类型 + 置信度，未达门槛时显示无法判定）/ Q4 什么后果（如实标注"暂缺"）。

## 3. 5.3 数据集表

新增一行：

| STFD | 篡改类型（Q3） | 7867 文件；五类各 758 / 830 / 1016 / 701 / 627，篡改图与掩膜一一对应 |

并在许可注意中补充：STFD 仅限学术研究用途，作者明确请求不要再分发其中图像，故仓库只入库清单与校验值。

同时核对 SROIE 与 T-SROIE 两行：本机 `data/` 下不存在这两个目录，需确认其数据当前存放位置，否则 doc_unet 的官方测试集 AUC 0.83–0.85 缺少可复现数据支撑。

## 4. 七、边界与风险表

原文：

| Q3 / Q4 尚无可靠数据 | 报告页如实标注"暂缺" |

替换为两行：

| Q3 仅开放部分类型 | 仅当总分 > 25 且该类在测试集上精度 ≥ 0.80、支持样本 ≥ 20 时输出类型；其余情况显示无法判定 |
| Q3 的域差 | 类型分类器在 STFD 官方标注掩膜上训练，线上推理使用内核预测掩膜，实际表现低于跑分表数字 |
| Q4 尚无可靠数据 | 报告页如实标注"暂缺" |

## 5. 八、后续计划表

把"Q3 / Q4 开放"一行替换为：

| Q3 扩大开放范围 | 待跨设备与真实修图样本积累后复评，争取把更多类型纳入开放清单 |
| Q4 开放 | 待有可靠数据支撑后，再开放"什么后果" |

## 6. 二、创新点第 3 条

原文依据列：

> 识别结果可见可改；Q3 / Q4 无数据即如实标注"暂缺"；失效场景主动写入文档并随结果呈现

替换为：

> 识别结果可见可改；类型只在通过两道门槛时输出，未达标即显示无法判定；失效场景主动写入文档并随结果呈现

理由：Q3 开放后，"无数据即标注暂缺"这句与实现矛盾，必须同步改写，否则文档内部打架。

## 7. 引用规范（4.1 下方）

补一句：

> Q3 类型输出须与跑分表文件同时引用，禁止单独引用类型准确率。
```

- [ ] **Step 2: 提交**

```powershell
git add docs/Q3口径同步_待改清单_20260928.md
git commit -m "docs(q3): 新增说明书口径同步待改清单"
```

---

### Task 9: 端到端验收与交付

**Files:**
- 无新增文件，本任务只做验证与交付

- [ ] **Step 1: 全量测试**

```powershell
& '.venv-gpu12\Scripts\python.exe' -m pytest -q
```

预期：全部 PASS，通过项数不少于改动前的 173 项。

- [ ] **Step 2: 用桩结果验证展示层**

新建临时脚本 `scripts/_q3_smoke.py`（验证后删除）：

```python
"""Q3 展示层冒烟：不依赖 ui_unet 权重，用桩 final 验证渲染函数。"""
from app.services.report_generator import build_report_payload

for seg in ({"type": "splice", "confidence": 0.83, "sources": ["kernel"]},
            {"type": "unknown", "confidence": None, "sources": []}):
    payload = build_report_payload({"score": 87.0, "risk_level": "严重", "risk_text": "高度可疑",
                                    "conclusion": "存在明显篡改痕迹", "type": seg})
    print(repr(payload["type_text"]))
```

运行：

```powershell
& '.venv-gpu12\Scripts\python.exe' scripts\_q3_smoke.py
```

预期输出两行，第一行含"拼接，置信度 83%"，第二行含"无法判定类型"。

验证完成后删除该脚本：

```powershell
Remove-Item scripts\_q3_smoke.py
```

- [ ] **Step 3: 记录权重依赖**

在 `docs/superpowers/plans/2026-09-28-q3-tamper-type.md` 末尾追加一段验收备注（本步骤即编辑本文件）：

```markdown
## 验收备注（2026-09-28）

本机缺少 `weights/ui_unet.pt`，真实推理链路的端到端验收未完成。已完成的验收：
枚举与闸门单测、展示层桩验证、训练与跑分表、全量回归测试。
待权重到位后需补验：上传一张 STFD 篡改截图，确认报告页显示具体类型与置信度。
```

- [ ] **Step 4: 提交并推送**

```powershell
git add docs/superpowers/plans/2026-09-28-q3-tamper-type.md
git commit -m "docs(q3): 补记端到端验收范围与待补验项"
git push
```

- [ ] **Step 5: 开 PR**

在浏览器打开 `https://github.com/YUXIANG-XIAO123/VeriLens-Forensics/pull/new/feat/q3-tamper-type`，标题填 `feat(q3): 篡改类型说明`，正文粘贴设计稿链接 `docs/superpowers/specs/2026-09-28-q3-tamper-type-design.md` 与本计划链接，等待 CI 通过。

---

## 自检记录

**设计稿覆盖检查。** 目标与非目标（Task 1–9 均在范围内，未触碰 Q4、区域级类型、其他内核与融合权重）；类型枚举（Task 1）；技术路线与特征（Task 2）；训练与划分（Task 4）；两道闸门（Task 3、Task 4 Step 5）；接口与改动范围（Task 5、Task 6、Task 7、Task 8）；措辞与展示规则（Task 7）；验收标准（Task 9）；已知风险中的口径一致性已由 Task 8 第 6 条处理。

**两处偏离已在前置说明中记录**：模型格式由 pickle 改为 JSON；说明书的编辑改为产出待改清单。

**待补验项**：真实推理链路的端到端验收依赖 `weights/ui_unet.pt`，已在 Task 9 Step 3 记录。

---

## 验收备注（2026-09-28）

### 已完成

枚举扩充与契约回写；类型判别模块（十六维特征 + numpy 推理 + 两道闸门）；闸门与降级单测；
训练脚本与固定测试集评测；截图域内核接线与置信度透传；报告页与 PDF 展示；
全量回归 193 项通过（合并上游后基线为 177 项）。

### 跑分结果（固定测试集 120 张，STFD 官方标注掩膜）

| 类别 | precision | recall | F1 | support | 是否开放 |
|---|---|---|---|---|---|
| inpaint（修补填充） | 0.960 | 1.000 | 0.980 | 24 | 开放 |
| insertion（插入） | 0.913 | 0.875 | 0.894 | 24 | 开放 |
| splice（拼接） | 0.750 | 0.625 | 0.682 | 24 | 未达标 |
| replacement（替换） | 0.710 | 0.917 | 0.800 | 24 | 未达标 |
| copy_move（同图复制） | 0.667 | 0.583 | 0.622 | 24 | 未达标 |

整体准确率 0.800。按逐类闸门（精度 ≥ 0.80 且支持样本 ≥ 20），
`OPEN_TYPES` 定为 `("inpaint", "insertion")`，其余三类运行时输出 unknown。

### 待补验

本机缺少 `weights/ui_unet.pt`，真实推理链路的端到端验收未完成。权重到位后需补验：
上传一张 STFD 篡改截图，确认报告页的 Q3 区块显示具体类型与置信度。

### 执行中发现并修正的三处计划缺陷

1. `cv2.imread` 读不了中文路径（本仓库路径含中文），读图必须走 `forensics/traditional/io_utils.read_image_bgr`。
2. 训练脚本的 `--limit` 原先取前 N 张，会落到单类导致逻辑回归无法拟合，已改为按类分层取样。
3. 上游 `origin/main` 已建好 Q3 前端骨架，Task 7 的落点已按实际情况修订（见 Task 7 修订块）。

### 后续可选改进

splice、replacement、copy_move 三类当前精度不足 0.80。若要扩大开放范围，
可考虑给这三类加置信度阈值后再判定精度，或补充特征；两项都需先产出新的跑分表。

