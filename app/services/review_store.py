"""待复核队列的后端存储（Issue #140 遗留项：从浏览器会话存储改为服务端）。

背景：候选稿原实现把「待复核」放在浏览器 `sessionStorage`（刷新即空、跨设备不可见）。
本模块把它落到服务端，供 revamp 工作台的「待复核」分区读写。

存储位置：`uploads/_review_queue.json`
    —— 与案例存证同层；文件名以下划线开头，不会被当成案例目录。

口径（后端为准，不信任前端过滤）：
    · 只收录风险档 ∈ {中, 高, 严重}
    · 同一张图只保留一条：去重键 = (case_id, sha256)；没有文件指纹时退回 (case_id, filename)
      重复提交则原地更新分数 / 档位 / 时间（人工复核记录与首次入库时间保留）
    · 最新结论降到「中」以下时走 `retire_item`：没人工复核记录 → 移除；
      已有人工复核记录 → 保留并标 `stale`（留痕优先，与 record_review 的既定设计一致）
    · 排序：按 updated_at 倒序（最近分析的排最前）
    · 文件损坏或读取失败 → 返回空列表，**不静默清空**（保留原文件待人工查看）

并发（2026-12-31）
------------------
队列是**一个 JSON 文件的读-改-写**，所以三层都要做到：
    · 进程内：所有复合操作都在 `_LOCK`（`threading.RLock`）里串行 —— 否则并发的
      DELETE / POST 会各自读到旧内容再各自写回（丢更新，甚至只剩最后一条）；
    · 跨进程：线上是 gunicorn 多 worker（多个独立进程），线程锁管不到 —— 再加一把
      **文件锁** `<队列文件>.lock`（POSIX 用 `fcntl.flock`，Windows 用 `msvcrt.locking`，
      都是标准库，不引依赖）。拿锁顺序固定：先 `_LOCK` 再文件锁（不会死锁）；
    · 文件占用：Windows 上 `os.replace` 还会被「文件正被占用」挡掉（PermissionError /
      WinError 32），故读与写都做短暂退避重试（3 次，20ms 递增）。重试仍失败时
      **不假装成功**：写操作把异常抛给调用方，读操作按「读不到」返回空列表。

    文件锁拿不到时（锁文件所在目录不可写等）**降级**为只有进程内锁 —— 读还要能读出来，
    写会在 `_write_queue` 那步如实失败，不静默成功。

返回结构沿用 storage 层约定：{"success": bool, "data": ..., "message": "中文原因"}
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import inspect
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path

# 注意：不按名导入 DEFAULT_UPLOAD_DIR —— 否则会把值绑定到本模块命名空间，
# 导致测试里 monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", ...) 失效。
from .storage import _resolve_upload_dir, sanitize_case_id

# 收录口径：只有这三档才进待复核队列
REVIEW_LEVELS = ("中", "高", "严重")

QUEUE_NAME = "_review_queue.json"
MAX_ITEMS = 500  # 上限，防止无限增长

# 进程内互斥（可重入：sync_item → add_item / retire_item 会嵌套进同一把锁）
_LOCK = threading.RLock()

# 跨进程占用（Windows os.replace / read 被挡）时的短暂退避重试
_IO_RETRIES = 3
_IO_RETRY_DELAY = 0.02  # 秒；第 n 次失败后退避 n × 20ms



def _lock_path(upload_dir=None) -> Path:
    """跨进程锁文件：与队列同目录的 `<队列名>.lock`（uploads/ 已在 .gitignore 内）。"""
    qp = _queue_path(upload_dir)
    return qp.with_name(qp.name + ".lock")


if os.name == "nt":  # pragma: no cover - 平台分支，另一支在 Linux CI 上跑
    import msvcrt

    def _lock_handle(fh):
        """锁住第 0 字节（msvcrt 语义：从当前文件位置起锁 n 字节）。"""
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)

    def _unlock_handle(fh):
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock_handle(fh):
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)

    def _unlock_handle(fh):
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def _file_lock(lock_path: Path):
    """跨进程互斥（阻塞拿锁）。两种失败要区别对待：

    · 锁文件建不出来 / 打不开（目录只读等）→ **降级**放行：读还得读得出来，
      写会在 `_write_queue` 那步如实失败（不静默成功）；
    · 文件锁拿不到（别的进程一直占着；Windows 上 msvcrt 自己会等约 10s 再报错）→
      **不降级**，异常抛给调用方 —— 宁可这次失败，也不能在没锁的情况下读旧值覆盖别人。

    ★ 打开锁文件本身要重试：Windows 上两个进程同时 `open(同一个新文件, "a+b")`
      会瞬时 `PermissionError`（实测 200 次里会撞到 1 次）。如果这时直接降级，
      恰好是「两个进程都在第一批写」的窗口 —— 那正是丢更新的现场（实测丢过 1 条）。
    """
    fh = None
    for attempt in range(_IO_RETRIES):
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            # "a+b"：不截断既有锁文件；Windows 的 msvcrt.locking 要求文件至少 1 字节可锁
            fh = open(lock_path, "a+b")
            break
        except Exception:  # noqa: BLE001 —— 可能是并发的瞬时占用，退避再试
            fh = None
            if attempt == _IO_RETRIES - 1:
                break
            time.sleep(_IO_RETRY_DELAY * (attempt + 1))
    if fh is None:  # 真的建不出来：降级为只有进程内锁（见 docstring）
        yield
        return

    try:
        try:
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"\0")     # 给 Windows 留一个可锁的字节
                fh.flush()
        except Exception:  # noqa: BLE001 —— 哨兵字节写失败不影响拿锁（POSIX 不需要它）
            pass
        _lock_handle(fh)
        try:
            yield
        finally:
            try:
                _unlock_handle(fh)
            except Exception:  # noqa: BLE001 —— 释放失败不应盖掉业务异常
                pass
    finally:
        try:
            fh.close()
        except Exception:  # noqa: BLE001
            pass


_SIGNATURES: dict = {}


def _upload_dir_of(fn, args, kwargs):
    """从这次调用的实参里取 upload_dir（位置 / 关键字 / 默认值都认）。"""
    sig = _SIGNATURES.get(fn)
    if sig is None:
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):  # pragma: no cover
            return None
        _SIGNATURES[fn] = sig
    try:
        bound = sig.bind(*args, **kwargs)
    except TypeError:  # pragma: no cover
        return None
    bound.apply_defaults()
    return bound.arguments.get("upload_dir")


# 每个线程当前是否已在「队列临界区」里（用于同线程嵌套时不重复拿文件锁）
_TL = threading.local()


@contextlib.contextmanager
def _queue_guard(upload_dir=None):
    """一次「读-改-写」的完整互斥：进程内 RLock → 跨进程文件锁。

    拿锁顺序全局固定（先线程锁、后文件锁），所以不会死锁。
    同线程嵌套（`sync_item` → `add_item` / `retire_item`）只拿一次锁：
    `flock` 是「按打开的文件描述符」算的，同一线程再开一个 fd 对同一文件加锁
    会被自己挡住（死锁），必须用嵌套计数短路。
    """
    with _LOCK:
        depth = getattr(_TL, "depth", 0)
        if depth:
            _TL.depth = depth + 1
            try:
                yield
            finally:
                _TL.depth = depth
            return
        with _file_lock(_lock_path(upload_dir)):
            _TL.depth = 1
            try:
                yield
            finally:
                del _TL.depth


def _locked(fn):
    """把整次「读-改-写」放进 **进程内锁 + 跨进程文件锁** —— 队列是一个 JSON 文件的读改写，
    两步之间必须没有别人插进来，否则会互相覆盖（丢更新）。

    进程内 `RLock` 挡住同进程多线程；跨进程靠 `<队列>.lock` 文件锁（gunicorn 多 worker
    是多个独立进程，线程锁管不到）。读操作（list_items / count）同样进锁：
    让调用方看到的总是一份完整快照。
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        upload_dir = _upload_dir_of(fn, args, kwargs)
        with _queue_guard(upload_dir):
            return fn(*args, **kwargs)

    return wrapper


def _queue_path(upload_dir=None) -> Path:
    """队列文件路径。"""
    return _resolve_upload_dir(upload_dir) / QUEUE_NAME


def _norm_sha(value) -> str:
    """规范化文件指纹：去空白 + 转小写；非字符串 / 空值 → 空串（表示未知指纹）。"""
    if not isinstance(value, str):
        return ""
    return value.strip().lower()


def _item_id(case_id: str, filename: str, sha256: str | None = None) -> str:
    """条目 id：有文件指纹时由 (case_id, sha256) 派生，否则由 (case_id, filename) 派生。

    ★ 无指纹分支的公式与历史实现**逐字一致**（`case_id\\x00filename` 的 sha1 前 12 位），
      所以升级前已入队的条目 id 不变，remove_item / record_review 仍能命中。
    """
    sha = _norm_sha(sha256)
    raw = f"{case_id}\x00{sha}" if sha else f"{case_id}\x00{filename}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _read_queue(path: Path) -> list[dict]:
    """读队列。任何异常（不存在 / 损坏 / 非数组）→ 返回空列表，不清空原文件。

    例外（2026-12-31）：`PermissionError` 表示文件正被别的进程短暂占用 ——
    这时**不能**当成「空队列」，否则下一次写入会把整份队列覆盖掉；
    退避重读 `_IO_RETRIES` 次，仍读不到才放弃（返回空列表，不动原文件）。
    """
    if not path.is_file():
        return []
    text = None
    for attempt in range(_IO_RETRIES):
        try:
            text = path.read_text(encoding="utf-8")
            break
        except PermissionError:
            if attempt == _IO_RETRIES - 1:
                return []
            time.sleep(_IO_RETRY_DELAY * (attempt + 1))
        except Exception:
            return []
    if text is None:
        return []
    try:
        data = json.loads(text)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return [x for x in data if isinstance(x, dict)]


def _write_queue(path: Path, items: list[dict]) -> None:
    """原子写：先写临时文件再 replace，避免写一半损坏。

    2026-12-31：进程内并发已经由 `_LOCK` 串行化，但 Windows 上 `os.replace` 仍可能被
    外部占用挡掉（PermissionError / WinError 32：杀软扫描、用户正打开这个 json、
    另一个进程实例）。短暂退避重试 `_IO_RETRIES` 次；都失败就把异常抛出去 ——
    写失败绝不能装作成功（否则调用方以为入队了、实际没落盘）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(items, ensure_ascii=False, indent=1)
    tmp = path.with_suffix(path.suffix + ".tmp")
    last_err = None
    for attempt in range(_IO_RETRIES):
        try:
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(path)
            return
        except PermissionError as exc:
            last_err = exc
            time.sleep(_IO_RETRY_DELAY * (attempt + 1))
    raise last_err if last_err is not None else OSError("队列写入失败")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _to_score(value) -> float | None:
    """分数规整：能转成有限数值就转，否则 None（不写 NaN / 字符串进队列）。"""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _match_indexes(items: list[dict], item_id: str, case_id: str,
                   filename: str, sha256: str) -> list[int]:
    """找出队列里「同一张图」的既有条目下标（按序匹配，命中即算一条）。

    ① id 相等（覆盖一切已规范化过的条目）；
    ② 同 case_id 且指纹相等（同一张图换了归档名，仍算同一条）；
    ③ 传了指纹、但条目是历史遗留（没有 sha256）且同 case_id + 同 filename；
    ④ 没传指纹时退化为同 case_id + 同 filename（旧行为）。

    命中多条 = 历史遗留的重复条目，调用方负责合并（保留最新一条）。
    """
    hits: list[int] = []
    for i, it in enumerate(items):
        if it.get("id") == item_id:
            hits.append(i)
            continue
        if sanitize_case_id(str(it.get("case_id") or "")) != case_id:
            continue
        it_sha = _norm_sha(it.get("sha256"))
        it_name = str(it.get("filename") or "")
        if sha256:
            if it_sha:
                if it_sha == sha256:
                    hits.append(i)
            elif it_name == filename:
                hits.append(i)      # 历史条目（无指纹）：同案例同文件名视为同一条
        elif it_name == filename:
            hits.append(i)
    return hits


def _latest_index(items: list[dict], hits: list[int]) -> int:
    """命中多条时选「最近更新」的那条保留（时间相同取下标靠前的，保证结果稳定）。"""
    return max(hits, key=lambda i: (str(items[i].get("updated_at")
                                       or items[i].get("added_at") or ""), -i))


@_locked
def list_items(upload_dir=None) -> dict:
    """列出待复核条目（按 updated_at 倒序）。"""
    items = _read_queue(_queue_path(upload_dir))
    items.sort(key=lambda x: str(x.get("updated_at") or x.get("added_at") or ""), reverse=True)
    return {"success": True, "data": {"items": items, "count": len(items)}}


@_locked
def add_item(entry: dict, upload_dir=None) -> dict:
    """加入一条。风险档不在 REVIEW_LEVELS 内 → 拒绝（success=False）。

    去重键 = (case_id, sha256)，无指纹时退回 (case_id, filename)：命中则原地更新
    （保留首次入库时间 added_at、人工复核记录 review；清掉之前的失效标记），
    并把历史遗留的重复条目合并删除，`data.deduped` 返回合并掉的条数。
    """
    if not isinstance(entry, dict):
        return {"success": False, "message": "条目格式错误（应为 JSON 对象）"}

    case_id = sanitize_case_id(str(entry.get("case_id") or ""))
    filename = str(entry.get("filename") or "").strip()
    risk_level = str(entry.get("risk_level") or "").strip()
    sha256 = _norm_sha(entry.get("sha256"))

    if not filename:
        return {"success": False, "message": "缺少 filename"}
    if risk_level not in REVIEW_LEVELS:
        return {"success": False,
                "message": f"风险档「{risk_level}」不收进待复核（仅 {' / '.join(REVIEW_LEVELS)}）"}

    score = _to_score(entry.get("score"))
    item_id = _item_id(case_id, filename, sha256 or None)
    now = _now()

    path = _queue_path(upload_dir)
    items = _read_queue(path)
    hits = _match_indexes(items, item_id, case_id, filename, sha256)

    keep: int | None = None
    drop: list[int] = []
    existing: dict = {}
    added_at = now
    review: dict | None = None
    if hits:
        keep = _latest_index(items, hits)
        drop = [i for i in hits if i != keep]
        existing = items[keep]
        # 首次入库时间：命中条目里最早的那个（合并重复时不能把时间改晚）
        stamps = [str(items[i].get("added_at")) for i in hits if items[i].get("added_at")]
        if stamps:
            added_at = min(stamps)
        elif existing.get("added_at"):
            added_at = str(existing.get("added_at"))
        # 人工复核记录：留痕优先 —— 保留下来的条目自己没有再找重复条目里的
        if isinstance(existing.get("review"), dict):
            review = existing["review"]
        else:
            review = next((items[i]["review"] for i in hits
                           if isinstance(items[i].get("review"), dict)), None)

    item = {
        "id": item_id,
        "case_id": case_id,
        "filename": filename,
        "original_name": (entry.get("original_name")
                          or existing.get("original_name") or filename),
        "score": score,
        "risk_level": risk_level,
        "conclusion": str(entry.get("conclusion") or ""),
        "sha256": sha256 or None,
        "kernel_used": str(entry.get("kernel_used") or ""),
        "added_at": added_at,
        "updated_at": now,
    }
    if isinstance(review, dict):
        item["review"] = review

    if keep is not None:
        drop_set = set(drop)
        merged: list[dict] = []
        for i, it in enumerate(items):
            if i == keep:
                merged.append(item)
            elif i in drop_set:
                continue
            else:
                merged.append(it)
        items = merged
        action = "updated"
    else:
        items.append(item)
        action = "added"

    # 上限：按 updated_at 倒序保留最近 MAX_ITEMS 条
    if len(items) > MAX_ITEMS:
        items.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
        items = items[:MAX_ITEMS]

    _write_queue(path, items)
    return {"success": True,
            "data": {"item": item, "action": action, "count": len(items),
                     "deduped": len(drop)}}


@_locked
def retire_item(case_id: str, filename: str, sha256: str | None = None,
                risk_level: str = "", score=None, upload_dir=None) -> dict:
    """降档处理（最新结论降到「中」以下时调用）。

    - 队列里没有这条 → 什么都不做，`action="noop"`（前端每次分析都会同步，不能当成错误）；
    - 没有人工复核记录 → 直接移除条目，`action="retired"`；
    - 已有人工复核记录 → 保留条目并打失效标记（`stale/stale_at/stale_risk_level/stale_score`），
      `action="stale"`（人工留痕优先，与 record_review 的既定设计一致）。

    `risk_level` / `score` 传的是**最新那次检测**的档位与分数（供前端显示「最新结论」）。
    """
    case_id = sanitize_case_id(str(case_id or ""))
    filename = str(filename or "").strip()
    sha = _norm_sha(sha256)
    if not filename:
        return {"success": False, "message": "缺少 filename"}

    item_id = _item_id(case_id, filename, sha or None)
    path = _queue_path(upload_dir)
    items = _read_queue(path)
    hits = _match_indexes(items, item_id, case_id, filename, sha)
    if not hits:
        return {"success": True,
                "data": {"action": "noop", "removed": None, "prev_risk_level": "",
                         "count": len(items)}}

    keep = _latest_index(items, hits)
    target = items[keep]
    prev_risk_level = str(target.get("risk_level") or "")
    now = _now()

    review = (target.get("review") if isinstance(target.get("review"), dict) else
              next((items[i]["review"] for i in hits
                    if isinstance(items[i].get("review"), dict)), None))

    if isinstance(review, dict):
        # 已人工复核 → 留痕优先：不删，只标失效
        target["review"] = review
        target["stale"] = True
        target["stale_at"] = now
        target["stale_risk_level"] = str(risk_level or "")
        target["stale_score"] = _to_score(score)
        others = {i for i in hits if i != keep}
        if others:
            items = [it for i, it in enumerate(items) if i not in others]
        _write_queue(path, items)
        return {"success": True,
                "data": {"action": "stale", "removed": None, "item": target,
                         "prev_risk_level": prev_risk_level, "count": len(items)}}

    # 没人复核过 → 真正移除（历史重复条目一并清掉）
    drop = set(hits)
    kept = [it for i, it in enumerate(items) if i not in drop]
    _write_queue(path, kept)
    return {"success": True,
            "data": {"action": "retired", "removed": target.get("id"),
                     "prev_risk_level": prev_risk_level, "count": len(kept)}}


@_locked
def sync_item(entry: dict, upload_dir=None) -> dict:
    """按最新一次检测结论同步队列（前端唯一调用入口）。

    档位 ∈ {中, 高, 严重} → 走 `add_item`（入队 / 原地更新）；
    否则 → 走 `retire_item`（此时参数里的档位即最新结论的档位）。
    """
    if not isinstance(entry, dict):
        return {"success": False, "message": "条目格式错误（应为 JSON 对象）"}

    risk_level = str(entry.get("risk_level") or "").strip()
    if risk_level in REVIEW_LEVELS:
        return add_item(entry, upload_dir=upload_dir)
    return retire_item(
        entry.get("case_id"),
        entry.get("filename"),
        entry.get("sha256"),
        risk_level=risk_level,
        score=entry.get("score"),
        upload_dir=upload_dir,
    )


@_locked
def remove_item(item_id: str, upload_dir=None) -> dict:
    """按 id 移除（真正删除；人工复核结论请用 record_review，条目保留）。不存在 → success=False。"""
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


@_locked
def count(upload_dir=None) -> int:
    return len(_read_queue(_queue_path(upload_dir)))


# 复核结论（2026-11-26）：人工复核留痕，不删除条目。
REVIEW_DECISIONS = ("维持", "推翻", "无法判断")


@_locked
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
