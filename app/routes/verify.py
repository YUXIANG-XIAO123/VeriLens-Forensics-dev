"""报告存证核验路由（`/verify` 页面自用接口，2027-01-02 第三轮）。

路由：
    POST /verify/api/verify   页面自用核验接口（multipart 或 x-www-form-urlencoded）

口径：
- **不是公开 API**：不进 `/developers` 的 22 条、不进 `/api/health` 的 `api[]`、
  不计 API 密钥额度。`/verify/api/verify` 不以 `/api/` 开头 → 走页面口令门禁
  （未设 `VERILENS_AUTH` 本机开放；设了与 `/batch` `/console` 一样要 Basic）。
- 信封与全站一致：`{"success": true, "data": {...}}` / `{"success": false, "message": "…"}`；
  所有响应带 `Cache-Control: no-store`。
- 上传的 PDF 只读进内存（整包已由全局 `MAX_CONTENT_LENGTH` 24MB 兜住），不落盘、不写审计。
- 服务层逻辑全部在 `app/services/report_attest.py`；本路由只做参数搬运与 HTTP 映射。
"""
from __future__ import annotations

from flask import Blueprint, jsonify, make_response, request

from ..services import report_attest

verify_bp = Blueprint("verify", __name__)


def _resp(result: dict):
    """把服务层结果包成全站信封并统一加 `Cache-Control: no-store`。"""
    if result.get("success"):
        payload = {"success": True, "data": result.get("data")}
    else:
        payload = {"success": False,
                   "message": result.get("message") or report_attest.MSG_INTERNAL}
    resp = make_response(jsonify(payload), int(result.get("status", 200)))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@verify_bp.post("/verify/api/verify")
def api_verify():
    """核验报告编号（可选上传一份 PDF 比对哈希）。"""
    report_id = request.form.get("report_id")
    upload_bytes = None
    part = request.files.get("file")
    if part is not None:
        data = part.read()
        filename = part.filename or ""
        # 浏览器空文件选择器的形态（filename 为空且 0 字节）视为未上传
        if not (filename == "" and len(data) == 0):
            upload_bytes = data
    result = report_attest.verify_report(report_id, upload_bytes=upload_bytes)
    return _resp(result)
