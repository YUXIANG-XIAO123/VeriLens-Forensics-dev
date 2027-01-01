"""API 控制台管理接口（内测，2027-01）：密钥的列出 / 创建 / 撤销。

    GET  /api/console/keys                    列出全部密钥 + 本月概览合计
    POST /api/console/keys                    创建一把密钥（**明文只在这一条响应里出现一次**）
    POST /api/console/keys/<key_id>/revoke    撤销一把密钥（幂等）

鉴权不在本蓝图里做：`app/api_key_guard.py` 的 `before_request` 是唯一策略点
（带 `X-API-Key` 访问本蓝图一律 403；没带密钥时沿用页面口令门禁）。

响应一律 `Cache-Control: no-store`（含带明文的 201）。错误信封只有
`{"success": false, "message": "…"}`，没有 `code` 字段；服务层的 `reason`
只用来选状态码，**不透传**给客户端。
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from ..services import api_keys

console_bp = Blueprint("console_api", __name__)

# 服务层 reason → HTTP 状态码
_STATUS = {
    "invalid_name": 400,
    "invalid_note": 400,
    "invalid_plan": 400,
    "duplicate": 409,
    "too_many": 409,
    "not_found": 404,
    "store_unavailable": 503,
    "write_failed": 500,
}


@console_bp.after_request
def _no_store(resp):
    """密钥面无缓存：列表、创建（含明文）、撤销的响应都不许被浏览器或代理缓存。"""
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _fail(res: dict):
    """服务层失败 → `{"success": false, "message": …}` + 对应状态码（不透传 reason）。"""
    status = _STATUS.get(res.get("reason"), 500)
    return jsonify({"success": False, "message": res.get("message") or "服务暂时不可用"}), status


@console_bp.get("/api/console/keys")
def get_keys():
    """列出密钥与本月概览。存储损坏 → 503（原文件未被改动）。"""
    res = api_keys.list_keys()
    if not res.get("success"):
        return _fail(res)
    return jsonify({"success": True, "data": res["data"]}), 200


@console_bp.post("/api/console/keys")
def post_keys():
    """创建密钥。201 的 `data.key` 是全系统唯一一次出现明文的地方。

    请求体不是 JSON 对象时按「名称非法」处理（同一个 400 文案，不单独造分支）。
    """
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        body = {}
    res = api_keys.create_key(
        name=body.get("name"),
        note=body.get("note", ""),
        plan=body.get("plan", ""),
    )
    if not res.get("success"):
        return _fail(res)
    return jsonify({"success": True, "data": res["data"]}), 201


@console_bp.post("/api/console/keys/<key_id>/revoke")
def post_revoke(key_id: str):
    """撤销密钥。已撤销再撤 → 200 幂等（`revoked_at` 不刷新）；不存在的 id → 404。"""
    res = api_keys.revoke_key(key_id)
    if not res.get("success"):
        return _fail(res)
    return jsonify({"success": True, "data": res["data"]}), 200
