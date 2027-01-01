"""分析编排路由（W6）：上传存证 → 双通道分析 → 融合结论 + 结果缓存管理。

接口：
    POST /api/analyze    multipart：file（+可选 case_id、kernel）→ 存证后立即分析
                         或 JSON：{case_id, filename, kernel?} → 分析案例内已存证文件
    GET  /api/kernels    可用内核清单 [{provider, label, available}]
    GET  /api/cache      结果缓存现状（条目数 / 占用 / 最近写入）
    POST /api/cache/clear  清除结果缓存（{"case_id": ...} 只清该案例；缺省清全部）

统一返回结构（与 #3 一致）：
    成功：{"success": true, "data": {...}}
    失败：{"success": false, "message": "中文原因"}

编排细节见 `app/services/analysis.py`；结论口径见 `docs/architecture/融合层接口说明_v1.md`。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from flask import Blueprint, g, jsonify, request

from ..services import analysis, storage
from ..services import api_keys
from ..services import audit_log
from ..services import domain_guess
from ..services.status_text import build_notices

analyze_bp = Blueprint("analyze", __name__)
log = logging.getLogger(__name__)


def _kernel_of(data: dict) -> str:
    """取内核选择参数（默认 auto），非法值交由编排层返回中文错误。"""
    value = data.get("kernel")
    return value if isinstance(value, str) and value else "auto"


def _bad_params():
    """判读参数类型非法时的统一 400 响应。"""
    return jsonify({"success": False, "message": "params 必须是对象"}), 400


def _params_of(data):
    """解析判读参数（专业模式，2026-12）：返回 (params, 错误响应)。

    - 只接受 JSON 对象；缺省 / 空（`None` / `""` / `{}`）→ `(None, None)`，走默认参数路径；
    - 类型不是对象 → `(None, 400)`，提示「params 必须是对象」；
    - multipart 表单里参数只能是字符串，故允许传 JSON 字符串（前端用 FormData 时的形态），
      解析后仍必须是对象，否则同样 400。

    具体取值钳制在 `analysis.normalize_params()` 里做（本层只管类型）。
    """
    if data is None:
        return None, None
    if isinstance(data, str):
        text = data.strip()
        if not text:
            return None, None
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            return None, _bad_params()
    if not isinstance(data, dict):
        return None, _bad_params()
    return (data or None), None


def _read_limited(f) -> bytes:
    """限额读（F21）：最多读 MAX_BYTES + 1 字节，不把超大请求体整个读进内存。"""
    return f.read(storage.MAX_BYTES + 1)


def _too_large_message(size: int) -> str:
    """超限提示（与 `storage.validate_file` 同一句口径，含「20MB」字样）。"""
    return f"文件过大（{size / 1024 / 1024:.1f}MB），超过 20MB 限制"


def _sha256_of(path: Path) -> str | None:
    try:
        return storage.sha256_bytes(path.read_bytes())
    except OSError:
        return None


def _pixel_size(path: Path) -> tuple[int | None, int | None]:
    """宽高（供结果页给 <img> 预留位置，避免图加载完成后版面跳动）。读不到返回 (None, None)。"""
    try:
        from PIL import Image

        with Image.open(str(path)) as im:
            return int(im.width), int(im.height)
    except Exception:
        return None, None


def _resolve_by_file(dry_run: bool = False) -> tuple[dict | None, tuple | None]:
    """file 模式：先存证（#3），返回 (存证信息, 错误响应)。

    dry_run=True 时只做校验与命名推算，**不落盘** —— 供「先识别图像域」使用，
    避免同一张图在 uploads/ 里出现两份（2026-09-19 Owner）。
    """
    f = request.files.get("file")
    if f is None or not f.filename:
        return None, (jsonify({
            "success": False,
            "message": "请选择需要分析的图片（multipart 字段名：file）",
        }), 400)
    case_id = request.form.get("case_id") or storage.DEFAULT_CASE_ID
    try:
        saved = storage.handle_upload(_read_limited(f), f.filename,
                                      case_id=case_id, dry_run=dry_run)
    except Exception:  # 兜底，避免 500 暴露内部堆栈
        return None, (jsonify({"success": False, "message": "上传处理失败，请稍后重试"}), 500)
    if not saved["success"]:
        return None, (jsonify({"success": False, "message": saved["message"]}), 400)

    data = saved["data"]
    image_path = Path(storage.DEFAULT_UPLOAD_DIR) / data["saved_path"]
    return {
        "case_id": data["case_id"],
        "filename": data["filename"],
        "original_name": data["original_name"],
        "sha256": data["sha256"],
        "size": data["size"],
        "path": str(image_path),
    }, None


def _resolve_by_case(data: dict) -> tuple[dict | None, tuple | None]:
    """JSON 模式：分析案例内已存证文件（校验案例与文件名，防路径穿越）。"""
    case_id = data.get("case_id")
    filename = data.get("filename")
    if not case_id or not filename:
        return None, (jsonify({
            "success": False,
            "message": "需要提供 case_id 与 filename（或改用 multipart 字段 file）",
        }), 400)
    if Path(filename).name != filename:  # 只允许裸文件名
        return None, (jsonify({"success": False, "message": "filename 非法（不允许路径）"}), 400)

    case = storage.get_case(case_id)
    if not case["success"]:
        return None, (jsonify({"success": False, "message": case["message"]}), 404)
    summary = case["data"]
    matched = [f for f in summary["files"] if f["filename"] == filename]
    if not matched:
        return None, (jsonify({
            "success": False,
            "message": f"案例 {summary['case_id']} 中不存在文件 {filename}",
        }), 404)

    image_path = Path(storage.DEFAULT_UPLOAD_DIR) / summary["case_id"] / filename
    return {
        "case_id": summary["case_id"],
        "filename": filename,
        "original_name": filename,
        "sha256": _sha256_of(image_path),
        "size": matched[0]["size"],
        "path": str(image_path),
    }, None


@analyze_bp.post("/api/analyze")
def api_analyze():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}

    if request.files.get("file"):
        # 判读参数：multipart 里只能传字符串，_params_of 会尝试按 JSON 解析。
        # 类型校验先于存证/查案例 —— 请求格式错误（400）优先于「文件不存在」（404）。
        params, params_error = _params_of(request.form.get("params"))
    else:
        params, params_error = _params_of(body.get("params"))
    if params_error is not None:
        return params_error

    if request.files.get("file"):
        image, error = _resolve_by_file()
        kernel = _kernel_of(request.form.to_dict())
    else:
        image, error = _resolve_by_case(body)
        kernel = _kernel_of(body)
    if error is not None:
        return error

    # 2026-09-19 Owner：接收前端在「选图识别」阶段得到的域推测，用于计算解释状态。
    #   前端未传时按 None 处理 → domain_match 记为 uncertain（不阻断分析）。
    def _f(name):
        raw = request.form.get(name) if request.files.get("file") else body.get(name)
        try:
            return float(raw) if raw not in (None, "") else None
        except (TypeError, ValueError):
            return None

    _gdom = (request.form.get("guess_domain") if request.files.get("file")
             else body.get("guess_domain")) or None
    _gconf = _f("guess_confidence")
    _src = (request.form.get("selection_source") if request.files.get("file")
            else body.get("selection_source")) or "default"

    result = analysis.run_analysis(image["path"], kernel=kernel,
                                   guess_domain=_gdom, guess_confidence=_gconf,
                                   selection_source=_src, params=params)
    if "error" in result:
        audit_log.record_http("analyze", case_id=image["case_id"], filename=image["filename"],
                              result="failed", detail={"reason": str(result["error"])[:120]})
        return jsonify({"success": False, "message": result["error"]}), 400

    final = result["final"]
    # 2026-11-07 Owner：把本次结论写进案例存证，档案页可看到「上次判了多少」。
    #   只记摘要（分数/档位/最终分来源/实际内核/状态），不写整份 payload；
    #   同一文件重复分析覆盖为最近一次。记录失败不影响分析返回。
    # 2026-12（专业模式）：判读参数一并留痕 —— 档案里能看出这次是默认参数还是调过权重/阈值/超时。
    try:
        storage.record_analysis(image["case_id"], image["filename"], {
            "score": final.get("score"),
            "risk_level": final.get("risk_level"),
            "risk_text": final.get("risk_text"),
            "final_channel": final.get("final_channel"),
            "kernel_used": result.get("kernel_used"),
            "status": final.get("status"),
            "params_used": final.get("params_used"),
            "params_nondefault": final.get("params_nondefault"),
        })
    except Exception:  # noqa: BLE001 —— 档案记录失败不应让分析请求失败
        pass
    img_w, img_h = _pixel_size(Path(image["path"])) if image.get("path") else (None, None)
    payload = {
        "image": dict(
            {k: image[k] for k in ("case_id", "filename", "original_name", "sha256", "size")},
            width=img_w, height=img_h,
        ),
        "kernel": result["kernel"],
        # 2026-09-19 Owner：实际执行的内核（与「用户选择的模式」区分开）——
        #   供结果页/报告页显示「到底跑了什么」，不再靠前端硬编码猜。
        "kernel_used": result.get("kernel_used"),
        # 2026-09-19 Owner：结果解释状态（原始分数与档位不受影响）
        "interpretation": result.get("interpretation"),
        # Issue #209：四类状态提示由后端统一下发，前端只渲染 label/message
        "notices": build_notices(final, result.get("interpretation")),
        "final": final,
        "traditional": result["traditional"],
        "deep": result["deep"],
    }
    if final.get("status") == "failed":
        # 两路皆不可用：无可用结论（§13.4），按失败语义返回，但保留原始输出便于排查
        audit_log.record_http(
            "analyze", case_id=image["case_id"], filename=image["filename"], result="failed",
            detail={"score": final.get("score"), "risk_level": final.get("risk_level") or "",
                    "kernel_used": result.get("kernel_used") or "",
                    "params_nondefault": bool(final.get("params_nondefault"))},
        )
        return jsonify({"success": False, "message": final["conclusion"], "data": payload}), 503
    # 审计：一次成功的分析留一行（分数 / 档位 / 实际内核 / 是否非默认参数）
    audit_log.record_http(
        "analyze", case_id=image["case_id"], filename=image["filename"], result="ok",
        detail={"score": final.get("score"), "risk_level": final.get("risk_level") or "",
                "kernel_used": result.get("kernel_used") or "",
                "params_nondefault": bool(final.get("params_nondefault"))},
    )
    # 2027-01：按密钥计次（唯一计量点）。A 口径 —— 缓存命中不计次（charge 里直接返回）。
    #   · 只有带**有效密钥**的请求才会被门禁写上 `g.api_key`，未带密钥时这里是 None；
    #   · 400/401/403/404/413/429/500/503 都在前面早退或由门禁拦截，不会走到这里；
    #   · 计量写盘失败**不改响应**（客户已经拿到结论），只留一条 warning（不静默）。
    _snap = getattr(g, "api_key", None)
    if isinstance(_snap, dict):
        try:
            _charged = api_keys.charge(_snap["id"], cached=(final.get("source") == "cached"))
        except Exception as exc:  # noqa: BLE001 —— 计次异常绝不能盖掉已完成的结论
            log.warning("[api-key] 计次失败 key=%s: %s", _snap.get("id"), exc)
        else:
            # 写盘失败时 charge 不抛异常、而是返回 success=False —— 这一路也要留痕，
            # 否则「计次没落盘」会静默过去（架构裁定 A2：不改响应，但必须 log.warning）。
            if isinstance(_charged, dict) and not _charged.get("success"):
                log.warning(
                    "[api-key] 计次失败 key=%s: %s（%s）",
                    _snap.get("id"),
                    _charged.get("message") or "计量未落盘",
                    _charged.get("reason") or "unknown",
                )
    return jsonify({"success": True, "data": payload}), 200


@analyze_bp.post("/api/guess_domain")
def api_guess_domain():
    """推测图像域（2026-09-19 新增）：返回推测的域 + 置信度 + 建议内核。

    ★ 设计要点
      1. 只做【推测】，不替用户决定：前端把结果显示给用户、允许修改，
         再带着用户确认后的 kernel 调 /api/analyze。
      2. **完全不碰存储** —— 直接读内存中的上传字节，
         不在 uploads/ 产生任何文件（避免同一张图被存两份）。
      3. 限额读（F21）：最多读 MAX_BYTES + 1 字节，超过 20MB 直接 400（不整份读进内存）。
    """
    f = request.files.get("file")
    if f is None or not f.filename:
        return jsonify({
            "success": False,
            "message": "请选择需要识别的图片（multipart 字段名：file）",
        }), 400
    raw = _read_limited(f)
    if not raw:
        return jsonify({"success": False, "message": "上传内容为空"}), 400
    if len(raw) > storage.MAX_BYTES:
        return jsonify({"success": False, "message": _too_large_message(len(raw))}), 400

    result = domain_guess.guess_bytes(raw)
    if not result.get("available"):
        # 分类器不可用不算错误：返回 200 + available=false，前端静默回退到「默认」
        return jsonify({"success": True, "data": result}), 200
    return jsonify({"success": True, "data": result}), 200


@analyze_bp.get("/api/kernels")
def api_kernels():
    return jsonify({"success": True, "data": {"kernels": analysis.kernels_status()}}), 200


@analyze_bp.get("/api/cache")
def api_cache_stats():
    """查看分析结果缓存现状（条目数 / 占用 / 最近写入）。"""
    return jsonify({"success": True, "data": analysis.cache_stats()}), 200


@analyze_bp.post("/api/cache/clear")
def api_cache_clear():
    """清除分析结果缓存：JSON {"case_id": "..."} 只清该案例，缺省清全部。

    清完后再分析同一张图会走 live 真推理（不再命中缓存）。
    """
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    case_id = body.get("case_id") or request.args.get("case_id") or None
    if case_id is not None and not isinstance(case_id, str):
        return jsonify({"success": False, "message": "case_id 必须是字符串"}), 400

    result = analysis.clear_cache(case_id=case_id)
    if not result["success"]:
        return jsonify(result), 404
    return jsonify(result), 200
