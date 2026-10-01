"""传统取证线索包（契约 v1 §5 · 段1 保强度 / 段2 唯一聚合 §12）。

四线索：
- analyze_ela     ELA 重存误差（段1 ÷255 保强度）
- analyze_noise   NLMeans 残差局部 std（段1 ÷255 保强度）
- analyze_ghost   单质量重存误差（段1 ÷255 保强度）
- analyze_edge    Sobel 梯度幅值（段1 ÷255 保强度）

段1 归一化：各线索直接 ÷255 clip 到 [0,1]，保留绝对强度差异。
段2 聚合：score_from_map(S)（契约 §12.3，v1.3：连通域过滤 + 面积相对归一）。

v1.3 透明度修订（2026-09-11，代码评审处置）：
- 线索异常不再静默：失败线索被记录，返回 status="degraded" 并把 message 透传
  （契约 §7.2 降级透明不藏）；
- 失败线索的权重按剩余权重重新归一，分数不被静默稀释；
- 线索输出统一 resize（2D/3D 都处理），消除形状不匹配导致的整内核失败风险。

2026-09-17 改动（方案 D）：**归一口径从「绝对幅值」改为「局部异常」**
- 段 1 由「各线索 ÷255 保强度」改为 `_local_anomaly()`：鲁棒局部 z 分数
  (x - 局部中值) / max(局部 MAD, floor)，再归一化到 [0,1]。
- 动因（实测）：edge / ELA / ghost 的绝对响应随图像纹理复杂度增长
  （自然纹理 0.07–0.17 vs 篡改线索 0.005–0.03，差 10–100 倍），
  加权后高纹理图（文字排版 / 树叶 / 布料）全线爆表：C 组样本 0 → 94.1、自然纹理 0 → 84.2。
- 效果（Columbia 60+60，同门限口径）：准确率 85.8% → 89.2%，检出 73.3% → 80.0%，误报 1.7% 持平；
  同时高纹理假阳性归零（C 组 94.1 → 0.0），edge 得以重新参与打分（标定权重 0.05）。
- 连带结论：ELA/ghost 的 JPEG 量化表门控**不再必要**（纹理漂移已被归一化消除），默认关闭；
  单独启用门控会把引擎关掉（检出 8.3%），见 `GATE_JPEG_HISTORY_CLUES`。
- 段 2 聚合公式未动，仍为 `score_from_map`（契约 §12.3）。

历史（保留备查）：
- D12（2026-09-16）「edge 退出打分 + k_log 600→900」：那是**绝对幅值口径下**的补救 ——
  当时无手段区分「纹理」与「篡改」，只能把 edge 权重置 0；本次局部异常口径从根上解决了该问题，
  故 edge 恢复参与（权重 0.05，非历史值 0.20）。
- v1.3 透明度修订（2026-09-11）：线索失败不静默（status=degraded + message 透传）。

"""
from __future__ import annotations

from .analyze_edge import analyze_edge
from .analyze_ela import analyze_ela
from .analyze_ghost import analyze_ghost
from .analyze_noise import analyze_noise
from ..utils import score_from_map

import cv2
import numpy as np

# 四线索打分权重（2026-09-17 于「局部异常」口径下重标定，见 _local_anomaly）
# ela/noise/ghost 维持原比例，edge 恢复参与但权重大幅下调：
#   edge 在异常口径下的标定权重是 0.05（不是历史上的 0.20）。
#   0.20 是按「绝对幅值」刻度定出来的，那个刻度下 edge 会把所有高纹理图拉满（实测 C 组 94.1）；
#   改用局部异常后 edge 不再随纹理漂移，0.05 既能用又不过界（C 组 0.0、Columbia 误报 3.3%）。
# 实测（Columbia 60+60）：edge=0 → 89.2%/检出 80.0%/误报 1.7%；edge=0.05 → 88.3%/80.0%/3.3%。
_W_BASE = {"ela": 0.35, "noise": 0.30, "ghost": 0.30, "edge": 0.05}

# 依赖 JPEG 重压缩历史的线索名（ELA / JPEG-ghost）。
# 机制上这两条靠「重压一次看误差异常」，无压缩历史的图（PNG / 未压缩 TIFF）上只能测到纹理。
# 门控开关：True = 无 JPEG 量化表时把这两条排除出打分。
# 2026-09-17 实测结论：**默认关闭（False）**。改用「局部异常」口径后，
# 纹理漂移已被归一化消除，门控不再必要且有害 ——
#   门控开（PNG 只剩 noise+edge）：Columbia 检出 8.3%（edge=0）/ 53.3%（edge=0.05），C 组 60.3；
#   门控关（四条全参与）：Columbia 89.2%（edge=0）/ 88.3%（edge=0.05），C 组 0.0。
# 保留代码与 jpeg_history 字段供排查与后续再评估。
GATE_JPEG_HISTORY_CLUES = False
_JPEG_HISTORY_CLUES = ("ela", "ghost")

# 局部异常映射参数（_local_anomaly）：窗 61、z_ref 2.0、MAD 下限 0.02
# 标定数据：6 张门限样本 + Columbia 60+60（见 docs 记录）
_ANOM_WIN = 61
_ANOM_Z_REF = 2.0
_ANOM_FLOOR = 0.02

# 动态范围压缩系数：改用「局部异常」口径后不再需要（异常图本身已在 [0,1]），保留常量仅为兼容旧引用
_K_LOG = 900.0

# 传统通道判读门限（2026-09-17 于「局部异常」口径下标定）
# 实测（Columbia 全量 363 张）：拼接组中位 41.8、真实组中位 0.0（99 分位 62.4）。
# 门限在 1–35 区间内指标完全一致（准确率 79.1% / 检出 73.9% / 误报 15.8%），取平台中部 20。
TRAD_TAMPER_THRESHOLD = 20.0


def has_jpeg_quantization(image_path: str) -> bool:
    """图内是否存在 JPEG 量化表（即是否经过 JPEG 编码）。

    判据：PIL 打开后 `im.quantization` 非空，且容器格式为 JPEG/MPO。
    读不了或判断不了时返回 True —— 保持「线索照常参与」的原行为，避免静默关线索。
    """
    try:
        from PIL import Image as _Image

        with _Image.open(image_path) as im:
            q = getattr(im, "quantization", None)
            return bool(q) and im.format in ("JPEG", "MPO")
    except Exception:
        return True


def _local_anomaly(m: np.ndarray, win: int = _ANOM_WIN, z_ref: float = _ANOM_Z_REF,
                   floor: float = _ANOM_FLOOR) -> np.ndarray:
    """把线索图从「绝对幅值」转成「相对局部背景的异常」，输出 [0, 1]。

    动机（2026-09-17）：edge / ELA / ghost 的绝对响应随图像纹理复杂度增长
    （自然纹理 0.07–0.17 vs 篡改线索 0.005–0.03，差 10–100 倍），
    直接加权会让高纹理图（文字排版、树叶、布料）全线爆表 —— 这是历史假阳性的根因。

    做法：鲁棒局部 z 分数
        med = 局部中值(x)
        mad = 局部中值(|x - med|)          ← 鲁棒尺度，抗局部突变污染
        z   = (x - med) / max(mad, floor)  ← floor 防止平坦区 mad≈0 时比值爆表
        out = clip(z / z_ref, 0, 1)

    效果：均匀纹理（各处与本邻域一致）→ ≈0；局部突变（重压缩残留、拼接边界）→ 显著为正。
    """
    h, w = m.shape
    k = max(3, min(win, (min(h, w) // 8) | 1))
    if k % 2 == 0:
        k += 1
    u8 = np.clip(m * 255.0, 0, 255).astype(np.uint8)
    med = cv2.medianBlur(u8, k).astype(np.float32) / 255.0
    dev = np.abs(m - med)
    dev_u8 = np.clip(dev * 255.0, 0, 255).astype(np.uint8)
    mad = cv2.medianBlur(dev_u8, k).astype(np.float32) / 255.0
    z = (m - med) / np.maximum(mad, floor)
    return np.clip(z / z_ref, 0.0, 1.0).astype(np.float32)




def _run_or_zero(fn, name: str, image_path: str, ref_shape, failed: list) -> np.ndarray:
    """执行线索函数；失败时记录线索名并返回同尺寸零图（调用方需透传 degraded）。"""
    try:
        out = np.asarray(fn(image_path), dtype=np.float32)
        if out.ndim == 3:
            out = out.max(axis=2)  # 3 通道 → 取最大响应，避免融合时形状不匹配
        if out.shape != tuple(ref_shape):
            out = cv2.resize(out, (ref_shape[1], ref_shape[0]))
        return np.clip(out, 0.0, 1.0).astype(np.float32)
    except Exception as exc:  # 记录并降级，不静默
        failed.append(f"{name}({type(exc).__name__})")
        return np.zeros(tuple(ref_shape), dtype=np.float32)


def _normalize_weights(failed: list, excluded: tuple = ()) -> dict:
    """失败/被排除线索剔除后按剩余权重归一（纯函数，供 run_traditional 与单测直调）。

    failed 元素形如 "noise(ValueError)"，取 "(" 前的线索名剔除（线索执行失败）。
    excluded 是**主动排除**的线索名（如无 JPEG 量化表时的 ela/ghost，语义不同于失败）。
    全部剔除时返回空字典（调用方需兜底）。
    """
    weights = dict(_W_BASE)
    for f in failed:
        weights.pop(f.split("(")[0], None)
    for name in excluded:
        weights.pop(name, None)
    total = sum(weights.values()) or 1.0
    return {k: v / total for k, v in weights.items()}


def _count_regions(mask_bin: np.ndarray) -> int:
    """统计可疑连通域数量（面积 ≥ 图面积 0.05% 的才算）。"""
    if mask_bin.sum() == 0:
        return 0
    count, _labels, stats, _ = cv2.connectedComponentsWithStats(mask_bin, 8)
    min_area = max(16, int(mask_bin.size * 0.0005))
    return sum(1 for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] >= min_area)


def run_traditional(image_path: str) -> dict:
    """汇总四线索，输出供内核包装与融合层消费（契约 §5）。

    段 1 · 归一化：四条线索各自 ÷255 clip 到 [0,1]（保强度）。
    融合：S = Σ w_i · clue_i（权重见 _W_BASE；线索失败时按剩余权重重新归一）
    段 2 · 唯一聚合：score_from_map(S)（契约 §12.3）。

    返回：
        {"heatmap", "maps", "score", "regions", "status", "message",
         "jpeg_history", "excluded_clues", "weights", "threshold", "clue_contrib"}
        status ∈ {"ok", "degraded"}；degraded 时 message 说明失败线索。
        - jpeg_history：图内是否检测到 JPEG 量化表
        - excluded_clues：因无 JPEG 量化表而被排除打分的线索（线索图仍在 maps 中输出）
        - weights：本次实际用于聚合的权重（已归一）
        - threshold：本通道的判读门限（score ≥ threshold 视为可疑篡改）
        - clue_contrib：各线索相对贡献百分比（权重 x 局部异常均值，降序）。
          **可序列化**，供「篡改手法说明」使用；线索图本身不参与序列化。
    """
    ela = analyze_ela(image_path)  # 基准：ELA 必成功（失败直接抛出，由 provider 兜底）
    h, w = ela.shape

    failed: list = []
    maps_raw = {
        "ela": ela,
        "noise": _run_or_zero(analyze_noise, "noise", image_path, (h, w), failed),
        "ghost": _run_or_zero(analyze_ghost, "ghost", image_path, (h, w), failed),
        "edge": _run_or_zero(analyze_edge, "edge", image_path, (h, w), failed),
    }

    # 条件线索（默认关闭，见 GATE_JPEG_HISTORY_CLUES 注释）：无 JPEG 量化表时排除 ELA/ghost
    jpeg_history = has_jpeg_quantization(image_path)
    excluded = () if (jpeg_history or not GATE_JPEG_HISTORY_CLUES) else _JPEG_HISTORY_CLUES

    # 权重：失败线索 + 被排除线索剔除后按剩余权重归一（分数不被静默稀释）
    weights = _normalize_weights(failed, excluded)

    # 段 1 · 归一化（2026-09-17 改为「局部异常」口径）：
    # 每条线索先转成相对其局部背景的鲁棒 z 分数，消除纹理复杂度带来的幅值漂移，
    # 使不同线索可以同刻度加权（旧口径为绝对幅值 ÷255，已弃用）。
    # 2026-09-28：局部异常图只算一次并缓存，供下方加权与线索贡献摘要共用（避免重复计算）。
    anom = {k: _local_anomaly(maps_raw[k]) for k in weights}
    raw = np.zeros((h, w), dtype=np.float32)
    for k, wt in weights.items():
        raw += anom[k] * wt

    # 线索相对贡献（权重 x 局部异常均值，归一化为百分比）。
    # 供「篡改手法说明」（forensics/method_note.py）使用：只出可序列化的百分比，
    # 不出线索图本身（线索图是 numpy 数组，不进 JSON，也不进缓存）。
    contrib = {k: float((anom[k] * wt).mean()) for k, wt in weights.items()}
    total_c = sum(contrib.values())
    clue_contrib = ({k: round(v / total_c * 100.0, 1)
                     for k, v in sorted(contrib.items(), key=lambda kv: -kv[1])}
                    if total_c > 1e-12 else {})

    # 旧口径的动态范围压缩（log(1+k·x)）已不需要：异常图本身已在 [0,1] 且刻度可比
    heatmap = np.clip(raw, 0.0, 1.0).astype(np.float32)
    regions = _count_regions((heatmap > 0.5).astype(np.uint8))

    # 段 2 · 唯一聚合（契约 §12.3，v1.3）
    score = score_from_map(heatmap)

    status = "degraded" if failed else "ok"
    parts = ["传统取证线索分析完成（ELA/噪声/JPEG-ghost/边缘）"]
    if excluded:
        parts.append(
            f"图内未检测到 JPEG 量化表，{'/'.join(excluded)} 不参与打分"
            "（这两条只在存在压缩历史时有判别力），已按剩余线索重新归一"
        )
    if failed:
        parts.append(f"部分线索失败（{', '.join(failed)}），已降级：剩余线索权重按比例重分配")
    message = "；".join(parts)

    return {"heatmap": heatmap, "maps": maps_raw, "score": score, "regions": regions,
            "status": status, "message": message,
            "jpeg_history": jpeg_history, "excluded_clues": list(excluded),
            "weights": weights, "threshold": TRAD_TAMPER_THRESHOLD,
            "clue_contrib": clue_contrib}
