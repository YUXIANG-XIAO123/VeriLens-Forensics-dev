"""全站运营看板聚合（`/dashboard` 页面自用，2027-01-02 第四轮）。

只读：只调既有服务层的公开读入口 + 只读当前审计日志文件；不写任何数据文件、
不写审计、不跑推理、不计密钥额度、不读图片字节、不算哈希。
纯逻辑，不 import flask（pytest 可直调）。

每块各自 try：失败 → `{"ok": False, "error": "该数据暂不可用"}`，绝不整页 500；
共用读取失败时，共享它的块同时 `ok:false`（这是正确行为，不给「少数的数字」）。

实现要点（与架构方案 §3.2–§3.4 逐字对应）：
- `archive / risk / kernels` 共用一次案例扫描 `_scan_archive()`（同一份快照，三块必一致）；
- `trend / recent` 共用一次审计解析 `_read_audit()`（尾读 4 MiB + 末 20000 行，坏行跳过）；
- 审计字段**读入即裁**（只留 5 个白名单键），`detail / actor / IP` 永不进内存对象；
- 日志只写块名与异常类名 —— 异常 message 常带绝对路径，绝不打全文。
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path

from . import analysis, api_keys, audit_log, batch_jobs, report_attest, review_store, storage

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- 常量（唯一取值，测试按名断言）
MAX_AUDIT_LINES = 20000            # 只保留最近 N 行（超出丢最旧）
MAX_AUDIT_BYTES = 4 * 1024 * 1024  # 尾读上限（轮转阈值 2 MiB 的 2 倍，足够覆盖整份当前文件）
TREND_DAYS = 14                    # 趋势窗口（含今天）
RECENT_LIMIT = 8                   # 最近操作条数
BLOCK_ERROR = "该数据暂不可用"

# 内核 6 桶（固定顺序）。其余（open_vmunet / ai_generated / auto / 空 / 未知 / 非字符串）→ 「其他」
KERNEL_BUCKETS = ("手机截图", "文档与票据", "自然照片", "自然照片（深度模型）", "拼接与合成", "其他")
OTHER_BUCKET = "其他"
_KERNEL_TO_BUCKET = {
    "ui_unet": "手机截图",
    "doc_unet": "文档与票据",
    "daily_image": "自然照片",
    "dfst": "自然照片（深度模型）",
    "traditional": "拼接与合成",
}

# 风险五档（固定顺序，forensics/fusion.py 契约 §6）
RISK_BUCKETS = ("低", "轻度", "中", "高", "严重")

# 审计事件 / 结果闭集 → 中文（未知不回显，落固定兜底句）
EVENT_TEXT = {
    "upload": "上传存证",
    "analyze": "分析",
    "review_add": "加入待复核",
    "review_record": "人工复核",
    "review_remove": "移出待复核",
    "review_retire": "复核降档",
    "report_generate": "生成报告",
}
EVENT_FALLBACK = "其他事件"
RESULT_TEXT = {
    "ok": "成功",
    "failed": "失败",
    "added": "新增",
    "updated": "更新",
    "removed": "移除",
    "retired": "移出",
    "stale": "标记失效",
    "noop": "无变化",
}
RESULT_FALLBACK = "已记录"

# 审计记录只留这 5 个键（读入即裁；detail / actor / IP 永不进内存对象）
_AUDIT_FIELDS = ("ts", "event", "result", "filename", "case_id")

# 待复核队列里按风险档精确计数的三档（与 review_store.REVIEW_LEVELS 同口径，此处只读计数）
_REVIEW_LEVELS = ("严重", "高", "中")

# `_safe_case` 允许的字符（与 storage.sanitize_case_id 同字符集，但不回落 default）
_CASE_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")


class _Unavailable(Exception):
    """块内「来源不可用」信号：共用快照失败 / `success:false` / 结构不对 / 探针失败。

    只作为控制流信号，被 `_block` 兜住；不携带任何 message（避免路径外泄）。
    """


# ---------------------------------------------------------------- 块级容错
def _block(name: str, fn) -> dict:
    """跑一个数据块：成功 → `{"ok": True, "error": "", **data}`；任何异常 → 只有 ok/error。"""
    try:
        data = fn()
    except Exception as exc:  # noqa: BLE001 —— 逐块容错：任何来源异常都只降级该块
        log.warning("[dashboard] 数据块读取失败：%s（%s）", name, type(exc).__name__)
        return {"ok": False, "error": BLOCK_ERROR}
    out = {"ok": True, "error": ""}
    if isinstance(data, dict):
        out.update(data)
    return out


def _shared(loader) -> tuple[bool, object]:
    """共用读取：调一次 `loader()`；异常 → `(False, None)`（共享它的块一起降级）。"""
    try:
        return True, loader()
    except Exception as exc:  # noqa: BLE001 —— 日志只写异常类名（不写 message，避免路径）
        log.warning("[dashboard] 共用读取失败：%s", type(exc).__name__)
        return False, None


def _as_int(value) -> int:
    """安全取整（非法 / None → 0）。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- 脱敏与规整
def mask_archive_name(name) -> str:
    """归档名脱敏：只保留末 3 段下划线片段并加前缀 `…_`；空 / 不足 3 段 → `—`。

    归档名形如 `{原文件名主干}_{YYYYMMDD}_{HHMMSS}_{指纹前8位}{ext}`。原文名主干
    永不下发（审计里的 `filename` 就是归档名，直接显示等于回吐原始文件名）。
    幂等：对 `…_a_b_c.png` 再调一次结果不变。
    """
    if not isinstance(name, str):
        return "—"
    parts = name.strip().split("_")
    if len(parts) < 3:
        return "—"
    tail = parts[-3:]
    if any(not part for part in tail):
        return "—"
    return "…_" + "_".join(tail)


def _pick_audit_fields(rec: dict) -> dict:
    """审计记录读入即裁：只留 5 个白名单键，其余（detail / actor / 未来新增键）立即丢弃。"""
    return {field: rec.get(field) for field in _AUDIT_FIELDS}


def _safe_case(value) -> str:
    """案例标识规整：只留 `[A-Za-z0-9_-]`，去首尾 `_-`，截 64；空 → `""`（不回落 default）。"""
    if not isinstance(value, str):
        return ""
    cleaned = "".join(ch for ch in value if ch in _CASE_CHARS)
    return cleaned.strip("_-")[:64]


# ---------------------------------------------------------------- 只读探针
def _assert_case_meta(case_dir) -> None:
    """`case.json` 可解析性探针（只读）。

    `storage._read_meta` 会把坏 JSON 吞成 `{}`（`get_case` 仍 `success:true`），
    通过公开函数看不出「元信息损坏」；看板要如实报「该数据暂不可用」，
    故在逐案 `get_case` 之前先自己校验一遍：存在就必须能解析成 dict。
    """
    meta_path = Path(case_dir) / storage.META_NAME
    if not meta_path.exists():
        return
    try:
        parsed = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _Unavailable() from exc
    if not isinstance(parsed, dict):
        raise _Unavailable()


def _assert_queue_readable(path) -> None:
    """待复核队列可读性探针（只读）。

    `review_store._read_queue` 对坏文件静默返回空列表（`list_items` 仍 `success:true`），
    看板不能把「文件损坏」显示成「队列为空」，故先自己校验：存在就必须是 JSON 数组。
    """
    queue_path = Path(path)
    if not queue_path.exists():
        return
    try:
        parsed = json.loads(queue_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _Unavailable() from exc
    if not isinstance(parsed, list):
        raise _Unavailable()


# ---------------------------------------------------------------- 案例扫描（archive / risk / kernels 共用）
def _scan_archive(root: Path) -> dict:
    """一次扫描读完全部案例 → 一份快照供 archive / risk / kernels 三块共用。

    任何结构不符 / 读取失败一律 `raise _Unavailable()`（整组降级，不做「跳过坏案例
    继续出数的静默少数」）。
    """
    listed = storage.list_cases(upload_dir=root)
    if not isinstance(listed, dict) or not listed.get("success"):
        raise _Unavailable()
    data = listed.get("data")
    if not isinstance(data, dict):
        raise _Unavailable()
    cases = data.get("cases")
    if not isinstance(cases, list):
        raise _Unavailable()

    files_total = 0
    analyzed = 0
    risk = {level: 0 for level in RISK_BUCKETS}
    unrated = 0
    kernels = {label: 0 for label in KERNEL_BUCKETS}

    for entry in cases:
        if not isinstance(entry, dict):
            raise _Unavailable()
        case_id = entry.get("case_id")
        if not isinstance(case_id, str) or not case_id:
            raise _Unavailable()
        # `get_case` 以 sanitize_case_id 结果寻址；目录名不能往返 → 无法读取该案例
        if storage.sanitize_case_id(case_id) != case_id:
            raise _Unavailable()
        _assert_case_meta(root / case_id)
        detail = storage.get_case(case_id, upload_dir=root)
        if not isinstance(detail, dict) or not detail.get("success"):
            raise _Unavailable()
        payload = detail.get("data")
        if not isinstance(payload, dict):
            raise _Unavailable()
        case_files = payload.get("files")
        if not isinstance(case_files, list):
            raise _Unavailable()

        for item in case_files:
            if not isinstance(item, dict):
                raise _Unavailable()
            files_total += 1
            record = item.get("analysis")
            # 已分析 = 磁盘上仍存在、且在档案里有最近一次分析摘要的文件数
            if not isinstance(record, dict):
                continue
            analyzed += 1
            level = record.get("risk_level")
            if isinstance(level, str) and level in risk:
                risk[level] += 1
            else:
                unrated += 1
            provider = record.get("kernel_used")
            bucket = _KERNEL_TO_BUCKET.get(provider) if isinstance(provider, str) else None
            kernels[bucket or OTHER_BUCKET] += 1

    return {
        "cases": len(cases),
        "files": files_total,
        "analyzed": analyzed,
        "risk": risk,
        "unrated": unrated,
        "kernels": kernels,
    }


def _read_archive(shared) -> dict:
    ok, snapshot = shared
    if not ok or not isinstance(snapshot, dict):
        raise _Unavailable()
    return {
        "cases": _as_int(snapshot.get("cases")),
        "files": _as_int(snapshot.get("files")),
        "analyzed": _as_int(snapshot.get("analyzed")),
    }


def _read_risk(shared) -> dict:
    ok, snapshot = shared
    if not ok or not isinstance(snapshot, dict):
        raise _Unavailable()
    counts = snapshot.get("risk")
    if not isinstance(counts, dict):
        raise _Unavailable()
    buckets = [{"level": level, "count": _as_int(counts.get(level))} for level in RISK_BUCKETS]
    return {
        "total": sum(item["count"] for item in buckets),
        "unrated": _as_int(snapshot.get("unrated")),
        "buckets": buckets,
    }


def _read_kernels(shared) -> dict:
    ok, snapshot = shared
    if not ok or not isinstance(snapshot, dict):
        raise _Unavailable()
    counts = snapshot.get("kernels")
    if not isinstance(counts, dict):
        raise _Unavailable()
    buckets = [{"label": label, "count": _as_int(counts.get(label))} for label in KERNEL_BUCKETS]
    return {"total": sum(item["count"] for item in buckets), "buckets": buckets}


# ---------------------------------------------------------------- 审计日志（trend / recent 共用）
def _tail_text(path, max_bytes: int) -> str:
    """只读尾读：从文件尾最多读 `max_bytes` 字节（超出丢最旧），截断的半行整行丢弃。"""
    target = Path(path)
    size = target.stat().st_size
    limit = max(0, _as_int(max_bytes))
    start = size - limit if size > limit else 0
    with target.open("rb") as fp:
        if start > 0:
            fp.seek(start, os.SEEK_SET)
        chunk = fp.read()
    if start > 0:
        cut = chunk.find(b"\n")
        chunk = chunk[cut + 1:] if cut >= 0 else b""
    return chunk.decode("utf-8", errors="replace")


def _read_audit(root: Path) -> list[dict]:
    """解析当前 `_audit.log`（只读当前文件，不读 `.1`；坏行 / 非对象跳过）。"""
    path = audit_log.log_path(root)
    if not path.is_file():
        return []
    text = _tail_text(path, MAX_AUDIT_BYTES)
    records = []
    for line in text.splitlines()[-MAX_AUDIT_LINES:]:
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        if not isinstance(parsed, dict):
            continue
        records.append(_pick_audit_fields(parsed))
    return records


def _read_trend(shared, stamp: datetime) -> dict:
    ok, records = shared
    if not ok or not isinstance(records, list):
        raise _Unavailable()
    today = stamp.date()
    days = [today - timedelta(days=TREND_DAYS - 1 - index) for index in range(TREND_DAYS)]
    counts = {day.isoformat(): 0 for day in days}
    for record in records:
        if not isinstance(record, dict) or record.get("event") != "analyze":
            continue
        ts = record.get("ts")
        if not isinstance(ts, str) or len(ts) < 10:
            continue
        day = ts[:10]
        if day in counts:            # 窗口外 / 未来日自动排除
            counts[day] += 1
    buckets = [{"date": day.isoformat(), "count": counts[day.isoformat()]} for day in days]
    return {
        "window_days": TREND_DAYS,
        "start": days[0].isoformat(),
        "end": days[-1].isoformat(),
        "total": sum(item["count"] for item in buckets),
        "buckets": buckets,
    }


def _read_recent(shared) -> dict:
    ok, records = shared
    if not ok or not isinstance(records, list):
        raise _Unavailable()
    items = []
    for record in reversed(records):     # 文件追加顺序即时间顺序，倒序即新 → 旧
        if len(items) >= RECENT_LIMIT:
            break
        if not isinstance(record, dict):
            continue
        ts = record.get("ts")
        if not isinstance(ts, str) or not ts:
            continue
        event = record.get("event")
        result = record.get("result")
        items.append({
            "ts": ts[:19],
            "event": EVENT_TEXT.get(event, EVENT_FALLBACK) if isinstance(event, str) else EVENT_FALLBACK,
            "result": RESULT_TEXT.get(result, RESULT_FALLBACK) if isinstance(result, str) else RESULT_FALLBACK,
            "target": mask_archive_name(record.get("filename")),
            "case": _safe_case(record.get("case_id")),
        })
    return {"items": items}


# ---------------------------------------------------------------- 运行与接入（5 张卡）
def _read_review(root: Path) -> dict:
    _assert_queue_readable(root / review_store.QUEUE_NAME)
    listed = review_store.list_items(upload_dir=root)
    if not isinstance(listed, dict) or not listed.get("success"):
        raise _Unavailable()
    data = listed.get("data")
    if not isinstance(data, dict):
        raise _Unavailable()
    items = data.get("items")
    if not isinstance(items, list):
        raise _Unavailable()
    counts = {level: 0 for level in _REVIEW_LEVELS}
    reviewed = 0
    stale = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        level = item.get("risk_level")
        if isinstance(level, str) and level in counts:
            counts[level] += 1
        if isinstance(item.get("review"), dict):
            reviewed += 1
        if item.get("stale") is True:
            stale += 1
    return {
        "total": len(items),
        "severe": counts["严重"],
        "high": counts["高"],
        "medium": counts["中"],
        "reviewed": reviewed,
        "stale": stale,
    }


def _read_reports(out_dir) -> dict:
    directory = report_attest._dir(out_dir)
    if not directory.exists():
        return {"pdfs": 0, "attested": 0, "legacy": 0}
    if not directory.is_dir():
        raise _Unavailable()
    pdf_ids = set()
    record_ids = set()
    for entry in directory.iterdir():
        name = entry.name
        try:
            if not entry.is_file():
                continue
        except OSError as exc:
            raise _Unavailable() from exc
        if name.endswith(".pdf") and report_attest.ID_RE.match(name[:-4]):
            pdf_ids.add(name[:-4])
        elif name.endswith(".json") and report_attest.ID_RE.match(name[:-5]):
            record_ids.add(name[:-5])
    return {
        "pdfs": len(pdf_ids),
        "attested": len(record_ids),
        "legacy": len(pdf_ids - record_ids),
    }


def _read_api(root: Path) -> dict:
    listed = api_keys.list_keys(upload_dir=root)
    if not isinstance(listed, dict) or not listed.get("success"):
        raise _Unavailable()          # 存储损坏 → 本块降级（不透传原始 message）
    data = listed.get("data")
    if not isinstance(data, dict):
        raise _Unavailable()
    summary = data.get("summary")
    if not isinstance(summary, dict):
        raise _Unavailable()
    return {
        "period": str(data.get("period") or ""),
        "active": _as_int(summary.get("active_keys")),
        "revoked": _as_int(summary.get("revoked_keys")),
        "used": _as_int(summary.get("total_used")),
        "est_cost": float(summary.get("total_est_cost") or 0.0),
    }


def _read_batch(root: Path) -> dict:
    listed = batch_jobs.list_jobs(upload_dir=root)
    if not isinstance(listed, dict) or not listed.get("success"):
        raise _Unavailable()
    data = listed.get("data")
    if not isinstance(data, dict):
        raise _Unavailable()
    jobs = data.get("jobs")
    if not isinstance(jobs, list):
        raise _Unavailable()
    active = done = interrupted = failed_items = 0
    for job in jobs:
        if not isinstance(job, dict):
            continue
        state = job.get("state")
        if state in ("queued", "running"):
            active += 1
        elif state == "done":
            done += 1
        elif state == "interrupted":
            interrupted += 1
        counts = job.get("counts")
        if isinstance(counts, dict):
            failed_items += _as_int(counts.get("failed"))
    return {
        "jobs": len(jobs),
        "active": active,
        "done": done,
        "interrupted": interrupted,
        "failed_items": failed_items,
    }


def _read_runtime() -> dict:
    items = analysis.kernels_status()
    if not isinstance(items, list):
        raise _Unavailable()
    ready = sum(1 for item in items if isinstance(item, dict) and item.get("available") is True)
    return {"ready": int(ready), "total": int(len(items))}


# ---------------------------------------------------------------- 汇总入口
def build_overview(upload_dir=None, out_dir=None, now=None) -> dict:
    """一屏总览（= `GET /dashboard/api/overview` 的 `data` 体，不含外层 success）。

    `upload_dir` / `out_dir` / `now` 仅测试注入：默认分别走 `storage._resolve_upload_dir`、
    `report_attest.DEFAULT_OUT_DIR`、`datetime.now()`。返回 11 个顶层键且顺序固定：
    `generated_at, archive, risk, kernels, trend, review, reports, api, batch, runtime, recent`。
    """
    stamp = now if isinstance(now, datetime) else datetime.now()
    root = storage._resolve_upload_dir(upload_dir)
    archive_shared = _shared(lambda: _scan_archive(root))
    audit_shared = _shared(lambda: _read_audit(root))
    return {
        "generated_at": stamp.strftime("%Y-%m-%d %H:%M:%S"),
        "archive": _block("archive", lambda: _read_archive(archive_shared)),
        "risk": _block("risk", lambda: _read_risk(archive_shared)),
        "kernels": _block("kernels", lambda: _read_kernels(archive_shared)),
        "trend": _block("trend", lambda: _read_trend(audit_shared, stamp)),
        "review": _block("review", lambda: _read_review(root)),
        "reports": _block("reports", lambda: _read_reports(out_dir)),
        "api": _block("api", lambda: _read_api(root)),
        "batch": _block("batch", lambda: _read_batch(root)),
        "runtime": _block("runtime", _read_runtime),
        "recent": _block("recent", lambda: _read_recent(audit_shared)),
    }
