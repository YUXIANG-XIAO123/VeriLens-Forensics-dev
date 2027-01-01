"""批量送检接口（2027-01 第二轮）：提交 / 列表 / 详情 / CSV 导出。

    POST /api/batch/jobs                        multipart：files（同名 1–10 次）+ kernel（可选）
    GET  /api/batch/jobs                        最近 10 条批次摘要（新 → 旧，不含 items）
    GET  /api/batch/jobs/<job_id>               单个批次详情（含 items；读取时做中断校正）
    GET  /api/batch/jobs/<job_id>/export.csv    导出本批 CSV（UTF-8 BOM + CRLF）

三件事在别处已经定了，这里只是照做：
    · **不是公开 API**：不进 `/developers` 的接口清单、不进 `/api/health` 的 `api[]`、
      不计 API 密钥额度（`api_key_guard._is_business` 已把 `/api/batch` 排除，
      带 `X-API-Key` 也按页面口令门禁走）。
    · **请求体上限沿用 24MB**（`app.MAX_CONTENT_LENGTH` 不动）：整批过大由 Flask 提前
      拦成 413，正文就是 `app.TOO_LARGE_MESSAGE`。
    · **错误信封只有 `{"success": false, "message": "…"}`**，没有 `code` 字段；
      服务层的 `reason` 只用来选状态码，**不透传**给客户端。

视图很薄：解析 multipart → 调 `services.batch_jobs` → 包信封 / 映射状态码。
全部业务在 `app/services/batch_jobs.py`（pytest 可直调服务层，不依赖 Flask 上下文）。
"""
from __future__ import annotations

from flask import Blueprint, Response, jsonify, request

from ..services import batch_jobs

batch_bp = Blueprint("batch", __name__)

# 服务层 reason → HTTP 状态码
_STATUS = {
    "no_files": 400,
    "too_many": 400,
    "bad_kernel": 400,
    "nothing": 400,
    "not_found": 404,
    "not_finished": 409,
    "queue_full": 429,
    "save_failed": 500,
    "corrupt": 503,
}


def _fail(res: dict):
    """服务层失败 → `{"success": false, "message": …}` + 对应状态码（不透传 reason）。"""
    status = _STATUS.get(str(res.get("reason")), 500)
    return jsonify({"success": False, "message": res.get("message") or "服务暂时不可用"}), status


def _read_parts() -> list[dict]:
    """取同名 multipart 字段 `files`，按出现顺序整份读取每张字节。

    整份读（不截到 `MAX_BYTES + 1`）：整包已被 `MAX_CONTENT_LENGTH = 24MB` 兜住，
    读全了超限项才能报**真实大小**（`文件过大（21.0MB），超过 20MB 限制`）。
    这一步（连同 `request.form`）也是 413 的触发点。
    """
    parts: list[dict] = []
    for item in request.files.getlist("files"):
        name = item.filename or ""
        if not name:
            continue
        parts.append({"name": name, "data": item.read()})
    return parts


@batch_bp.post("/api/batch/jobs")
def api_batch_submit():
    """受理一批送检：成功 `202`（`data.job.state == "queued"`），失败按 §5.2 的中文原因。"""
    parts = _read_parts()
    kernel = request.form.get("kernel") or "auto"
    res = batch_jobs.submit_job(parts, kernel=kernel)
    if not res.get("success"):
        return _fail(res)
    return jsonify({"success": True, "data": res["data"]}), 202


@batch_bp.get("/api/batch/jobs")
def api_batch_list():
    """最近 10 条批次摘要（新 → 旧）。记录损坏 → 503（原文件未被改动）。"""
    res = batch_jobs.list_jobs()
    if not res.get("success"):
        return _fail(res)
    return jsonify({"success": True, "data": res["data"]}), 200


@batch_bp.get("/api/batch/jobs/<job_id>")
def api_batch_detail(job_id: str):
    """单个批次详情（含每张的状态与结果字段）。不存在 / id 非法 → 404。"""
    res = batch_jobs.get_job(job_id)
    if not res.get("success"):
        return _fail(res)
    return jsonify({"success": True, "data": res["data"]}), 200


@batch_bp.get("/api/batch/jobs/<job_id>/export.csv")
def api_batch_export(job_id: str):
    """导出本批 CSV（`text/csv; charset=utf-8`，正文以 UTF-8 BOM 开头）。

    `Content-Disposition` 同时给 ASCII 兜底名与 `filename*=UTF-8''…`：
    只给中文裸名会让部分客户端乱码，只给 ASCII 又丢了用户能看懂的文件名。
    """
    res = batch_jobs.export_csv(job_id)
    if not res.get("success"):
        return _fail(res)
    data = res["data"]
    disposition = ("attachment; filename=\"%s\"; filename*=UTF-8''%s"
                   % (data["ascii_name"], data["quoted"]))
    resp = Response(data["body"], mimetype="text/csv")
    resp.headers["Content-Type"] = "text/csv; charset=utf-8"
    resp.headers["Content-Disposition"] = disposition
    return resp
