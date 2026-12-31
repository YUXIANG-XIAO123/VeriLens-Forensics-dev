"""上传存证与案例管理路由（#3）。

接口：
    POST /api/upload           上传图片（multipart: file，可选 case_id）
    POST /api/cases            创建案例（JSON/form: case_id, label?）
    GET  /api/cases            案例列表
    GET  /api/cases/<case_id>  案例详情（含存证文件列表）

统一返回结构：
    成功：{"success": true, "data": {...}}
    失败：{"success": false, "message": "中文原因"}

2026-11-07 新增：
    GET  /api/cases/<case_id>/same-source  同源版本分组（同图不同篡改 → 各自结论对照）
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from ..services import audit_log
from ..services import same_source
from ..services import storage
from ..services.storage import create_case, get_case, handle_upload, list_cases

upload_bp = Blueprint("upload", __name__)


def _read_limited(file_storage) -> bytes:
    """限额读（F21）：最多读 MAX_BYTES + 1 字节。

    多读 1 字节是为了让 `storage.validate_file` 能以「文件过大（xMB），超过 20MB 限制」
    判掉超限文件 —— 不必先把几十 MB 的请求体整个读进内存。
    """
    return file_storage.read(storage.MAX_BYTES + 1)


def _payload() -> dict:
    """取 JSON 或表单数据（统一按 dict 读取）。"""
    data = request.get_json(silent=True)
    if isinstance(data, dict):
        return data
    return request.form.to_dict()


@upload_bp.post("/api/upload")
def api_upload():
    f = request.files.get("file")
    if f is None or not f.filename:
        return jsonify({"success": False, "message": "请选择需要上传的图片文件（multipart 字段名：file）"}), 400
    case_id = request.form.get("case_id", "default")
    try:
        result = handle_upload(_read_limited(f), f.filename, case_id=case_id)
    except Exception:  # 兜底，避免 500 暴露内部堆栈
        audit_log.record_http("upload", case_id=case_id, result="fail", detail={"reason": "exception"})
        return jsonify({"success": False, "message": "上传处理失败，请稍后重试"}), 500
    if not result["success"]:
        audit_log.record_http("upload", case_id=case_id, result="fail", detail={})
        return jsonify(result), 400
    saved = result["data"]
    # 审计：只记指纹前 12 位与大小（不落整份 payload，不落路径）；写失败不影响返回
    audit_log.record_http(
        "upload",
        case_id=saved.get("case_id"),
        filename=saved.get("filename"),
        result="ok",
        detail={"sha256": str(saved.get("sha256") or "")[:12], "size": saved.get("size")},
    )
    return jsonify(result), 200


@upload_bp.post("/api/cases")
def api_create_case():
    data = _payload()
    case_id = data.get("case_id")
    if not case_id:
        return jsonify({"success": False, "message": "缺少 case_id 参数"}), 400
    label = data.get("label", "")
    return jsonify(create_case(case_id, label=label)), 201


@upload_bp.get("/api/cases")
def api_list_cases():
    return jsonify(list_cases()), 200


@upload_bp.get("/api/cases/<case_id>")
def api_get_case(case_id: str):
    result = get_case(case_id)
    code = 200 if result["success"] else 404
    return jsonify(result), code


@upload_bp.get("/api/cases/<case_id>/same-source")
def api_case_same_source(case_id: str):
    """同源版本分组：同一张原图的多个篡改版本归一组，附各自最近一次结论。

    判定见 `app/services/same_source.py`（尺寸 + pHash + 像素差异率，三条同时满足）。
    纯读操作，不写任何文件。
    """
    detail = get_case(case_id)
    if not detail["success"]:
        return jsonify(detail), 404

    data = detail["data"]
    case_dir = same_source.case_dir_for(case_id)
    files = [
        {
            "filename": f["filename"],
            "path": case_dir / f["filename"],
            "size": f.get("size"),
            "analysis": f.get("analysis"),
        }
        for f in data.get("files", [])
    ]
    result = same_source.list_groups(case_dir, files)
    result["data"]["case_id"] = data["case_id"]
    return jsonify(result), 200
