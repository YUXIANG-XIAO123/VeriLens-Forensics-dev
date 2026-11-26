"""待复核队列的后端存储（Issue #140 遗留项：从浏览器会话存储改为服务端）。

背景：候选稿原实现把「待复核」放在浏览器 `sessionStorage`（刷新即空、跨设备不可见）。
本模块把它落到服务端，供 revamp 工作台的「待复核」分区读写。

存储位置：`uploads/_review_queue.json`
    —— 与案例存证同层；文件名以下划线开头，不会被当成案例目录。

口径（后端为准，不信任前端过滤）：
    · 只收录风险档 ∈ {中, 高, 严重}
    · 同一 (case_id, filename) 只保留一条：重复提交则更新分数 / 档位 / 时间
    · 排序：按 updated_at 倒序（最近分析的排最前）
    · 文件损坏或读取失败 → 返回空列表，**不静默清空**（保留原文件待人工查看）

返回结构沿用 storage 层约定：{"success": bool, "data": ..., "message": "中文原因"}
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

# 注意：不按名导入 DEFAULT_UPLOAD_DIR —— 否则会把值绑定到本模块命名空间，
# 导致测试里 monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", ...) 失效。
from .storage import _resolve_upload_dir, sanitize_case_id

# 收录口径：只有这三档才进待复核队列
REVIEW_LEVELS = ("中", "高", "严重")

QUEUE_NAME = "_review_queue.json"
MAX_ITEMS = 500  # 上限，防止无限增长


def _queue_path(upload_dir=None) -> Path:
    """队列文件路径。"""
    return _resolve_upload_dir(upload_dir) / QUEUE_NAME


def _item_id(case_id: str, filename: str) -> str:
    """条目 id：由 (case_id, filename) 派生，天然去重。"""
    raw = f"{case_id}\x00{filename}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:12]


def _read_queue(path: Path) -> list[dict]:
    """读队列。任何异常（不存在 / 损坏 / 非数组）→ 返回空列表，不清空原文件。"""
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return [x for x in data if isinstance(x, dict)]


def _write_queue(path: Path, items: list[dict]) -> None:
    """原子写：先写临时文件再 replace，避免写一半损坏。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def list_items(upload_dir=None) -> dict:
    """列出待复核条目（按 updated_at 倒序）。"""
    items = _read_queue(_queue_path(upload_dir))
    items.sort(key=lambda x: str(x.get("updated_at") or x.get("added_at") or ""), reverse=True)
    return {"success": True, "data": {"items": items, "count": len(items)}}


def add_item(entry: dict, upload_dir=None) -> dict:
    """加入一条。风险档不在 REVIEW_LEVELS 内 → 拒绝（success=False）。"""
    if not isinstance(entry, dict):
        return {"success": False, "message": "条目格式错误（应为 JSON 对象）"}

    case_id = sanitize_case_id(str(entry.get("case_id") or ""))
    filename = str(entry.get("filename") or "").strip()
    risk_level = str(entry.get("risk_level") or "").strip()

    if not filename:
        return {"success": False, "message": "缺少 filename"}
    if risk_level not in REVIEW_LEVELS:
        return {"success": False,
                "message": f"风险档「{risk_level}」不收进待复核（仅 {' / '.join(REVIEW_LEVELS)}）"}

    score = entry.get("score")
    try:
        score = float(score) if score is not None else None
    except (TypeError, ValueError):
        score = None

    item_id = _item_id(case_id, filename)
    now = _now()

    path = _queue_path(upload_dir)
    items = _read_queue(path)
    existing = None
    for it in items:
        if it.get("id") == item_id:
            existing = it
            break

    item = {
        "id": item_id,
        "case_id": case_id,
        "filename": filename,
        "original_name": entry.get("original_name") or filename,
        "score": score,
        "risk_level": risk_level,
        "conclusion": str(entry.get("conclusion") or ""),
        "sha256": entry.get("sha256") or None,
        "kernel_used": str(entry.get("kernel_used") or ""),  # 点击条目复算时沿用（2026-11-19）
        "kernel_used": str(entry.get("kernel_used") or ""),  # 点击条目复算时沿用（2026-11-19）
        "added_at": (existing or {}).get("added_at") or now,
        "updated_at": now,
    }

    if existing is not None:
        items[items.index(existing)] = item
        action = "updated"
    else:
        items.append(item)
        action = "added"

    # 上限：按 updated_at 倒序保留最近 MAX_ITEMS 条
    if len(items) > MAX_ITEMS:
        items.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
        items = items[:MAX_ITEMS]

    _write_queue(path, items)
    return {"success": True, "data": {"item": item, "action": action, "count": len(items)}}


def remove_item(item_id: str, upload_dir=None) -> dict:
    """按 id 移除（「标记已复核」）。不存在 → success=False。"""
    item_id = str(item_id or "").strip()
    if not item_id:
        return {"success": False, "message": "缺少条目 id"}

    path = _queue_path(upload_dir)
    items = _read_queue(path)
    kept = [x for x in items if x.get("id") != item_id]
    if len(kept) == len(items):
        return {"success": False, "message": f"条目 {item_id} 不在待复核队列中"}
    _write_queue(path, kept)
    return {"success": True, "data": {"removed": item_id, "count": len(kept)}}


def count(upload_dir=None) -> int:
    return len(_read_queue(_queue_path(upload_dir)))


# 复核结论（2026-11-26）：人工复核留痕，不删除条目。
REVIEW_DECISIONS = ("维持", "推翻", "无法判断")


def record_review(item_id: str, decision: str, note: str = "",
                  reviewer: str = "", upload_dir=None) -> dict:
    """写入人工复核结论：维持 / 推翻 / 无法判断 + 理由 + 复核人 + 时间。

    条目保留在队列里（不再用 DELETE 表示「已复核」），便于报告与审计追溯。
    """
    decision = (decision or "").strip()
    if decision not in REVIEW_DECISIONS:
        return {"success": False, "message": "复核结论只能是：%s" % " / ".join(REVIEW_DECISIONS)}
    path = _queue_path(upload_dir)
    items = _read_queue(path)
    for it in items:
        if it.get("id") == item_id:
            now = _now()
            it["review"] = {
                "decision": decision,
                "note": (note or "").strip()[:500],
                "reviewer": (reviewer or "").strip()[:40],
                "at": now,
            }
            it["updated_at"] = now
            _write_queue(path, items)
            return {"success": True, "data": {"item": it}}
    return {"success": False, "message": "条目不存在或已被移除"}
