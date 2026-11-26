"""待复核队列路由（Issue #140 遗留项：把「待复核」从浏览器会话存储改为服务端）。

路由：
    GET    /api/review/queue              列出待复核条目（按更新时间倒序）
    POST   /api/review/queue              加入一条
                                          JSON：case_id, filename, risk_level（必填）
                                                score?, conclusion?, sha256?, original_name?
    DELETE /api/review/queue/<item_id>    移除一条（旧行为，留作兼容）
    POST   /api/review/queue/<id>/review  写入人工复核结论（维持/推翻/无法判断 + 理由 + 复核人）

口径：仅风险档 ∈ {中, 高, 严重} 收录；同一 (case_id, filename) 去重更新 —— 校验在服务层，
      不信任前端过滤。存储见 `app/services/review_store.py`。

统一返回结构：{"success": true, "data": {...}} / {"success": false, "message": "中文原因"}
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from ..services import review_store

review_bp = Blueprint("review", __name__)


@review_bp.get("/api/review/queue")
def api_review_list():
    return jsonify(review_store.list_items()), 200


@review_bp.post("/api/review/queue")
def api_review_add():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"success": False, "message": "请求体应为 JSON 对象"}), 400

    result = review_store.add_item(body)
    if not result["success"]:
        return jsonify(result), 400

    item = result["data"]["item"]
    # 已存在则更新（200），新增则 201 —— 便于前端区分
    status = 200 if result["data"]["action"] == "updated" else 201
    return jsonify(result), status


@review_bp.post("/api/review/queue/<item_id>/review")
def api_review_record(item_id: str):
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({"success": False, "message": "请求体应为 JSON 对象"}), 400
    result = review_store.record_review(
        item_id,
        body.get("decision", ""),
        note=body.get("note", ""),
        reviewer=body.get("reviewer", ""),
    )
    if not result["success"]:
        return jsonify(result), 400 if "结论" in result["message"] else 404
    return jsonify(result), 200


@review_bp.delete("/api/review/queue/<item_id>")
def api_review_remove(item_id: str):
    result = review_store.remove_item(item_id)
    if not result["success"]:
        return jsonify(result), 404
    return jsonify(result), 200
