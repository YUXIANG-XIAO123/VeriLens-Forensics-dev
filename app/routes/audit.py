"""操作审计日志路由（B1）：只读查询。

路由：
    GET /api/audit?limit=N   最近 N 条操作记录（新 → 旧；limit 默认 50，夹在 1..200）

只读，不写任何文件（写入发生在各业务路由里，见 `app/services/audit_log.py`）。
统一返回结构：{"success": true, "data": {"items": [...], "count": N}}。
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from ..services import audit_log

audit_bp = Blueprint("audit", __name__)


@audit_bp.get("/api/audit")
def api_audit_list():
    """最近 N 条操作记录。limit 缺失 / 非法 → 用默认 50；超范围由服务层夹到 1..200。"""
    raw = request.args.get("limit")
    limit = audit_log.DEFAULT_LIMIT
    if raw not in (None, ""):
        try:
            limit = int(str(raw).strip())
        except (TypeError, ValueError):
            limit = audit_log.DEFAULT_LIMIT
    result = audit_log.tail(limit)
    return jsonify(result), 200
