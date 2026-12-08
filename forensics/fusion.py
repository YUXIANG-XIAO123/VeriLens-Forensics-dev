"""融合决策层（契约 v1 §6；Issue #6）。

职责：把「深度内核结果」（契约 §2 统一 schema）与「传统线索结果」（契约 §5）
按契约规则合成**最终结论**：合成分 + 风险分档 + 一句中文结论。

## 边界（重要，避免与 §12 冲突）
本模块**不做** heatmap/mask → score 的聚合。那是契约 §12「段 2 · 唯一聚合」的职责，
由各 provider 调用 `forensics/utils/scoring.py::score_from_map` 完成（全系统唯一）。
融合层只消费两路**已聚合好的 0-100 分数**，按 §6 做加权与冲突裁决，
**禁止在此另立聚合公式**（§12.1 原则：归一化段各 provider 自由，聚合段全系统唯一）。

## 规则（契约 §6 + D13 域门控）
1. `kernel.status == "ok"` 且 `score` 非 None：
   - **默认（`domain_gate=False`）**：`final = round(0.7 · kernel.score + 0.3 · trad.score)`
   - **按域门控（`domain_gate=True`，D13 方案 A）**：`final = round(0.7 · kernel.score)`
     —— 显式选定内核时由该域主模型主导；传统通道降为辅助证据，
     不再同权参与 `final`，但仍参与①冲突检测与提示 ②detail 展示 ③类型对齐。
     ★ 0.7 尺度不变、判据线（≤15 / 单张≤25 / ≥45）与分档线（12/25/45/70）不变。
   - 同向性检查：`kernel.score < 15` 而 `trad.score >= 40` → `final = trad.score`，
     并置 `evidence_conflict=True`（"深度未见异常但传统线索强烈，需人工复核"）
     ★ 2026-10-28（Issue #159 裁定）：域门控下**仍保留**同向性覆盖，但只对
       `CONFLICT_OVERRIDE_KERNELS`（当前仅 `ui_unet`）生效；其他内核维持
       「门控下不覆盖」。依据：ui_unet 对小于一个网格块的真实小改动零响应，
       若同时禁用同向性保护，该域真实改图检出恒为 0。
2. 否则（degraded / failed）：`final = trad.score`，`mode="traditional_fallback"`
   —— 深度 `status="degraded"` 亦走本规则（§6 仅 `ok` 参与加权）；
      传统 `status="degraded"`（部分线索失败）仍视为可用（§5）。

风险分档（§6）：`<=12 低 / <=25 轻度 / <=45 中 / <=70 高 / >70 严重`。

> 📌 分档口径裁定（Owner · 2026-09-15 · Issue #6）：**按 §6 五档执行**。
> §12.7.1 在 v1.3 刻度下另给的**临时四档**（0 未发现异常 / 0<s<45 待标定 / 45-70 中高 / >70 高）
> 属「待阶段 B 标定」的临时口径，**本实现不采用**；后续若改口径，只改 `_BANDS` 与对应测试。
> 实际所用口径同时写入返回值的 `detail.band_scheme`，便于上层与评测区分。

## `source` 字段（契约 §13）
融合层即编排层，负责 `source` 的最终取值：
- 深度通道成功（mode="deep"）→ 透传 provider 的 `"live"` / `"cached"`（§13.2）
- 走降级通道（mode="traditional_fallback"）→ `"fallback"`（§13.3 只允许编排层设置）
- 两路皆不可用 → `None` + `status="failed"`（§13.4）

## `status` 字段
§6 的返回结构未含 status，但 §13.4 以「`source=None` 与 `status="failed"` 同时出现」描述失败态，
故此处显式返回：`ok` / `degraded`（仅深度单通道出分）/ `failed`。

权重 `0.7 / 0.3` 为**未标定起点**（§11.1）：W5 前需用双集分布校准，阶段 B 标定后回写契约。

## 判读参数可覆盖（专业模式，2026-12）
`fuse()` 的三个模块常量（`W_DEEP` / `CONFLICT_DEEP_MAX` / `CONFLICT_TRAD_MIN`）改为
**带默认值的关键字参数**，默认值与常量完全一致 —— 不传参时行为与改动前逐字节相同。
调用方（`app/services/analysis.py`）负责取值钳制；本层只按传入值计算，
并在返回值的 `params_used` / `params_nondefault` 里如实记录本次生效的参数，
供结果页与 PDF 报告对「非默认参数」留痕（专业模式可追溯）。
"""
from __future__ import annotations

from typing import Any, Optional

# 融合权重（契约 §6；未标定起点，见 §11.1）
# 【D13 域门控】启用时传统权重不参与 final，仅深度取 W_DEEP ——
#   两者共用同一 0.7 尺度，故不改判据线与分档线（#138 硬约束①）。
# 2026-09-17：一度改为 1.0 / 0.0（传统权重归零，用于单独考察深度通道），
# 现已**恢复契约原值 0.7 / 0.3**。恢复依据：传统引擎完成「局部异常」口径改造后
# （见 forensics/traditional/__init__.py 方案 D），其分档已具备可用判别力，可重新承担佐证角色。
W_DEEP = 0.7
W_TRAD = 0.3

# 「证据冲突」时传统是否覆盖深度结论（契约 §6 原有行为）。
# TRUE = 恢复契约行为：深度 <15 而传统 >=40 → 以传统分为最终分，并置 evidence_conflict。
TRAD_OVERRIDE_ON_CONFLICT = True

# D13 域门控下仍允许「同向性覆盖」的内核白名单（Issue #159 实测裁定，2026-10-28）。
# 背景：域门控原本用 `not domain_gate` 把 §6 的同向性保护整条禁用，导致
#   ui_unet 深度分恒为 0（真实小改动，聚合粒度已被 #180 排除）时，
#   传统通道 45~53 的明确响应被丢弃，final 恒 0 —— #159 实测 12 对真实 PS 改价样本为 0/12。
# 实测数据（判据 45）：
#   仅放宽 ui_unet：真实改图有效检出 0/12 → 11/12（另有 1 张原图自带假阳性）；
#   STFD 120：22/120 → 81/120（作者口径）· 69/120（Owner 复跑，见契约 §6 复核记录）；
#   #109 负样本 60 张假阳性不变（4/60，均为深度自身误报）；
#   对照组「只重压缩不改像素」最高 39.8，未过线 —— 证明传统响应来自改动而非重压缩。
# 其他内核（open_vmunet / doc_unet 等）行为不变，避免动到自然照片域（D12 教训）。
CONFLICT_OVERRIDE_KERNELS = frozenset({"ui_unet"})

# 同向性（证据冲突）判据（契约 §6）
CONFLICT_DEEP_MAX = 15.0   # 深度分低于此值 = 「深度未见异常」
CONFLICT_TRAD_MIN = 40.0   # 传统分高于此值 = 「传统线索强烈」

# 风险分档（契约 §6）：(上限含端点, 档位名, 档位短语, 中文一句话结论)
# 结论句用「不太可能 / 比较可能 / 很可能」三档陈述，不用防御性措辞（2026-11-19 Owner）。
# 任何检测都到不了百分之百，措辞按可能性给，不写成「已认定」也不加一堆免责。
# 结论句按分数档位直述，不用「可能 / 疑似」堆叠（2026-11-19 Owner）。
# advice 是给使用者的下一步建议，与结论分开渲染。
_BANDS: tuple[tuple[float, str, str, str], ...] = (
    (12.0, "低", "低风险", "未发现篡改痕迹。"),
    (25.0, "轻度", "轻度风险", "存在轻微改动迹象。"),
    (45.0, "中", "中风险", "存在局部改动。"),
    (70.0, "高", "高风险", "存在明显改动。"),
    (float("inf"), "严重", "严重风险", "存在大范围改动。"),
)

_ADVICE: dict[str, str] = {
    "低": "这张图可直接使用。",
    "轻度": "建议对照原图确认。",
    "中": "建议人工复核。",
    "高": "建议不作为直接凭证。",
    "严重": "不宜作为凭证，建议人工复核。",
}

# 证据冲突结论（契约 §6 原文措辞，不自创）
CONFLICT_CONCLUSION = "需要人工复核。"
FAILED_CONCLUSION = "分析失败：深度与传统通道均不可用，无可用结论。"

# type 枚举（契约 §2 / §11.2）
#   2026-09-28：对齐 STFD 五类（Q3）。新增 insertion / replacement；
#   recompress 无对应数据集，保留仅为兼容既有实现。
TYPE_ENUM = ("copy_move", "splice", "inpaint", "insertion", "replacement", "recompress")

_KERNEL_USABLE_STATUS = ("ok",)                 # §6 规则 1：仅 status="ok" 走加权
_TRAD_USABLE_STATUS = ("ok", "degraded")        # §5：传统 degraded（部分线索失败）仍可用
_VALID_SOURCES = ("live", "cached")


def risk_band(score: float) -> dict:
    """按契约 §6 把 0-100 分映射为 {risk_level, risk_text, conclusion}。

    档位：<=12 低 / <=25 轻度 / <=45 中 / <=70 高 / >70 严重。
    """
    s = float(score)
    for upper, level, text, conclusion in _BANDS:
        if s <= upper:
            return {"risk_level": level, "risk_text": text, "conclusion": conclusion,
                    "advice": _ADVICE[level]}
    raise AssertionError("unreachable: 末档上界为 +inf")  # pragma: no cover


def _score_of(result: Any, allowed_status: tuple[str, ...]) -> Optional[float]:
    """取「可用分数」：status 在允许集合内且 score 非 None，否则视为不可用。

    深度通道只接受 `status="ok"`（§6 规则 1；degraded 走规则 2 回退传统）；
    传统通道接受 `ok` / `degraded`（§5 部分线索失败仍出分）。
    兼容契约 §5 的 traditional 原始 dict 与 §2 schema dict。
    """
    if not isinstance(result, dict):
        return None
    if result.get("status") not in allowed_status:
        return None
    score = result.get("score")
    if score is None:
        return None
    try:
        return float(score)
    except (TypeError, ValueError):
        return None


def _valid_type(value: Any) -> Optional[str]:
    """type_hint 是否为契约枚举内的有效取值（"unknown" / None / 非法值 → 视为未知）。"""
    return value if isinstance(value, str) and value in TYPE_ENUM else None


def _deep_source(kernel: dict, notes: list) -> str:
    """深度通道成功时确定最终 source：透传 provider 的 live/cached（§13.2）。"""
    src = kernel.get("source")
    if src in _VALID_SOURCES:
        return src
    if src is None:
        notes.append("深度 provider 未提供 source，融合层按「本次实跑」记为 live（契约 §13.2）")
    else:
        notes.append(f"深度 provider 返回非法 source={src!r}，已按契约 §13 记为 live")
    return "live"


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


def _as_param(value: Any, default: float) -> tuple[float, bool]:
    """把判读参数转成有限浮点；非法输入回落默认值（本层不抛异常）。

    返回 `(值, 是否可直接使用)` —— 第二个值供调用方决定是否写一条 note。
    正常调用路径下编排层已钳制过，这里只是「永不出错」的兜底。
    """
    try:
        got = float(value)
    except (TypeError, ValueError):
        return float(default), False
    if got != got or got in (float("inf"), float("-inf")):  # NaN / ±inf
        return float(default), False
    return got, True


def _nondefault_params(w_deep: float, conflict_deep_max: float,
                       conflict_trad_min: float) -> bool:
    """本次判读参数是否偏离模块默认值（专业模式留痕用）。

    与模块常量逐项比较（浮点容差 1e-9，避免 0.7 与 1-0.3 之类的表示误差误判）。
    """
    pairs = (
        (w_deep, W_DEEP),
        (conflict_deep_max, CONFLICT_DEEP_MAX),
        (conflict_trad_min, CONFLICT_TRAD_MIN),
    )
    return any(abs(float(got) - float(default)) > 1e-9 for got, default in pairs)


def fuse(kernel: dict, trad: dict, *, domain_gate: bool = False,
         w_deep: float = W_DEEP,
         conflict_deep_max: float = CONFLICT_DEEP_MAX,
         conflict_trad_min: float = CONFLICT_TRAD_MIN) -> dict:
    """融合深度内核结果与传统线索结果，输出最终结论（契约 §6 + D13）。

    参数：
        kernel: 契约 §2 统一 schema dict（provider analyze 的返回）
        trad:   契约 §5 traditional 结果 dict（run_traditional 的返回；亦兼容 §2 schema）
        domain_gate: D13 方案 A「按域门控」开关（默认 False = 契约 §6 原行为）
            True  → 显式选定内核时，由该域主模型主导 final：
                    `final = round(0.7 · kernel.score)`，传统不参与加权；
                    传统仍用于冲突提示 / detail 展示 / 类型对齐。
            False → `final = round(0.7 · kernel.score + 0.3 · trad.score)`（不变）
            ★ 两条路径共用同一 0.7 尺度 —— 判据线、分档线、演示口径 70 分均不变。
        w_deep: 深度通道权重（默认 W_DEEP = 0.7）。专业模式可调，取值范围由编排层钳制；
            传统权重恒为 `1 - w_deep`（四舍五入到 3 位），故 `w_deep=0.7 → 0.3` 与契约一致。
        conflict_deep_max: 「深度未见异常」上界（默认 15.0），`深度分 < 本值` 才可能构成冲突。
        conflict_trad_min: 「传统线索强烈」下界（默认 40.0），`传统分 >= 本值` 才可能构成冲突。

    返回：
        {
          "score": float | None,          # 最终 0-100 分（失败为 None）
          "status": "ok" | "degraded" | "failed",
          "risk_level": "低|轻度|中|高|严重|未知",
          "risk_text": str,               # 档位短语
          "evidence_conflict": bool,      # 深度与传统结论冲突（§6 同向性检查）
          "mode": "deep" | "traditional_fallback" | "none",
          "source": "live" | "cached" | "fallback" | None,   # 契约 §13
          "final_channel": "deep" | "fused" | "traditional" | None,  # 最终分取自哪条通道
          "conclusion": str,              # 可直接展示的中文一句话结论
          "type": {"type": str, "confidence": float | None, "sources": [引擎列表]},  # §11.2
          "detail": {...},                # 两路原始输出 + 权重 + 档位口径 + 说明
          "params_used": {"w_deep": float, "conflict_deep_max": float,
                          "conflict_trad_min": float},   # 本次实际生效的判读参数
          "params_nondefault": bool,      # 上述参数是否偏离模块默认值（专业模式留痕）
        }

    本函数不抛异常：两路都不可用时返回 failed + 中文结论（契约 §7.2 系统永远有输出）。

    ★ 默认参数下（不传后三个关键字参数），返回值除新增的 `params_used` /
      `params_nondefault` 两个键外，其余字段与改动前逐字节一致。
    """
    k: dict = kernel if isinstance(kernel, dict) else {}
    t: dict = trad if isinstance(trad, dict) else {}
    notes: list[str] = []

    # 判读参数兜底：非法值回落默认（编排层已钳制，这里只保证本函数不抛异常）
    w_deep, w_ok = _as_param(w_deep, W_DEEP)
    conflict_deep_max, cdm_ok = _as_param(conflict_deep_max, CONFLICT_DEEP_MAX)
    conflict_trad_min, ctm_ok = _as_param(conflict_trad_min, CONFLICT_TRAD_MIN)
    for _ok, _name, _val in ((w_ok, "w_deep", w_deep),
                             (cdm_ok, "conflict_deep_max", conflict_deep_max),
                             (ctm_ok, "conflict_trad_min", conflict_trad_min)):
        if not _ok:
            notes.append(f"判读参数 {_name} 不是有效数字，已回落默认值 {_val:g}")
    # 传统权重由深度权重推导（契约 §6 两权重之和为 1），不单独开放参数，
    # 避免出现 w_deep + w_trad != 1 的不自洽输入；四舍五入到 3 位保证 0.7 → 0.3。
    w_trad: float = round(1.0 - w_deep, 3)

    k_score = _score_of(k, _KERNEL_USABLE_STATUS)
    t_score = _score_of(t, _TRAD_USABLE_STATUS)

    if k_score is not None and t_score is not None:
        # 路径 1：深度可用 → §6 加权 + 同向性检查
        mode = "deep"
        status = "ok"
        source = _deep_source(k, notes)
        final_channel = "deep"
        evidence_conflict = k_score < conflict_deep_max and t_score >= conflict_trad_min
        override_allowed = (not domain_gate) or (k.get("provider") in CONFLICT_OVERRIDE_KERNELS)
        if evidence_conflict and TRAD_OVERRIDE_ON_CONFLICT and override_allowed:
            final = t_score
            final_channel = "traditional"
            notes.append(
                f"证据冲突：深度分 {k_score:g} < {conflict_deep_max:g} 而传统分 {t_score:g} "
                f">= {conflict_trad_min:g}，按契约 §6 以传统为准"
                + ("（域门控下仍保留同向性保护，见 §6 / #159 裁定）"
                   if domain_gate else "")
            )
        elif domain_gate:
            # D13 方案 A：主模型主导 —— 只取深度分 × 0.7（尺度不变）
            final = round(w_deep * k_score)
            notes.append(
                "域门控（D13 方案 A）：显式选定内核，final 由该域主模型主导 "
                f"= round({w_deep:g} × {k_score:g}) = {final}；传统分 {t_score:g} 作为辅助证据，"
                "不参与加权（判据线与分档线不变）"
            )
            if evidence_conflict:
                notes.append(
                    f"证据冲突：深度分 {k_score:g} < {conflict_deep_max:g} 而传统分 {t_score:g} "
                    f">= {conflict_trad_min:g}；该内核不在同向性覆盖白名单内，域门控下不覆盖 final，"
                    "但按 D13 展示层要求标「证据冲突 + 建议人工复核」"
                )
        else:
            final = round(w_deep * k_score + w_trad * t_score)
            final_channel = "fused"
            if evidence_conflict:
                notes.append(
                    f"证据冲突：深度分 {k_score:g} < {conflict_deep_max:g} 而传统分 {t_score:g} "
                    f">= {conflict_trad_min:g}；传统权重为 {w_trad:g}，最终分仍按深度出，"
                    "冲突仅作人工复核提示"
                )
    elif t_score is not None:
        # 路径 2：深度 degraded/failed → 传统回退（§6 规则 2；source=fallback 见 §13.3）
        mode = "traditional_fallback"
        status = "ok"
        source = "fallback"
        final_channel = "traditional"
        evidence_conflict = False
        final = t_score
        notes.append(
            f"深度通道不可用（status={k.get('status')!r}），已按契约 §6 规则 2 回退传统线索"
        )
    elif k_score is not None:
        # 路径 3：传统不可用、深度可用（传统应始终可用，此处为防御式兜底，§7.2）
        mode = "deep"
        status = "degraded"
        source = _deep_source(k, notes)
        final_channel = "deep"
        evidence_conflict = False
        final = k_score
        notes.append(
            f"传统通道不可用（status={t.get('status')!r}），仅以深度结果出分（降级透明，契约 §7.2）"
        )
    else:
        # 路径 4：两路皆不可用 → 无可用结果（§13.4：source=None 与 status="failed" 同时出现）
        mode = "none"
        status = "failed"
        source = None
        final_channel = None
        evidence_conflict = False
        final = None
        notes.append("深度与传统通道均不可用，无可用结论")

    if final is None:
        band = {"risk_level": "未知", "risk_text": "未知", "conclusion": FAILED_CONCLUSION}
    else:
        band = risk_band(final)
        # 2026-11-19 Owner：结论句只由分数档位决定；通道冲突不再替换成技术描述句，
        # 冲突事实仍通过 evidence_conflict 与详情里的提示体现。

    return {
        "score": final,
        "status": status,
        "risk_level": band["risk_level"],
        "risk_text": band["risk_text"],
        "evidence_conflict": evidence_conflict,
        "mode": mode,
        "source": source,
        # 最终分实际取自哪条通道（2026-10-30，Q4 证据解读所需）：
        #   "traditional" = 同向性覆盖生效或传统回退 → final 就是传统分
        #   "fused"       = 无门控时双通道加权（0.7 深度 + 0.3 传统）
        #   "deep"        = 门控下由深度主导（含「有冲突但内核不在覆盖白名单」的情形）
        #   None          = 两路皆不可用
        # ★ 不能由 evidence_conflict 反推来源：门控下非白名单内核冲突时，final 仍按深度出。
        "final_channel": final_channel,
        "conclusion": band["conclusion"],
        "advice": band.get("advice") or "",  # 档位对应的下一步建议（2026-11-19）
        "type": _type_segment(k, t, notes),
        "detail": {
            "kernel": {
                "provider": k.get("provider"),
                "status": k.get("status"),
                "score": k_score,
                "score_raw": k.get("score"),
                "source": k.get("source"),
                "message": k.get("message"),
            },
            "traditional": {
                "status": t.get("status"),
                "score": t_score,
                "score_raw": t.get("score"),
                "regions": t.get("regions"),
                "message": t.get("message"),
            },
            "weights": {"deep": w_deep, "traditional": w_trad},
            "domain_gate": {
                "enabled": bool(domain_gate),
                "scheme": "D13 方案 A（按域门控）" if domain_gate else "契约 §6（双通道加权）",
                "note": ("final = 0.7 × 深度分；传统不参与加权，仅作辅助证据"
                         if domain_gate else "final = 0.7 × 深度分 + 0.3 × 传统分"),
            },
            "band_scheme": "契约 §6（<=12 低 / <=25 轻度 / <=45 中 / <=70 高 / >70 严重）",
            "notes": notes,
        },
        # 本次实际生效的判读参数 + 是否偏离默认（专业模式：结果页与 PDF 报告据此留痕）。
        # ★ 编排层可在此基础上追加 deep_timeout（见 app/services/analysis.py）。
        "params_used": {
            "w_deep": w_deep,
            "conflict_deep_max": conflict_deep_max,
            "conflict_trad_min": conflict_trad_min,
        },
        "params_nondefault": _nondefault_params(w_deep, conflict_deep_max, conflict_trad_min),
    }
