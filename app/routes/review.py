"""待复核队列路由（Issue #140 遗留项：把「待复核」从浏览器会话存储改为服务端）。

路由：
    GET    /api/review/queue              列出待复核条目（按更新时间倒序）
    POST   /api/review/queue              加入一条
                                          JSON：case_id, filename, risk_level（必填）
                                                score?, conclusion?, sha256?, original_name?
    POST   /api/review/queue/sync         按最新检测结论同步（档位 ∈ 中/高/严重 → 入队/更新；
                                          否则 → 降档：未复核移除、已复核标失效）
    DELETE /api/review/queue/<item_id>    移除一条（真正删除，见 review_store.remove_item）
    POST   /api/review/queue/<id>/review  写入人工复核结论（维持/推翻/无法判断 + 理由 + 复核人）

口径：仅风险档 ∈ {中, 高, 严重} 收录；同一张图按 (case_id, sha256) 去重（无指纹退回
      (case_id, filename)）—— 校验在服务层，不信任前端过滤。存储见 `app/services/review_store.py`。

统一返回结构：{"success": true, "data": {...}} / {"success": false, "message": "中文原因"}
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from ..services import audit_log, review_store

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
        audit_log.record_http("review_add", case_id=str(body.get("case_id") or ""),
                              filename=str(body.get("filename") or ""), result="fail", detail={})
        return jsonify(result), 400

    inner = result["data"]
    item = inner["item"]
    audit_log.record_http(
        "review_add", case_id=item.get("case_id"), filename=item.get("filename"),
        result=inner["action"],
        detail={"risk_level": item.get("risk_level") or "", "deduped": inner.get("deduped", 0)},
    )
    # 已存在则更新（200），新增则 201 —— 便于前端区分
    status = 200 if inner["action"] == "updated" else 201
    return jsonify(result), status


@review_bp.post("/api/review/queue/sync")
def api_review_sync():
    """按最新一次检测结论同步队列（前端唯一调用入口）。

    档位 ∈ {中, 高, 严重} → 入队/原地更新（action=added|updated）；
    否则 → 降档处理（action=retired 已移除 / stale 已复核保留并标失效 / noop 队列里没有）。
    请求体不是 JSON 对象 → 400；其余判定一律 200（同步是幂等的后台动作，不因「队列里没有」报错）。
    """
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"success": False, "message": "请求体应为 JSON 对象"}), 400

    result = review_store.sync_item(body)
    if not result["success"]:
        return jsonify(result), 400

    inner = result["data"]
    action = inner.get("action")
    if action in ("added", "updated"):
        item = inner.get("item") or {}
        audit_log.record_http(
            "review_add", case_id=item.get("case_id"), filename=item.get("filename"),
            result=action,
            detail={"risk_level": item.get("risk_level") or "",
                    "deduped": inner.get("deduped", 0)},
        )
    elif action in ("retired", "stale"):
        # 降档：未复核 → 已移除；已复核 → 保留并标失效。两条都留一行审计
        audit_log.record_http(
            "review_retire", case_id=str(body.get("case_id") or ""),
            filename=str(body.get("filename") or ""), result=action,
            detail={"prev_risk_level": inner.get("prev_risk_level") or "",
                    "score": body.get("score")},
        )
    return jsonify(result), 200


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
    item = result["data"]["item"]
    audit_log.record_http(
        "review_record", case_id=item.get("case_id"), filename=item.get("filename"),
        result=str(body.get("decision") or ""),
        detail={"reviewer": str(body.get("reviewer") or "")},
    )
    return jsonify(result), 200


@review_bp.delete("/api/review/queue/<item_id>")
def api_review_remove(item_id: str):
    result = review_store.remove_item(item_id)
    if not result["success"]:
        return jsonify(result), 404
    # 审计：条目已删，只记 id 与「非批量」标记（详情见 detail）
    audit_log.record_http("review_remove", result="removed",
                          detail={"item_id": item_id, "batch": False})
    return jsonify(result), 200
