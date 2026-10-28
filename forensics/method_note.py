"""Q3 篡改手法说明（**描述性**，不是判别性）。

与 `forensics/type_classifier.py` 的分工（重要，勿混用）
------------------------------------------------------
    type_classifier  判别式：输出互斥的五类标签 + 置信度，受「内核分门槛 + 逐类门槛」
                     双重约束。线上条件跑分 0.206（五类随机基线 0.200），
                     故 `OPEN_TYPES` 当前为空，运行时一律返回 unknown。
    method_note      描述式：把本次**已有的检测证据**如实组织成一段笼统的倾向性说明。
                     下互斥标签、不给准确率、不出置信度数字。

为什么是「描述」而不是「判别」（2026-09-28 实测依据）
----------------------------------------------------
1) 五类**在定位精确时是可分的**。STFD 全量 3932 张，按文件名 SHA1 取模 30% 划分，
   以官方真值掩膜裁剪 160x160（RGB + 掩膜四通道），12 轮训练后测试准确率 **0.848**
   （随机 0.200 / 多数类 0.270）。分类别精确率：
       inpaint 0.977(304) / copy_move 0.846(219) / insertion 0.821(203)
       splice 0.804(237) / replacement 0.736(165)
2) 线上条件**不可分**，原因是定位粒度而非特征乏力。同一套特征改用内核预测产物后
   掉到 0.206。定位质量实测（STFD 全量 3932 张 vs `outputs/masks` 块掩膜）：
       报出率 28.9%（1135/3932）
       报出的掩膜覆盖图面 P90 = 24%（均值 6.7%），而真值篡改区面积中位仅 0.407%
       面积比（预测/真值）中位 0.0000；IoU 中位 0.0000；IoU > 0.5 占比 0
   即 **4x4 网格块掩膜比真实篡改区大约两个数量级**，掩膜几何反映的是「网格」
   而不是「篡改」。所以掩膜的面积/形状不可用于描述篡改区。
3) 但「信号在哪个方位、命中几块、是否连片、哪条线索主导、有无压缩历史」
   这些证据本身是可靠的 —— 足以支撑一段笼统的倾向性描述。

三条自我约束（改本模块前先读）
------------------------------
  R1 可回溯：`evidence` / `limits` 里每一条都能指回具体字段，不得出现无来源的断言。
  R2 不越界：**不得**用块掩膜的面积或形状去描述篡改区的大小与形状；
             方位只能给粗粒度（4x4 网格）结果并显式标注粒度。
  R3 不承诺：不输出准确率、不输出置信度数字、不认定具体编辑工具或操作步骤。

调用时机
--------
编排层 `app/services/analysis.py::run_analysis()` 在 `fuse()` 之后、序列化之前调用一次，
结果挂在 `final["method_note"]`，报告页与 PDF 共用同一份文本。
"""
from __future__ import annotations

from typing import Any

# 线索名 → 中文名（供说明文本使用）
_CLUE_CN = {
    "ela": "ELA 重存误差",
    "noise": "噪声一致性",
    "ghost": "JPEG-ghost",
    "edge": "边缘梯度",
}

# 主导线索 → 与之相符的解读（只在与该线索确实主导时输出，且措辞为「与…相符」）
_CLUE_HINT = {
    "noise": "该区域的噪声特征与周边不一致，与「区域内容并非原图自有、而是自别处引入」相符",
    "ela": "该区域的压缩误差与周边不一致，与「该区域被单独处理或重存过」相符",
    "ghost": "存在二次压缩残留，与「图像经过再次保存或拼接后统一编码」相符",
    "edge": "异常集中在结构边缘，与「存在接缝或边缘断裂」相符",
}

# 固定免责句（不放任何数字，不指向具体工具/步骤）
_CAVEAT = (
    "以上为基于本次检测证据的倾向性描述，用于辅助人工复核；"
    "不代表对具体编辑工具、操作步骤或操作顺序的认定。"
)

# 定位粒度声明（R2）：分两种，只有网格块聚合的内核才能说「命中块数」。
_GRANULARITY_LIMIT_GRID = (
    "定位粒度为深度内核的网格块级：实测块掩膜覆盖图面可达 16%~72%，"
    "而真值篡改区常在 1% 以下（IoU 中位 0.000）。因此本说明只使用「方位」与「命中块数」，"
    "不使用掩膜的面积或形状描述篡改区大小。"
)
_GRANULARITY_LIMIT_GENERIC = (
    "定位粒度为深度内核输出的粗粒度掩膜：实测掩膜与真值篡改区的 IoU 中位 0.000。"
    "因此本说明只使用「方位」，不使用掩膜的面积或形状描述篡改区大小。"
)

_RISK_CN = {"低": "低", "轻度": "轻度", "中": "中", "高": "高", "严重": "严重"}


def _num(value: Any) -> float | None:
    """取数值；非数值一律 None（不编造）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _trad_get(t: dict, key: str) -> Any:
    """传统结果取值：先看顶层，再看 meta。

    内核适配层（`forensics/kernels/provider_traditional.py`）把 regions / jpeg_history /
    excluded_clues / weights 放在 **meta** 里，而直接调用 `run_traditional()` 时这些字段在
    顶层。两者都要支持，否则生产链路上这些证据会全部读不到。
    """
    if key in t and t[key] is not None:
        return t[key]
    meta = t.get("meta")
    if isinstance(meta, dict) and meta.get(key) is not None:
        return meta[key]
    return None


def _zone_name(cx: float, cy: float, w: float, h: float) -> str:
    """按归一化中心点给出九宫格方位名（粗粒度）。中文习惯为「列在前、行在后」。"""
    col = "左" if cx < w / 3 else ("右" if cx > w * 2 / 3 else "中")
    row = "上" if cy < h / 3 else ("下" if cy > h * 2 / 3 else "中")
    if row == "中" and col == "中":
        return "画面正中"
    return f"画面{col}{row}部"


def _spatial_of_mask(mask_path: Any) -> dict | None:
    """从【块级掩膜】读取「异常方位」「是否贴图边」「独立块组数」。

    只取方位与贴边，**不取面积/形状**（见模块 docstring R2）。

    ⚠️ 必须传块级掩膜（过线块矩形并集），不能传像素级掩膜：
    `groups` 的语义是「连成片的块组数」，其实现依赖「掩膜由网格块并集构成」这一前提
    （见下方 connectedComponents 处注释）。#129 起 `mask_path` 已成为像素级，
    调用方应传 `meta["mask_block_path"]`；v1 旧结果的 `mask_path` 本身即块级，可直接用。
    """
    if not isinstance(mask_path, str) or not mask_path:
        return None
    try:
        import numpy as np

        from .traditional.io_utils import read_image_gray

        m = read_image_gray(mask_path)
        fg = np.asarray(m) > 127
        if not fg.any():
            return None
        ys, xs = np.where(fg)
        h, w = fg.shape[:2]
        cx = float(xs.mean())
        cy = float(ys.mean())
        border = bool(ys.min() == 0 or xs.min() == 0 or ys.max() == h - 1 or xs.max() == w - 1)
        # 前提：传入的是【块级掩膜】（网格块并集）——连通域个数 = 连成片的块组数。
        # 若误传像素级掩膜（#129 后的 mask_path），这里会算成像素连通域数（可能几十），
        # 报告就会写出「掩膜呈 47 组独立块」这种明显不对的句子。
        import cv2

        n_lab = cv2.connectedComponentsWithStats(fg.astype(np.uint8), connectivity=8)[0]
        return {
            "zone": _zone_name(cx, cy, w, h),
            "touches_border": border,
            "groups": max(0, int(n_lab) - 1),
        }
    except Exception:
        return None


def _clue_breakdown(trad: dict) -> dict | None:
    """各线索的相对贡献（降序百分比）。

    优先取内核适配层算好的可序列化摘要 `meta.clue_contrib`（生产路径）；
    取不到时退回进程内自算（单测、或直接调用 `run_traditional()` 的场景）。
    口径与打分一致：权重 x 局部异常均值。
    """
    meta = trad.get("meta") if isinstance(trad.get("meta"), dict) else {}
    pre = meta.get("clue_contrib")
    if isinstance(pre, dict) and pre:
        try:
            out = {k: float(v) for k, v in pre.items() if k in _CLUE_CN}
        except (TypeError, ValueError):
            out = {}
        if out:
            return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    maps = trad.get("maps") if isinstance(trad.get("maps"), dict) else None
    if not maps:
        return None
    try:
        import numpy as np

        try:
            from .traditional import _local_anomaly  # 与打分口径保持同一函数

            conv = _local_anomaly
        except Exception:
            conv = lambda x: x  # noqa: E731 —— 退化为原图均值，仅影响相对排序

        weights = _trad_get(trad, "weights")
        weights = weights if isinstance(weights, dict) else {}
        raw: dict[str, float] = {}
        for name, m in maps.items():
            if name not in _CLUE_CN:
                continue
            arr = np.asarray(m, dtype=np.float32)
            if arr.ndim != 2 or arr.size == 0:
                continue
            wt = _num(weights.get(name)) or 0.0
            raw[name] = wt * float(np.asarray(conv(arr), dtype=np.float32).mean())
        total = sum(raw.values())
        if total <= 1e-12:
            return None
        return {k: round(v / total * 100.0, 1) for k, v in sorted(raw.items(), key=lambda kv: -kv[1])}
    except Exception:
        return None


def _unavailable(reason: str) -> dict:
    return {
        "available": False,
        "has_finding": False,
        "headline": "暂缺",
        "note": f"本次未能生成篡改手法说明（{reason}）。",
        "evidence": [],
        "limits": [],
        "caveat": _CAVEAT,
    }


def describe_method(deep: dict, trad: dict, final: dict,
                    interpretation: dict | None = None) -> dict:
    """基于已有检测证据生成笼统的篡改手法说明。

    参数：
        deep:  深度内核结果（契约 §2 schema；读 score / status / provider / meta / mask_path）
        trad:  传统线索结果（契约 §5；读 score / regions / weights / maps /
               jpeg_history / excluded_clues / status）
        final: 融合结论（读 score / risk_level / mode / evidence_conflict / detail）
        interpretation: 结果解释状态（`analysis.describe_interpretation()` 的返回）。
               为 experimental / mismatched 时，说明降级为「实验性参考」措辞，
               避免与页面上「不可直接作为篡改结论」的提示互相矛盾。

    返回：
        {
          "available": bool,        # 是否生成了说明（异常时为 False）
          "has_finding": bool,      # 是否有可归因的检出
          "headline": str,          # 一句话倾向性手法（笼统）
          "note": str,              # 段落式说明
          "evidence": [str, ...],   # 证据要点（每条可回溯到字段）
          "limits": [str, ...],     # 本次证据的边界与限制
          "caveat": str,            # 固定免责句
        }

    本函数不抛异常：任何内部异常都降级为 available=False。
    """
    d: dict = deep if isinstance(deep, dict) else {}
    t: dict = trad if isinstance(trad, dict) else {}
    f: dict = final if isinstance(final, dict) else {}
    try:
        return _describe(d, t, f, interpretation)
    except Exception as exc:  # Fail Gracefully：说明失败不影响主结论
        return _unavailable(f"生成异常：{exc}")


def _describe(d: dict, t: dict, f: dict, interpretation: dict | None = None) -> dict:
    score = _num(f.get("score"))
    risk = str(f.get("risk_level") or "")
    mode = str(f.get("mode") or "")
    conflict = bool(f.get("evidence_conflict"))

    d_score = _num(d.get("score"))
    d_status = str(d.get("status") or "")
    t_score = _num(t.get("score"))
    provider = d.get("provider")
    meta = d.get("meta") if isinstance(d.get("meta"), dict) else {}

    tiles_total = _num(meta.get("tiles_total"))
    tiles_hit = _num(meta.get("tiles_hit"))
    max_conn = _num(meta.get("max_connected"))
    tail_max = _num(meta.get("tail_max"))
    grid = _num(meta.get("grid"))

    regions = _num(_trad_get(t, "regions"))
    jpeg_history = _trad_get(t, "jpeg_history")
    excluded = _trad_get(t, "excluded_clues")
    excluded = excluded if isinstance(excluded, list) else []

    # 空间描述必须基于【块级掩膜】（#129）：`groups` 的语义是"连成片的块组数"，
    # 依赖"掩膜由网格块并集构成"这一前提；像素级掩膜会让它退化成像素连通域数。
    # v2 结果把块级并集放在 meta.mask_block_path；v1 旧结果的 mask_path 本身即块级，退回即可。
    _blk = (meta or {}).get("mask_block_path")
    spatial = _spatial_of_mask(_blk or d.get("mask_path"))
    clues = _clue_breakdown(t)

    # 「深度是否报出」只依据内核自身的分数与状态。
    #   ⚠️ 不能绑定 meta.tiles_hit —— 那是 ui_unet（网格块聚合）专有字段，
    #   open_vmunet / doc_unet 走 score_from_map，没有该字段；此前用它做判据，
    #   会导致「分数 83.4」却写成「未报出异常」的自相矛盾。
    deep_fired = d_status == "ok" and (d_score or 0) > 0
    # 是否真的拿得到「命中块数」口径（决定能否说「命中 n/m 块」「连片 k 块」）
    tiles_reported = (tiles_hit is not None and tiles_total is not None
                      and tiles_total > 0 and tiles_hit > 0)
    trad_strong = (t_score or 0) >= 40.0
    low_band = (risk == "低") or (score is not None and score <= 12.0)

    # 定位粒度措辞：只有网格块聚合的内核才能说「NxN 网格块级」，其余只能说「粗粒度」
    loc_desc = f"{int(grid)}x{int(grid)} 网格块级" if grid else "粗粒度方位"

    # 结果解释状态：实验性 / 域不匹配时统一降级措辞，避免与页面提示互相矛盾
    interp_status = ""
    if isinstance(interpretation, dict):
        interp_status = str(interpretation.get("status") or "")
    cautious = interp_status in ("experimental", "mismatched")
    prefix = "实验性参考：" if cautious else ""

    evidence: list[str] = []
    limits: list[str] = []

    # ---- 证据一：综合判定 ----
    if score is not None:
        parts = [f"综合可疑度 {score:g}/100（{_RISK_CN.get(risk, risk) or '未知'}档）"]
        sub = []
        if d_score is not None:
            sub.append(f"深度 {d_score:g}")
        if t_score is not None:
            sub.append(f"传统 {t_score:g}")
        if sub:
            parts.append("通道分：" + "／".join(sub))
        if mode:
            parts.append(f"判定通道 {mode}")
        evidence.append("，".join(parts) + "。")

    # ---- 证据二：深度侧检出与连片情况（网格块信息只在有口径时才提）----
    if deep_fired:
        if tiles_reported:
            seg = (f"深度内核（{provider or '未知'}）报出异常："
                   f"命中 {int(tiles_hit)}/{int(tiles_total)} 个网格块")
            if max_conn is not None:
                seg += f"，最大连片 {int(max_conn)} 块"
            if tail_max is not None:
                seg += f"，块内峰值 {tail_max:g}"
            evidence.append(seg + "。")
        else:
            seg = f"深度内核（{provider or '未知'}）报出异常（分数 {d_score:g}）"
            if tail_max is not None:
                seg += f"，异常峰值 {tail_max:g}"
            evidence.append(seg + "；本次未提供命中块数口径。")
    elif d_score is not None and d_status == "ok":
        evidence.append(f"深度内核（{provider or '未知'}）未报出异常（分数 {d_score:g}）。")
    elif d_status and d_status != "ok":
        evidence.append(f"深度通道未产出可用结果（status={d_status}），本次判断以传统线索为主。")

    # ---- 证据三：方位（粗粒度，R2）----
    if spatial:
        seg = f"异常信号方位约在{spatial['zone']}（{loc_desc}）"
        seg += "，触及图边" if spatial["touches_border"] else "，未触及图边"
        if spatial["groups"] >= 1:
            seg += f"，掩膜呈 {spatial['groups']} 组独立块"
        evidence.append(seg + "。")

    # ---- 证据四：传统侧连通域 ----
    if regions is not None:
        if regions > 0:
            evidence.append(f"传统线索图中面积达标的可疑连通域 {int(regions)} 处。")
        else:
            evidence.append("传统线索图中未出现面积达标的可疑连通域。")

    # ---- 证据五：线索构成 ----
    dominant = None
    if clues:
        items = list(clues.items())
        top_k, top_v = items[0]
        second_v = items[1][1] if len(items) > 1 else 0.0
        # 只有在确有领先（≥30% 且 ≥ 次席的 1.25 倍）时才称「主导」，
        # 避免把 30.6% / 28.4% / 25.0% 这种接近并列说成单一主导线索。
        if top_v >= 30.0 and (second_v <= 0 or top_v >= second_v * 1.25):
            dominant = top_k
        seg = "，".join(f"{_CLUE_CN.get(k, k)} {v:g}%" for k, v in items[:4])
        if dominant:
            evidence.append(f"传统线索相对贡献：{seg}；主导线索为{_CLUE_CN.get(dominant, dominant)}。")
        else:
            evidence.append(f"传统线索相对贡献：{seg}；各线索贡献接近，无单一主导线索。")

    # ---- 证据六：压缩历史与线索可用性 ----
    if jpeg_history is True:
        evidence.append("图内检测到 JPEG 量化表，压缩类线索（ELA / ghost）的判别力更强。")
    elif jpeg_history is False:
        evidence.append(
            "图内未检测到 JPEG 量化表（该图可能非 JPEG 来源或已经重编码）；"
            "ELA / ghost 在当前配置下仍参与打分（JPEG 历史门控默认关闭），"
            "但在有压缩历史的图上判别力更强。"
        )
    if excluded:
        names = "、".join(_CLUE_CN.get(str(x), str(x)) for x in excluded)
        evidence.append(f"因缺少压缩历史，{names} 未参与打分（已按剩余线索重新归一）。")
    if str(t.get("status")) == "degraded":
        evidence.append("传统通道降级：部分线索执行失败，结论按剩余线索给出。")

    # ---- 证据七：通道冲突 ----
    if conflict:
        evidence.append("两通道结论不同向（深度未见异常而传统线索较强），需人工复核。")

    # ---- 倾向性手法（笼统；R3 不承诺）----
    if score is None:
        return _unavailable("缺少可用结论")
    zone = spatial["zone"] if spatial else "局部区域"
    risk_cn = _RISK_CN.get(risk, risk) or "未知"
    no_specific_evidence = (not deep_fired) and (not trad_strong) and (regions or 0) == 0

    if no_specific_evidence and low_band:
        headline = "未发现可归因的篡改手法"
        note = (
            f"本次未检出可归因的局部篡改痕迹：综合可疑度 {score:g}/100 处于低档，"
            "深度内核未报出异常，传统线索中也没有面积达标的可疑连通域。"
            "如对该图来源存疑，建议提供原始文件（含完整元数据）后重新检测。"
        )
    elif no_specific_evidence:
        # 分数不低（中/高/严重）但两条通道都没给出可归因证据：如实说明，不编造手法。
        headline = f"{prefix}存在可疑信号，但无足以归因的具体证据（倾向性）"
        note = (
            f"综合可疑度 {score:g}/100（{risk_cn}档），但本次两条通道都没有给出可归因的具体证据："
            "深度内核未报出异常区域，传统线索中也没有面积达标的可疑连通域。"
            "因此无法指认篡改手法，如实留空具体手法，建议结合原始文件人工复核。"
        )
    elif deep_fired and tiles_reported and (max_conn or 0) >= 2:
        headline = f"{prefix}疑似局部区域被整体替换或粘贴覆盖（倾向性）"
        note = (
            f"深度内核在{zone}检出连片异常信号"
            f"（命中 {int(tiles_hit)}/{int(tiles_total)} 个网格块、最大连片 {int(max_conn or 0)} 块），"
            "提示画面中存在一处相对集中的改动区域，其范围跨及相邻网格块。"
            "该形态与「把别处的图像内容贴入、或整块替换原有内容」这类操作相符；"
            "受定位粒度限制，无法进一步判定是替换、粘贴还是插入。"
        )
    elif deep_fired and tiles_reported:
        headline = f"{prefix}疑似单处局部改动（倾向性）"
        note = (
            f"深度内核在{zone}检出局部异常信号"
            f"（命中 {int(tiles_hit)}/{int(tiles_total)} 个网格块、最大连片 {int(max_conn or 0)} 块），"
            "提示画面中存在单处集中改动。该形态与「局部区域被替换、粘贴或修补填充」"
            "这类操作相符，但无法据此区分具体是替换、粘贴还是修补。"
        )
    elif deep_fired:
        # 拿不到命中块数口径（非网格块聚合的内核，如 open_vmunet / doc_unet）：
        # 不提块数、不提连片，避免编造不存在的证据。
        headline = f"{prefix}疑似存在局部改动（倾向性）"
        note = (
            f"深度内核（{provider or '未知'}）报出异常（分数 {d_score:g}），"
            "提示画面中存在局部改动区域。本次未提供命中块数与连片口径；"
            "受定位粒度限制，无法进一步判定具体是替换、粘贴还是修补。"
            + (f"异常信号方位约在{zone}（{loc_desc}）。" if spatial else "")
        )
    elif trad_strong:
        # 深度未报出、仅传统较强：按主导线索给出对应的倾向性读法，避免一律说成「再压缩」。
        if dominant == "noise":
            headline = "疑似局部内容与周边不同源（倾向性）"
            note = (
                "深度内核未报出局部异常，而传统线索中噪声一致性线索较强，提示画面内存在"
                "与周边噪声特征不一致的区域。该表现与「该区域内容并非原图自有、可能自别处引入」"
                "相符；但未定位到明确的替换边界，建议结合原始文件人工复核。"
            )
        elif dominant == "edge":
            headline = "疑似存在边缘结构异常（倾向性）"
            note = (
                "深度内核未报出局部异常，而传统线索中边缘梯度线索较强，提示画面内存在"
                "结构边缘异常（如接缝或轮廓断裂）。该表现与「局部内容被改动后边缘不连续」"
                "相符，但证据强度有限，建议人工复核。"
            )
        elif dominant in ("ela", "ghost"):
            headline = "疑似整体性再压缩痕迹，未见明确局部替换（倾向性）"
            note = (
                "深度内核未报出局部异常，而传统线索中以压缩相关线索为主，提示图像整体存在"
                "与二次保存、重压缩一致的痕迹（如经过转发、截图或重新编码），"
                "但未定位到明确的局部替换区域。建议结合原始文件与传播链路人工复核。"
            )
        else:
            headline = "存在与二次保存或局部改动一致的痕迹（倾向性）"
            note = (
                "深度内核未报出局部异常，传统线索有一定强度但各条线索贡献接近、"
                "没有单一主导方向，因此只能给出笼统判断：图像存在与二次保存或局部改动"
                "相符的迹象，但证据尚不足以指认具体手法。建议人工复核。"
            )
    else:
        headline = f"{prefix}存在局部异常迹象，但不足以指认具体手法（倾向性）"
        note = (
            f"本次检出的证据强度有限（综合可疑度 {score:g}/100，{risk_cn}档）："
            "深度与传统通道均只给出弱信号，不足以支撑对篡改手法的倾向性判断。"
            "如实留空具体手法，建议人工复核。"
        )

    # 主导线索的相符解读并进 note（只说一次，措辞为「与…相符」）
    if dominant and deep_fired and dominant in _CLUE_HINT:
        note += f"传统线索中{_CLUE_CN.get(dominant, dominant)}贡献最高，{_CLUE_HINT[dominant]}。"

    # ---- 限制（R2/R3）----
    limits.append(_GRANULARITY_LIMIT_GRID if grid else _GRANULARITY_LIMIT_GENERIC)
    limits.append(
        "逐类判别当前不开放：线上条件下五类判别准确率 0.206（随机基线 0.200），未达门槛，"
        "故本说明不下互斥类型标签，也不给出置信度。"
    )
    if spatial:
        if grid:
            limits.append(f"方位为 {int(grid)}x{int(grid)} 网格块级，精度约为画面的四分之一幅面，"
                          "仅用于指示大致位置，不代表篡改区的大小或形状。")
        else:
            limits.append("方位来自深度内核输出的粗粒度掩膜，仅用于指示大致位置，"
                          "不代表篡改区的大小或形状。")
    if cautious:
        limits.append(
            "本次结果的图像域适用性或内核成熟度不足，本说明仅作实验性参考，"
            "不可直接作为篡改结论或认定依据。"
        )

    return {
        "available": True,
        "has_finding": bool(deep_fired or trad_strong or (regions or 0) > 0),
        "headline": headline,
        "note": note,
        "evidence": evidence,
        "limits": limits,
        "caveat": _CAVEAT,
    }
