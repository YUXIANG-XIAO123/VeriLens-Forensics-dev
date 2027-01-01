"""访问门禁（2027-01：口令门禁 + 内测 API 密钥门禁合流）。

一个 `before_request` 里做三件事，顺序**不可调换**（见下）：

    ① 密钥凭证裁决 —— 只要请求带了 `X-API-Key`，就按它自己的状态裁决
       （永远生效，不管有没有设 `VERILENS_AUTH`：无门环境带一把无效密钥也必须 401）；
    ② 额度 429 预检 —— 只在「有效密钥 + POST /api/analyze + 已到放行上限」时触发，
       **不读请求体、不落 uploads/、不推理**；
    ③ 没带密钥（或带了但不属于业务/管理路径）→ 回落到原有的 `VERILENS_AUTH`
       口令门禁，响应体与 `WWW-Authenticate` 一个字不变。

三个必须守住的坑：
    1. 401 的密钥响应**绝不能**带 `WWW-Authenticate`（浏览器会弹原生登录框）。
    2. `authenticate()` 只在真的带了密钥时调用 —— 不带密钥的调用**不读**密钥存储，
       存储损坏对既有集成零影响。
    3. 这里绝不读 `request.form` / `request.files`（会触发 413 与整包读盘），
       401 / 403 / 429 必须在读 body 之前返回。
"""
from __future__ import annotations

from flask import Response, g, jsonify, request

from .services import api_keys

CONSOLE_PREFIX = "/api/console"
# 2027-01（第二轮）：批量送检**不是公开 API** —— 见下方 `_is_business` 的说明。
BATCH_PREFIX = "/api/batch"

# 中文 message（与接口契约逐字一致）
MANAGE_MSG = "密钥不能用于管理接口；请在控制台用页面口令操作。"
INVALID_MSG = "密钥无效。"
REVOKED_MSG = "密钥已撤销，请到控制台重新创建。"
UNAVAILABLE_MSG = "密钥校验暂不可用，请稍后重试。"
NEED_PASSWORD = "需要口令才能访问。"


def _json(payload: dict, status: int):
    """中文 JSON 响应（信封 `{"success": false, "message": "…"}`，无 `code` 字段）。"""
    return jsonify(payload), status


def quota_message(snap: dict) -> str:
    """429 的中文说明（数字不带千分位，便于逐字比对；`quota` 取展示额度、`used` 取有效值）。"""
    return ("本月分析额度已用尽：%s 月度额度 %d 次，已用 %d 次。账期 %s，"
            "下月 1 日（服务器本地时间）自动重置。"
            % (snap.get("plan_name", ""), int(snap.get("quota", 0)),
               int(snap.get("used", 0)), snap.get("period", "")))


def _is_console(path: str) -> bool:
    return path == CONSOLE_PREFIX or path.startswith(CONSOLE_PREFIX + "/")


def _is_batch(path: str) -> bool:
    """批量送检接口（`/batch` 页面的本机接口）：**不是业务 API**，密钥碰不到它。"""
    return path == BATCH_PREFIX or path.startswith(BATCH_PREFIX + "/")


def _is_business(path: str) -> bool:
    """业务 API = `/api/*`（**不含** `/api/console/*` 与 `/api/batch/*`）∪ `/media/*`。

    `/api` 精确路径（302 到 `/developers`）不算；`/static/*`、`/`、`/workbench`、
    `/report`、`/developers`、`/console`、`/batch` 也都不算。

    为什么把 `/api/batch` 也排除（2027-01 裁定）：批量是**本机工作台能力**，不是对外
    接口 —— 不进 `/developers` 的接口清单、不进 `/api/health` 的 `api[]`、不计 API 密钥
    额度。排除出「按密钥裁决」的唯一白名单后，带 `X-API-Key` 的批量请求回到 ③ 口令门禁：
    未设口令 → 放行；设了口令 → 仍要 Basic。**永不认证密钥、永不 `g.api_key`、永不 `charge`**
    —— 不是靠约定，而是那条计次路径对它不可达。
    """
    if path.startswith("/api/"):
        return not (_is_console(path) or _is_batch(path))
    return path.startswith("/media/")


def evaluate(req, user=None, pwd=None):
    """决策表（唯一逻辑）。返回 None 放行，否则返回 Response。"""
    raw = (req.headers.get("X-API-Key") or "").strip()
    path = req.path or ""

    # ① 带密钥访问管理接口：先于 Basic 判断 —— 带正确 Basic 也 403
    if raw and _is_console(path):
        return _json({"success": False, "message": MANAGE_MSG}, 403)

    # ② 带密钥访问业务 API：按密钥自身状态裁决（通过就不再要求口令）
    if raw and _is_business(path):
        state = api_keys.authenticate(raw)
        kind = state.get("status")
        if kind == "unavailable":
            return _json({"success": False, "message": UNAVAILABLE_MSG}, 503)
        if kind == "revoked":
            return _json({"success": False, "message": REVOKED_MSG}, 401)
        if kind != "ok":
            return _json({"success": False, "message": INVALID_MSG}, 401)
        snap = state["key"]
        g.api_key = snap
        g.api_key_id = snap["id"]
        # ②b 额度预检：只对 POST /api/analyze 且已到放行上限（不读 body、不落盘、不推理）
        if (req.method == "POST" and path == "/api/analyze"
                and int(snap["used"]) >= int(snap["hard_cap"])):
            return _json({"success": False, "message": quota_message(snap)}, 429)
        return None

    # ③ 其余（无密钥，或带密钥但路径既不 console 也不 business）→ 原有口令门禁
    if user is None:            # 没设 VERILENS_AUTH：完全开放（本地现状）
        return None
    auth = req.authorization
    if auth and auth.username == user and auth.password == pwd:
        return None
    return Response(
        NEED_PASSWORD,
        401,
        {"WWW-Authenticate": 'Basic realm="VeriLens", charset="UTF-8"'},
    )


def install(app, user=None, pwd=None) -> None:
    """把门禁挂到 app 上（永远安装；是否拦由 `evaluate` 的 ③ 决定）。"""

    @app.before_request
    def _access_guard():
        return evaluate(request, user, pwd)
