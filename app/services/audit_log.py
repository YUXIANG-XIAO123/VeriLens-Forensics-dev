"""操作审计日志（B1）：append-only JSONL，记「什么时候、谁（来源）、对哪个案例的哪个文件做了什么」。

位置：`uploads/_audit.log`
    —— 与案例存证、待复核队列同层（`uploads/` 在 `.gitignore` 内，不会污染仓库）。
    路径一律经 `storage._resolve_upload_dir()` 在**调用时**解析，测试 monkeypatch 即生效。

格式：每行一个 JSON 对象（UTF-8，`ensure_ascii=False`，紧凑分隔符），**恰好 7 个键**：

    {"ts":"2026-12-31 14:03:11","event":"analyze","actor":"本机","case_id":"default",
     "filename":"IMG_123_20261231_140311_6edd812c.jpg","result":"ok",
     "detail":{"score":70.0,"risk_level":"高","kernel_used":"ui_unet","params_nondefault":false}}

    · `ts`      本地时间 `YYYY-MM-DD HH:MM:SS`（与 review_store / selfcheck / case.json 同口径）
    · `event`   闭集 `EVENTS`，非法值丢弃（返回 success=False，不写文件）
    · `actor`   来源标识（本机 / IP），**不声称是身份**（本服务无登录）；
                设 `VERILENS_AUDIT_ACTOR=local` 可粗化为「本机 / 远端」，不落 IP
    · `case_id` 经 `sanitize_case_id`；`filename` 是归档名（非原始名），空串表示不适用
    · `detail`  事件相关，**值只放标量**（str / num / bool），不放路径、不放整份 payload

可靠性：审计是旁路 —— 写失败（目录不可写 / 磁盘满）**一律吞掉**，只返回 `success=False`，
        **绝不**让业务因审计失败而失败。

轮转：单文件超过 `MAX_BYTES`（2 MiB）→ 改名成 `_audit.log.1`（只留 1 份），再开新文件。

读取：`tail(limit)` 取最近 N 条（新 → 旧），坏行跳过（不因一行坏掉整页）。
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

# 注意：不按名导入 DEFAULT_UPLOAD_DIR —— 否则 monkeypatch.setattr(storage, ...) 会失效。
from .storage import _resolve_upload_dir, sanitize_case_id

# 事件闭集（新增事件必须改这里，别在调用点随手写字符串）
EVENTS = (
    "upload",           # 上传存证
    "analyze",          # 分析（含融合结论）
    "review_add",       # 进待复核队列 / 原地更新
    "review_record",    # 写人工复核结论
    "review_remove",    # 移除条目
    "review_retire",    # 降档（移除 / 标失效）
    "report_generate",  # 生成 PDF 报告
)

LOG_NAME = "_audit.log"
ROTATED_NAME = "_audit.log.1"
MAX_BYTES = 2 * 1024 * 1024   # 单文件上限 2 MiB，超了轮转 1 份
DEFAULT_LIMIT = 50
MAX_TAIL = 200                # 读接口的硬上限

# 本机来源（读写接口都在同一台机器上时，不区分具体端口）
_LOCAL_ADDRS = {"", "127.0.0.1", "::1", "::ffff:127.0.0.1"}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log_path(upload_dir=None) -> Path:
    """审计日志文件路径。"""
    return _resolve_upload_dir(upload_dir) / LOG_NAME


def actor_from(remote_addr=None, forwarded_for=None) -> str:
    """把请求来源转成「谁做的」：本机 / 转发链首段 IP / 直连 IP。

    ★ 这是**来源标识**，不是身份（本服务没有登录）。反向代理在 `X-Forwarded-For`
      里按「客户端, 代理1, 代理2」排列，取首段。
    """
    addr = str(remote_addr or "").strip()
    coarse = os.environ.get("VERILENS_AUDIT_ACTOR", "").strip().lower()
    if coarse == "local":
        # 最小化落盘口径：只记「本机 / 远端」，不记 IP
        return "本机" if addr in _LOCAL_ADDRS else "远端"
    forwarded = ""
    if isinstance(forwarded_for, str) and forwarded_for.strip():
        forwarded = forwarded_for.split(",")[0].strip()
    if forwarded:
        return "本机" if forwarded in _LOCAL_ADDRS else forwarded[:64]
    if addr in _LOCAL_ADDRS:
        return "本机"
    return addr[:64]


def _case_of(case_id) -> str:
    """case_id 规范化：非空走 sanitize_case_id，空串保留空串（表示不适用）。"""
    raw = str(case_id or "").strip()
    if not raw:
        return ""
    return sanitize_case_id(raw)


def _scalar(value):
    """只保留标量（str / int / float / bool / None），其余一律转成截断后的字符串。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, float) and value != value:   # NaN 不落盘
            return None
        return value if not isinstance(value, str) else value[:200]
    return str(value)[:200]


def _clean_detail(detail) -> dict:
    """detail 规整为「键 → 标量」的扁平对象（不嵌套、不放路径）。"""
    if not isinstance(detail, dict):
        return {}
    return {str(k)[:40]: _scalar(v) for k, v in detail.items()}


def _rotate(path: Path) -> None:
    """超上限就轮转：现文件 → `_audit.log.1`（只留 1 份）。任何失败都不影响写入尝试。"""
    try:
        if not path.is_file() or path.stat().st_size <= MAX_BYTES:
            return
        target = path.with_name(ROTATED_NAME)
        try:
            if target.exists():
                target.unlink()
        except OSError:
            pass
        path.replace(target)
    except Exception:  # noqa: BLE001 —— 轮转失败最多是文件大了点
        pass


def record(event: str, *, actor: str = "", case_id: str = "", filename: str = "",
           result: str = "", detail=None, upload_dir=None) -> dict:
    """追加一行审计记录。

    - `event` 不在 `EVENTS` 内 → `{"success": False, "message": ...}`，不写文件；
    - 写成功 → `{"success": True, "data": <那一行 dict>}`；
    - 写失败（目录不可写 / IO 错）→ `{"success": False, "message": "审计写入失败"}`，**不抛异常**。

    调用方可以完全不管返回值 —— 审计失败绝不影响业务。
    """
    if event not in EVENTS:
        return {"success": False, "message": f"未知审计事件：{event}"}

    record_obj = {
        "ts": _now(),
        "event": event,
        "actor": str(actor or "本机")[:64],
        "case_id": _case_of(case_id),
        "filename": str(filename or "")[:255],
        "result": str(result or "")[:32],
        "detail": _clean_detail(detail),
    }
    try:
        path = log_path(upload_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        _rotate(path)
        with path.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(record_obj, ensure_ascii=False, separators=(",", ":")) + "\n")
    except Exception:  # noqa: BLE001 —— 审计是旁路，任何失败都不得影响业务
        return {"success": False, "message": "审计写入失败"}
    return {"success": True, "data": record_obj}


def record_http(event: str, *, case_id: str = "", filename: str = "", result: str = "",
                detail=None, upload_dir=None) -> dict:
    """路由层打点入口：从当前 Flask 请求取来源标识，再交给 `record()`。

    在无请求上下文（单测直调）时退化为「本机」；任何异常都吞掉 —— 打点不得改变响应。
    """
    actor = "本机"
    try:
        from flask import has_request_context, request

        if has_request_context():
            actor = actor_from(request.remote_addr, request.headers.get("X-Forwarded-For"))
    except Exception:  # noqa: BLE001 —— 取不到请求信息就用默认来源
        actor = "本机"
    try:
        return record(event, actor=actor, case_id=case_id, filename=filename,
                      result=result, detail=detail, upload_dir=upload_dir)
    except Exception:  # noqa: BLE001
        return {"success": False, "message": "审计写入失败"}


def tail(limit=DEFAULT_LIMIT, upload_dir=None) -> dict:
    """读最近 `limit` 条（新 → 旧，limit 夹在 1..200）。坏行跳过；文件不存在 → 空列表。"""
    try:
        n = int(limit)
    except (TypeError, ValueError):
        n = DEFAULT_LIMIT
    n = max(1, min(MAX_TAIL, n))

    path = log_path(upload_dir)
    items: list[dict] = []
    try:
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:  # noqa: BLE001 —— 单行损坏不影响整页
                    continue
                if isinstance(rec, dict):
                    items.append(rec)
    except Exception:  # noqa: BLE001
        return {"success": False, "message": "审计日志读取失败"}

    items = items[-n:]
    items.reverse()
    return {"success": True, "data": {"items": items, "count": len(items)}}
