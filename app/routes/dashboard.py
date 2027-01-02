"""运营看板路由（`/dashboard` 页面自用接口，2027-01-02 第四轮）。

路由：
    GET /dashboard/api/overview   一屏总览（10 块，只读聚合）

口径：
- **不是公开 API**：不进 `/developers` 的 22 条、不进 `/api/health` 的 `api[]`、
  不计 API 密钥额度、不写审计。路径不以 `/api/` 开头 → 走页面口令门禁
  （未设 `VERILENS_AUTH` 本机开放；带 `X-API-Key` 与本机页面其它接口一样不被认证）。
- 信封与全站一致：`{"success": true, "data": {...}}`；所有响应 `Cache-Control: no-store`。
- 单块失败仍是 200 + `success:true`（块内 `ok:false`）；只有服务层抛未预期异常才 500
  固定中文句，且不吐异常文本 / 路径。
- 只读：不写任何存储、不写审计、不跑推理。
"""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify, make_response

from ..services import dashboard as dashboard_service

log = logging.getLogger(__name__)

dashboard_bp = Blueprint("dashboard", __name__)

MSG_SUMMARY_FAILED = "看板数据汇总失败，请稍后重试。"


def _json(payload: dict, status: int, headers: dict | None = None):
    """统一出口：JSON 信封 + `Cache-Control: no-store`（含 500 兜底）。"""
    resp = make_response(jsonify(payload), status)
    resp.headers["Cache-Control"] = "no-store"
    for key, value in (headers or {}).items():
        resp.headers[key] = value
    return resp


@dashboard_bp.get("/dashboard/api/overview")
def api_overview():
    """一屏总览：一次请求读完全部来源，按块容错。"""
    try:
        data = dashboard_service.build_overview()
    except Exception as exc:  # noqa: BLE001 —— 兜底：不吐异常文本与路径
        log.warning("[dashboard] 汇总失败：%s", type(exc).__name__)
        return _json({"success": False, "message": MSG_SUMMARY_FAILED}, 500)
    return _json({"success": True, "data": data}, 200)
