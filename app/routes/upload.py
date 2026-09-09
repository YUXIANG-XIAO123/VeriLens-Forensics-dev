"""上传存证路由（#3 初版）。

接口：POST /api/upload
请求：multipart/form-data，字段名 file（图片文件）
成功：{"success": true, "data": {filename, original_name, sha256, size, saved_path}}
失败：{"success": false, "message": "中文原因"}（HTTP 400）
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from ..services.storage import handle_upload

upload_bp = Blueprint("upload", __name__)


@upload_bp.post("/api/upload")
def api_upload():
    f = request.files.get("file")
    if f is None or not f.filename:
        return jsonify({"success": False, "message": "请选择需要上传的图片文件（multipart 字段名：file）"}), 400
    result = handle_upload(f.read(), f.filename)
    if not result["success"]:
        return jsonify(result), 400
    return jsonify(result), 200
