"""鉴定报告路由（#8）：报告页面 + 生成 PDF + 浏览器下载。

路由：
    GET  /report                         报告页面（含送检原图、证据图、结论；页面自行调 /api/analyze）
    POST /api/report/generate            JSON：分析结果（`/api/analyze` 的 data 或裸 final dict）
                                         → 生成 PDF 到 outputs/reports/，返回报告编号与下载地址
                                         缺 image 时仍生成，但编号后缀为 noimg（无图标记）且报告内
                                         显式标注降级（Issue #135：不静默产出缺证据的报告）
    GET  /api/report/download/<id>       下载报告（附件）
    GET  /api/report/download?report_id= 同上（查询参数写法，便于前端拼链接）

统一返回结构：{"success": true, "data": {...}} / {"success": false, "message": "中文原因"}
报告内容与口径见 `app/services/report_generator.py`。
"""
from __future__ import annotations

import os

from flask import Blueprint, jsonify, render_template, request, send_file, send_from_directory

from forensics.kernels.base import redact_paths

from ..services import audit_log
from ..services import report_generator as reports

report_bp = Blueprint("report", __name__)

_REVAMP_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "revamp")


@report_bp.get("/report")
def report_page():
    """鉴定报告页面（前端页面；数据由页面按 query 参数自行请求 /api/analyze）。

    VERILENS_FRONTEND=revamp 时走改版候选稿（PR #143），否则走主线模板。
    """
    from ..app import frontend_is_revamp

    if frontend_is_revamp():
        return send_from_directory(_REVAMP_DIR, "report.html")
    return render_template("report.html")


@report_bp.get("/main/report")
def main_report_page():
    """强制主线报告页（revamp 页面「返回主线」用；不受开关影响）。"""
    return render_template("report.html")


def _analysis_from_request() -> dict:
    """取请求里的分析结果：支持 {"final": {...}, ...} 或直接传 final dict。"""
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


@report_bp.post("/api/report/generate")
def api_report_generate():
    analysis = _analysis_from_request()
    if not analysis:
        return jsonify({
            "success": False,
            "message": "缺少分析结果（请提交 /api/analyze 返回的 data，或至少包含 final 字段）",
        }), 400

    image = analysis.get("image") if isinstance(analysis.get("image"), dict) else None
    result = reports.generate_report(analysis, image=image)
    case_id = (image or {}).get("case_id") or ""
    filename = (image or {}).get("filename") or ""
    if not result["success"]:
        audit_log.record_http("report_generate", case_id=case_id, filename=filename,
                              result="fail", detail={})
        return jsonify(result), 500

    data = result["data"]
    data["download_url"] = f"/api/report/download/{data['report_id']}"
    # R-2：对外不吐部署绝对路径（`generate_report` 的返回值保持原样，服务层/单测仍可用它读 PDF）。
    if isinstance(data.get("path"), str):
        data["path"] = redact_paths(data["path"])
    audit_log.record_http("report_generate", case_id=case_id, filename=filename, result="ok",
                          detail={"report_id": data["report_id"]})
    return jsonify({"success": True, "data": data}), 201


@report_bp.get("/api/report/download")
def api_report_download_query():
    report_id = request.args.get("report_id", "")
    return _download(report_id)


@report_bp.get("/api/report/download/<report_id>")
def api_report_download(report_id: str):
    return _download(report_id)


def _download(report_id: str):
    if not report_id:
        return jsonify({"success": False, "message": "缺少报告编号（report_id）"}), 400
    path = reports.find_report(report_id)
    if path is None:
        return jsonify({"success": False, "message": f"报告 {report_id} 不存在"}), 404
    # 2026-12-05：加 ?inline=1 —— 部分环境「下载」会被浏览器拦（另存对话框被忽略即取消），
    #   提供直接在新标签阅读 PDF 的兜底路径。
    inline = request.args.get("inline") == "1"
    return send_file(path, mimetype="application/pdf", as_attachment=not inline,
                     download_name=f"VeriLens鉴定报告_{report_id}.pdf")
