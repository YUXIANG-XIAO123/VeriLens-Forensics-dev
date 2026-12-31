"""分析编排服务（W6）：双通道（传统 + 深度）→ 融合结论（契约 §6 / §11.3 / §13）。

职责边界（编排层只做编排）：
- 调用 provider（各自负责预处理/推理/产物落盘）→ 交 `forensics.fusion.fuse()` 出最终结论；
  不重写聚合公式（§12.1）、不自行加权（§6）、不伪造 `source`（§13.3）。
- 深度通道挂**超时**（默认 60s，§11.3）：超时按 `failed` 交给融合层回退传统，结果 `source="fallback"`。
- **像素上限**（默认 4000×4000，§11.3）：超限直接拒绝，避免拖死本地 CPU 推理。

本模块不 import flask，便于 pytest 直接单测（`tests/test_analyze_api.py`）。
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from datetime import datetime
from pathlib import Path
from typing import Any

from forensics.evidence_reading import build_reading
from forensics.fusion import CONFLICT_DEEP_MAX, CONFLICT_TRAD_MIN, W_DEEP, fuse
from forensics.kernels import get_provider, list_providers
from forensics.kernels.base import redact_paths
from forensics.kernels.provider_daily_image import select_deep_provider
from forensics.method_note import describe_method

from .status_text import copy_for

logger = logging.getLogger(__name__)

DEEP_PROVIDER = "open_vmunet"     # 最终兜底：深度通道优先级见 kernel_provider 的 select_deep_provider()
TRAD_PROVIDER = "traditional"
PROFILE_PROVIDER = "daily_image"   # 「日常图片检测」能力包（深度 + 传统，融合为单一结论）
# 能力包类内核：内部已给出 fusion 结论，编排层不再拼双通道、不再二次融合。
# ai_generated（2026-11-17）= 整图 AI 生成判定，不定位。
PROFILE_PROVIDERS = (PROFILE_PROVIDER, "ai_generated")
DEEP_TIMEOUT_SEC = 60.0          # 契约 §11.3：深度推理超时上限（默认 60s）
MAX_PIXELS = 4000 * 4000         # 契约 §11.3：像素上限（默认 ≤4000×4000）
VALID_KERNELS = ("auto", "dfst", "open_vmunet", "doc_unet", "ui_unet", "traditional",
                 "daily_image", "ai_generated")

# 对外的可选内核（2026-12-31，R-3）：错误文案只列这些，内部通道名不出现在对外消息里。
# 注意：VALID_KERNELS 仍接受内部值（工作台/自检在用），这里只约束「说什么」。
PUBLIC_KERNELS = ("auto", "ui_unet", "doc_unet", "traditional", "daily_image")

# 判读参数（专业模式，2026-12）：允许前端在请求里覆盖融合层的权重 / 冲突阈值 / 超时。
# 默认值必须与 `forensics/fusion.py` 的模块常量一致 —— 不传 params 时行为与改动前相同。
DEFAULT_PARAMS: dict[str, float] = {
    "w_deep": float(W_DEEP),                        # 深度通道权重（传统 = 1 - w_deep）
    "conflict_deep_max": float(CONFLICT_DEEP_MAX),  # 「深度未见异常」上界
    "conflict_trad_min": float(CONFLICT_TRAD_MIN),  # 「传统线索强烈」下界
    "deep_timeout": float(DEEP_TIMEOUT_SEC),        # 深度推理超时（秒）
}

# 允许区间（闭区间）：超出取边界值，非数字丢弃并回落到默认值。
PARAM_BOUNDS: dict[str, tuple[float, float]] = {
    "w_deep": (0.50, 1.00),
    "conflict_deep_max": (5.0, 30.0),
    "conflict_trad_min": (30.0, 70.0),
    "deep_timeout": (10.0, 120.0),
}


def _failed(provider: str, message: str, elapsed_ms: int = 0) -> dict:
    """构造与契约 §2 schema 一致的失败结果（provider 失败口径一致，供融合层回退）。"""
    return {
        "provider": provider,
        "status": "failed",
        "message": message,
        "score": None,
        "mask_path": None,
        "heatmap_path": None,
        "overlay_path": None,
        "type_hint": None,
        "type_confidence": None,
        "elapsed_ms": elapsed_ms,
        "source": None,          # §13.4：失败统一取 None
        "meta": {},
    }


def _coerce_param(name: str, raw: Any) -> float | None:
    """把单个判读参数转成浮点并钳制到允许区间；非法输入返回 None（调用方回落默认）。

    - 非数字（字符串 / None / bool / NaN / inf）→ None，并记一条 warning 日志；
    - 超出 `PARAM_BOUNDS[name]` → 取边界值，并记一条 warning 日志（可追溯，不静默改）。
    """
    low, high = PARAM_BOUNDS[name]
    if isinstance(raw, bool) or raw is None:
        logger.warning("判读参数 %s=%r 不是数字，已丢弃并回落到默认值 %g", name, raw, DEFAULT_PARAMS[name])
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        logger.warning("判读参数 %s=%r 不是数字，已丢弃并回落到默认值 %g", name, raw, DEFAULT_PARAMS[name])
        return None
    if value != value or value in (float("inf"), float("-inf")):  # NaN / ±inf
        logger.warning("判读参数 %s=%r 不是有限数字，已丢弃并回落到默认值 %g", name, raw, DEFAULT_PARAMS[name])
        return None
    clamped = min(max(value, low), high)
    if clamped != value:
        logger.warning("判读参数 %s=%g 超出允许区间 [%g, %g]，已取边界值 %g", name, value, low, high, clamped)
    return clamped


def normalize_params(params: dict | None) -> dict:
    """把请求带来的判读参数钳制为可直接使用的值（缺省项不出现在返回值里）。

    返回的 dict **只包含本次真正提供了且合法的键**（值已钳制），因此调用方用
    `normalize_params(params).get("w_deep", W_DEEP)` 即可得到「给了就用、没给就用默认」。
    这样 `params={}` / `params=None` 与不传完全等价（走默认路径）。

    参数：
        params: 前端传入的判读参数（非 dict 一律按未提供处理，路由层已拦非法类型）
    """
    if not isinstance(params, dict):
        return {}
    tuned: dict[str, float] = {}
    for name in PARAM_BOUNDS:
        if name not in params:
            continue
        value = _coerce_param(name, params.get(name))
        if value is not None:
            tuned[name] = value
    return tuned


def check_image_size(image_path: str) -> tuple[bool, str]:
    """像素上限校验（契约 §11.3）。返回 (是否通过, 中文消息)。"""
    try:
        from PIL import Image

        with Image.open(image_path) as im:
            width, height = im.size
    except Exception:
        return False, "无法读取图片（文件损坏或格式不支持）"
    if width * height > MAX_PIXELS:
        return False, (
            f"图片过大（{width}×{height}），超过 {MAX_PIXELS // 10000} 万像素上限，"
            "请先压缩后再分析"
        )
    return True, "ok"


def run_traditional(image_path: str) -> dict:
    """传统通道（契约 §4：无权重依赖，始终可用，作为 Fail Gracefully 兜底）。"""
    provider = get_provider(TRAD_PROVIDER)
    if provider is None:
        return _failed(TRAD_PROVIDER, "传统内核未注册（traditional）")
    return provider.analyze(image_path)


def run_deep(image_path: str, timeout: float = DEEP_TIMEOUT_SEC,
             provider_name: str | None = None) -> dict:
    """深度通道 + 超时保护（契约 §11.3）。

    超时 / 异常 → 返回 failed dict（由融合层按 §6 规则 2 回退传统，最终 `source="fallback"`）。
    说明：超时后工作线程无法强制中断，本函数立即返回失败结果、不再等待（页面不转圈死等）。

    provider_name: 指定深度内核（Issue #66 新增）；None 时按优先级取
                   （dfst → open_vmunet，见 `select_deep_provider`），保证 auto
                   与 daily_image 两个入口对同一张图给出同一结论。
    """
    name = provider_name or select_deep_provider() or DEEP_PROVIDER
    provider = get_provider(name)
    if provider is None:
        return _failed(name, f"深度内核未注册（{name}）")

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="deep-infer")
    try:
        future = executor.submit(provider.analyze, image_path)
        return future.result(timeout=timeout)
    except FuturesTimeout:
        # 2026-09-19 Owner：失败时也要报【实际选定的内核】，而不是默认内核。
        #   此前硬编码 DEEP_PROVIDER，导致「选了 doc_unet 但超时」被误报成 open_vmunet 失败。
        return _failed(
            name,
            f"深度推理超时（>{timeout:g}s），已回退传统线索",
            elapsed_ms=int(timeout * 1000),
        )
    except Exception as exc:  # provider 已 fail-gracefully，此处兜底第三方异常
        return _failed(name, f"深度通道异常：{exc}")
    finally:
        executor.shutdown(wait=False)


def run_profile(image_path: str, provider_name: str = PROFILE_PROVIDER) -> dict:
    """能力包内核：内部已完成双通道 / 单通道与融合，这里只做取用与补齐。

    与 `kernel="auto"` 的区别：auto 是「编排层拼两条通道」，能力包是
    **一个注册内核**（`daily_image` / `ai_generated`）在内部完成判定，便于把
    「深度 + 传统」或「整图 AI 生成」作为一个整体被选择、被复用、被单独评测。
    """
    provider = get_provider(provider_name)
    if provider is None:
        return {"error": f"能力包未注册（{provider_name}）——请确认 forensics.kernels 已导入"}
    r = provider.analyze(image_path)
    meta = r.get("meta") or {}
    final = meta.get("fusion") or {}
    if not final:
        return {"error": r.get("message") or "能力包未返回融合结论"}
    deep = meta.get("deep") or {}
    trad = meta.get("traditional") or {}
    # Issue #209：能力包内部总是尝试深度通道；是否拿到可用结果由 deep 自身状态表达。
    final["deep_attempted"] = bool(deep)
    # 2026-09-28（Q3）：与 run_analysis 对齐 —— 能力包的单结论也附篡改手法说明。
    if not final.get("method_note"):
        final["method_note"] = describe_method(deep, trad, final)
    # 2026-10-30（#186）对齐：能力包路径此前缺 localization，报告层只能回退猜测；
    #   与 run_analysis 同口径 —— 定位取与 final 同源的通道。
    if not final.get("localization"):
        final["localization"] = select_localization(final, deep, trad)
    # 2026-11-25：能力包此前没有证据解读，结果页的 04 块显示「未生成」。
    #   与 run_analysis 对齐，只消费已有字段；整图内核走专用分支。
    if not final.get("reading"):
        final["reading"] = build_reading(final, deep, trad, {"kernel_used": provider_name})
    return {
        "final": final,
        "traditional": trad,
        "deep": deep,
        "kernel": provider_name,
        # 2026-09-19 Owner：与 run_analysis 对齐 —— 能力包也要给出「实际执行的内核」
        "kernel_used": provider_name,
        "profile": (meta.get("profile") or {}).get("name"),
    }


# ---------------------------------------------------------------- 解释状态
DOMAIN_TO_KERNEL = {"ui": "ui_unet", "doc": "doc_unet", "photo": "daily_image", "splice": "traditional"}
# 同域多内核的等价映射：photo 域的 AI 生成鉴别也算匹配，
#   不因选了同域的另一个模型就误报「域不匹配」。
_DOMAIN_KERNEL_ALIAS = {"ai_generated": "daily_image"}


def describe_interpretation(kernel_used: str, guess_domain, guess_conf) -> dict:
    """计算「结果解释状态」（2026-09-19 Owner）。

    与用户确认的设计 —— **降级 ≠ 调低分数**：
    保留原始分数与档位不动，只额外给出「这个分数能不能直接解释」的信息。

    三个维度各自独立，互不污染：
        domain_match      域适不适用（系统判断）
        kernel_maturity   内核成不成熟（内核自己声明）
        selection_source  用户有没有改过（纯记录，不参与判断）

    返回的 `status` 只用于前端选取提示样式，**不参与任何分数计算**。
    """
    from forensics.kernels import get_provider

    # 内核成熟度：内核自己声明
    maturity = "experimental"
    try:
        cls = get_provider(kernel_used)
        maturity = getattr(cls, "maturity", "experimental") if cls is not None else "experimental"
    except Exception:
        pass

    # 域适用性
    expected = DOMAIN_TO_KERNEL.get(guess_domain) if guess_domain else None
    match_kernel = _DOMAIN_KERNEL_ALIAS.get(kernel_used, kernel_used)
    if guess_conf is None or expected is None:
        domain_match = "uncertain"
    elif float(guess_conf) >= 0.85:
        domain_match = "matched" if match_kernel == expected else "mismatched"
    elif float(guess_conf) >= 0.60:
        domain_match = "matched" if match_kernel == expected else "uncertain"
    else:
        domain_match = "uncertain"

    # 展示状态（前端只取 label/message，不再自行推算文案）
    if domain_match == "mismatched":
        status = "mismatched"
    elif domain_match == "uncertain" or maturity == "experimental":
        status = "experimental"
    else:
        status = "normal"

    copy = copy_for(status)
    return {
        "domain_match": domain_match,
        "kernel_maturity": maturity,
        "selection_source": "manual",       # 由路由层按前端传值覆盖
        "status": status,
        # Issue #209：label（短标签）+ message（一句话说明）由后端统一产出，
        #   结果页 / 报告页 / PDF 三处都只渲染这两个字段。
        "label": copy["label"],
        "message": copy["message"],
    }


def _boxes_from_mask(mask_path) -> list[dict]:
    """掩膜 → 归一化外接框（主路）：32 列密度网格上取连通域。"""
    if not isinstance(mask_path, str) or not mask_path:
        return []
    try:
        import cv2
        import numpy as np

        from forensics.traditional.io_utils import read_image_gray

        m = read_image_gray(mask_path)   # 走 Unicode 安全读图（cv2.imread 读不了中文路径）
        if m is None:
            return []
        h, w = m.shape[:2]
        fg = (m > 127).astype(np.float32)
        if not fg.any():
            return []
        gw = 32
        gh = max(1, int(round(gw * h / float(w))))
        dens = cv2.resize(fg, (gw, gh), interpolation=cv2.INTER_AREA)
        return _components_to_boxes((dens >= 0.12).astype(np.uint8), gw, gh, min_cells=2)
    except Exception:
        return []


def _boxes_from_heatmap(heat_path) -> list[dict]:
    """热力图 → 归一化外接框（兜底）：掩膜为空时用，取强度最高的网格。

    热图是连续值，没有天然阈值，这里取「单元格峰值的 45%」与「97 分位」中较大者；
    产出只代表模型关注区域，不能当改动区域用 —— 前端图注按 basis 分开写。
    """
    if not isinstance(heat_path, str) or not heat_path:
        return []
    try:
        import cv2
        import numpy as np

        from forensics.traditional.io_utils import read_image_gray

        g = read_image_gray(heat_path)
        if g is None:
            return []
        h, w = g.shape[:2]
        gw = 32
        gh = max(1, int(round(gw * h / float(w))))
        dens = cv2.resize(g.astype(np.float32), (gw, gh), interpolation=cv2.INTER_AREA)
        peak = float(dens.max())
        if peak <= 1e-6:
            return []
        thr = max(float(np.percentile(dens, 97)), peak * 0.45)
        return _components_to_boxes((dens >= thr).astype(np.uint8), gw, gh, min_cells=1)
    except Exception:
        return []


def _components_to_boxes(hit, gw: int, gh: int, min_cells: int = 1,
                         max_boxes: int = 3) -> list[dict]:
    import cv2

    if hit is None or not hit.any():
        return []
    n, _lab, stats, _cent = cv2.connectedComponentsWithStats(hit, connectivity=8)
    found = []
    for i in range(1, n):
        cx, cy, cw, ch, cells = stats[i]
        if cells < min_cells:
            continue
        found.append((int(cells), int(cx), int(cy), int(cw), int(ch)))
    found.sort(key=lambda t: (-t[0], t[1]))
    out = []
    for cells, cx, cy, cw, ch in found[:max_boxes]:
        out.append({
            "x": round(cx / float(gw), 4),
            "y": round(cy / float(gh), 4),
            "w": round(cw / float(gw), 4),
            "h": round(ch / float(gh), 4),
            "area": round(cells / float(gw * gh), 4),
        })
    return out


def _localization_boxes(mask_path, heat_path=None) -> tuple[list[dict], str]:
    """定位框 + 取框依据：优先掩膜，掩膜为空时退回热图（2026-11-20）。

    返回 (boxes, basis)，basis ∈ {"mask", "heatmap", ""}。
    掩膜来自判定通道，可当「改动区域」；热图兜底只能当「模型关注区域」。
    """
    boxes = _boxes_from_mask(mask_path)
    if boxes:
        return boxes, "mask"
    boxes = _boxes_from_heatmap(heat_path)
    if boxes:
        return boxes, "heatmap"
    return [], ""


def _attach_box_evidence(boxes: list[dict], trad: dict) -> list[dict]:
    """给每个定位框挂「区域证据」：四条传统线索在该框内的相对强度（0-100）。

    数据来自 `traditional.meta.clue_grid`（24×12 归一化网格）。
    只做区域均值，不做任何推断；取不到网格时原样返回，不影响定位。
    """
    grid = ((trad or {}).get("meta") or {}).get("clue_grid") or {}
    maps = grid.get("maps") or {}
    gw, gh = int(grid.get("w") or 0), int(grid.get("h") or 0)
    if not boxes or not maps or not gw or not gh:
        return boxes
    for b in boxes:
        try:
            x0 = max(0, int(round(float(b.get("x", 0)) * gw)))
            y0 = max(0, int(round(float(b.get("y", 0)) * gh)))
            x1 = min(gw, max(x0 + 1, int(round((float(b.get("x", 0)) + float(b.get("w", 0))) * gw))))
            y1 = min(gh, max(y0 + 1, int(round((float(b.get("y", 0)) + float(b.get("h", 0))) * gh))))
            ev = {}
            for name, rows in maps.items():
                vals = [rows[r][c] for r in range(y0, y1) for c in range(x0, x1)]
                if vals:
                    ev[name] = round(sum(vals) / len(vals) * 100, 1)
            if ev:
                b["evidence"] = ev
                b["evidence_top"] = max(ev, key=ev.get)
        except Exception:
            continue
    return boxes


def select_localization(final: dict, deep: dict, trad: dict) -> dict:
    """挑定位产物：与 final 同源（2026-10-30 · #186 诊断）。

    `final` 由传统分决定时（同向性保护触发，或深度通道缺失 / 降级），
    定位取传统通道的 heatmap / mask；否则取深度通道。

    2026-10-30（Q4 规格复核）：优先读 `final.final_channel`。
    ★ `evidence_conflict=True` 不能反推来源 —— 域门控下内核不在
    `CONFLICT_OVERRIDE_KERNELS` 白名单时，final 仍按深度出，冲突只是提示。
    旧结果无该字段时退回 #186 规则。

    依据：12 对真实改图上，深度掩膜与改动区 IoU 0.0003（11/12 张恰为 0），
    传统热图 IoU 0.2109、区内/区外 SNR 4.77。
    见 docs/深度内核诊断_定位与误报_20261030.md。
    """
    final = final or {}
    ch = final.get("final_channel")
    if ch == "traditional":
        src = "traditional"
    elif ch in ("deep", "fused"):
        # fused（无门控加权）仍按深度为主：深度权重 0.7，且掩膜只有深度有像素级产物
        src = "deep"
    elif not deep:
        src = "traditional"
    elif final.get("evidence_conflict") or final.get("mode") in ("traditional", "traditional_fallback"):
        # 旧结果（无 final_channel）退回 #186 规则；新结果走上面的精确判定
        src = "traditional"
    else:
        src = "deep"
    base = (trad if src == "traditional" else deep) or {}
    # 2026-11-20：给结果页原图标注用。掩膜为空时退回热图取框，boxes_from 标明来源，
    #   前端据此换图注（掩膜=改动区域，热图=模型关注区域）。
    boxes, boxes_from = _localization_boxes(base.get("mask_path"), base.get("heatmap_path"))
    # 2026-11-26：框内线索强度（只有传统通道有网格；深度没有逐像素产物）
    boxes = _attach_box_evidence(boxes, trad)
    return {
        "source": src,
        "mask_path": base.get("mask_path"),
        "heatmap_path": base.get("heatmap_path"),
        "overlay_path": base.get("overlay_path"),
        "boxes": boxes,
        "boxes_from": boxes_from,
        "basis": "定位取与 final 同源的通道",
    }


def run_analysis(image_path: str, kernel: str = "auto",
                 deep_timeout: float = DEEP_TIMEOUT_SEC,
                 guess_domain: str | None = None,
                 guess_confidence: float | None = None,
                 selection_source: str = "default",
                 params: dict | None = None) -> dict:
    """编排一次分析：像素校验 → 双通道 → 融合（契约 §6）。

    参数：
        image_path: 已落盘的图片路径（存证文件）
        kernel: "auto"（默认，传统 + 深度融合，双内核可切换）
                / "traditional"（仅传统，不尝试深度 → 结果 `source="fallback"`）
                / "open_vmunet" / "doc_unet"（显式指定深度内核 + 传统）
                / "daily_image"（**日常图片检测能力包**：VM 深度 + 传统，
                  由该内核内部融合；返回附带 `profile` 名称）
        deep_timeout: 深度通道超时秒数（§11.3，默认 60）；
                      `params["deep_timeout"]` 给了合法值时以 params 为准
        params: 判读参数（专业模式，2026-12）：
                `w_deep` / `conflict_deep_max` / `conflict_trad_min` / `deep_timeout`。
                取值会被钳制到允许区间（见 `PARAM_BOUNDS`），非数字丢弃并记 warning；
                缺省 / 空 dict → 完全走默认路径（结果与改动前一致）。

    返回：
        成功 → {"final": <fuse 输出>, "traditional": {...}, "deep": {...}, "kernel": kernel}
               `final.params_used` 含本次实际生效的四个参数，`final.params_nondefault`
               标记是否有任一项偏离默认（供结果页与 PDF 报告留痕）。
        失败 → {"error": <中文消息>}（图片不可读 / 超像素上限 / 内核名非法）
    """
    if kernel not in VALID_KERNELS:
        return {"error": f"未知内核：{kernel}（可选 {', '.join(PUBLIC_KERNELS)}）"}

    ok, msg = check_image_size(image_path)
    if not ok:
        return {"error": msg}

    # 判读参数：只取本次真正提供且合法的键，其余回落到默认（params 里给的超时优先于形参）
    tuned = normalize_params(params)
    w_deep = tuned.get("w_deep", float(W_DEEP))
    conflict_deep_max = tuned.get("conflict_deep_max", float(CONFLICT_DEEP_MAX))
    conflict_trad_min = tuned.get("conflict_trad_min", float(CONFLICT_TRAD_MIN))
    timeout = tuned.get("deep_timeout")
    if timeout is None:
        try:
            timeout = float(deep_timeout)
        except (TypeError, ValueError):
            logger.warning("深度超时形参 %r 不是数字，已回落到默认 %g 秒", deep_timeout, DEEP_TIMEOUT_SEC)
            timeout = float(DEEP_TIMEOUT_SEC)

    if kernel in PROFILE_PROVIDERS:
        return run_profile(image_path, kernel)

    trad = run_traditional(image_path)
    # traditional 模式：显式「不尝试深度通道」→ 传空 dict，融合层按 §13.2 置 source="fallback"
    # 其余情形：auto 用默认深度内核；显式给出内核名（如 doc_unet）则用该内核
    if kernel == "traditional":
        deep: dict = {}
    else:
        pname = None if kernel == "auto" else kernel
        deep = run_deep(image_path, timeout=timeout, provider_name=pname)
    # 2026-10-18（#138 / D13 方案 A）：按域门控 —— 显式选定深度内核时，
    #   由该域主模型主导 final（传统降为辅助证据，不再同权参与，见 forensics/fusion.py）。
    #   auto / traditional 模式不走门控：auto 的语义是「编排层拼两条通道」，
    #   traditional 模式本就没有深度通道。
    domain_gate = kernel not in ("auto", "traditional")
    final = fuse(deep, trad, domain_gate=domain_gate,
                 w_deep=w_deep,
                 conflict_deep_max=conflict_deep_max,
                 conflict_trad_min=conflict_trad_min)
    # 判读参数留痕：融合层只认三个参数，超时由编排层补进同一份 params_used
    #   （不另建第二份结构，避免两处口径漂移）。
    final.setdefault("params_used", {})["deep_timeout"] = timeout
    if abs(timeout - float(DEEP_TIMEOUT_SEC)) > 1e-9:
        final["params_nondefault"] = True
    # Issue #209：区分「深度尝试过但失败」与「本来就没请求深度」——
    #   两者都走 fuse 的 traditional_fallback 路径，但只有前者算降级。
    final["deep_attempted"] = kernel != "traditional"
    # 2026-10-30（#186）：定位与判分同源 —— 报告页 / 结果页 / PDF 统一读这个字段，
    #   不再各自去猜该用哪个通道的掩膜。
    final["localization"] = select_localization(final, deep, trad)
    # 2026-09-19 Owner：显式给出「实际执行的内核」，供结果页/报告页展示。
    #   kernel 是【用户选择的模式】（auto 等），kernel_used 是【真正跑了的深度内核】。
    #   二者在 auto 下不同（auto → 默认深度内核），此前页面只能硬编码猜测。
    if kernel == "traditional":
        kernel_used = "traditional"
    else:
        kernel_used = (deep or {}).get("provider") or "traditional"
    interp = describe_interpretation(kernel_used, guess_domain, guess_confidence)
    interp["selection_source"] = selection_source
    interp["guess_domain"] = guess_domain
    interp["guess_confidence"] = guess_confidence
    # 2026-09-28（Q3）：篡改手法说明 —— 基于本次已有证据的**描述性**输出，
    #   与 type_classifier 的判别式输出不同，不受逐类门槛约束（详见 forensics/method_note.py）。
    #   在此处一次生成，报告页与 PDF 共用同一份文本。
    #   ⚠️ 必须放在 interp 之后：实验性 / 域不匹配时说明要降级措辞，
    #   否则会出现页面提示「不可直接作为篡改结论」而同屏说明却给出确定性手法的矛盾。
    final["method_note"] = describe_method(deep, trad, final, interpretation=interp)
    # 2026-10-30（Q4 规格 v1.2）：证据解读 —— 只消费上面已有的字段，不新增计算。
    #   主卡读 headline / next_step / limits；技术依据读 basis + tech。
    interp["kernel_used"] = kernel_used
    final["reading"] = build_reading(final, deep, trad, interp)
    return {"final": final, "traditional": trad, "deep": deep, "kernel": kernel,
            "kernel_used": kernel_used, "interpretation": interp}


def kernels_status() -> list[dict]:
    """可用内核清单 [{provider, label, available}]（契约 §3，供前端展示内核可用性）。"""
    return list_providers()


# ----------------------------------------------------------------- 结果缓存管理
def _cache_dir():
    """结果缓存目录（`forensics/result_cache.py` 的默认目录：outputs/cache/）。"""
    from forensics import result_cache

    return result_cache.DEFAULT_CACHE_DIR


def cache_stats() -> dict:
    """结果缓存现状：条目数、占用字节、最近一次写入时间。

    仅统计缓存的**结果 JSON**；证据图（masks/heatmaps）不算缓存——报告会引用它们，删掉会让旧报告失效。
    """
    directory = _cache_dir()
    files = sorted(directory.glob("*.json")) if directory.is_dir() else []
    total = 0
    latest = None
    for p in files:
        try:
            st = p.stat()
        except OSError:
            continue
        total += st.st_size
        mtime = int(st.st_mtime)
        latest = mtime if latest is None else max(latest, mtime)
    return {
        "entries": len(files),
        "bytes": total,
        "latest_write": (
            datetime.fromtimestamp(latest).strftime("%Y-%m-%d %H:%M:%S") if latest else None
        ),
        "cache_dir": redact_paths(str(directory)),
    }


def _case_cache_files(case_id: str) -> tuple[list, str]:
    """找某案例内「已存证文件」对应的缓存条目（缓存 key = 图片 SHA256-权重指纹）。"""
    from . import storage

    case = storage.get_case(case_id)
    if not case.get("success"):
        raise LookupError(case["message"])

    directory = _cache_dir()
    matched: list = []
    for item in case["data"]["files"]:
        path = Path(storage.DEFAULT_UPLOAD_DIR) / case["data"]["case_id"] / item["filename"]
        try:
            digest = storage.sha256_bytes(path.read_bytes())
        except OSError:
            continue
        matched.extend(sorted(directory.glob(f"{digest}-*.json")))
    return sorted(set(matched)), case["data"]["case_id"]


def clear_cache(case_id: str | None = None) -> dict:
    """清除分析结果缓存（SHA256 精确缓存），强制下次分析走 live 真推理。

    参数：
        case_id: 给定 → 只清**该案例内文件**的缓存条目；为空 → 清空全部缓存。

    返回：
        成功 → {"success": True, "data": {scope, case_id, removed, freed_bytes, cache_dir}}
        案例不存在 → {"success": False, "message": 中文原因}
    """
    directory = _cache_dir()
    try:
        if case_id:
            files, cid = _case_cache_files(case_id)
            scope = "case"
        else:
            files, cid = (sorted(directory.glob("*.json")) if directory.is_dir() else []), None
            scope = "all"
    except LookupError as exc:
        return {"success": False, "message": str(exc)}

    removed = 0
    freed = 0
    for p in files:
        try:
            size = p.stat().st_size
            p.unlink()
        except OSError:
            continue
        removed += 1
        freed += size

    return {
        "success": True,
        "data": {
            "scope": scope,
            "case_id": cid,
            "removed": removed,
            "freed_bytes": freed,
            "cache_dir": redact_paths(str(directory)),
        },
    }
