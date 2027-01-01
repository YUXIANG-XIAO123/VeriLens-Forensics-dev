"""API 密钥与月度用量服务（内测，2027-01）。

职责（不含 Flask，可直调）：
    · 密钥存储：`uploads/_api_keys.json`（单文件 JSON，占位同 `_review_queue.json`）；
    · 生成 / 校验 / 撤销 / 删除：明文只出现一次，存储只留 `prefix`（前 8 位）+ `key_hash`；
      删除只针对**已撤销**记录（启用中的先撤销再删）；删除会把该条记录整条移出存储，
      其当月用量随之不再计入概览合计；
    · 套餐表 `PLANS`（唯一数据源）：展示额度 `quota`、放行上限 `hard_cap`、示意单价；
    · 月度计量：账期键 `YYYY-MM`（服务器本地时间），**读时惰性归零**、写时归一；
    · 预估费用（示意）：`Decimal` 计算、四舍五入到分（半进位）。

不变量（测试与路由都按这几条）：
    1. 明文只在 `create_key()` 的返回值里出现一次；日志、审计、存储、异常信息里都没有。
    2. 计次（`charge`）与「最近使用」（`last_used_at`）是同一个原子动作；缓存命中不写盘。
    3. 存储损坏 / 不可读 → **整份拒绝**（`corrupt` / `unreadable`），原文件一个字节都不动。
    4. 写失败绝不静默成功：`_save` 抛异常，调用方转成 500 / 503。
    5. 并发：进程内 `RLock` → 跨进程文件锁（`file_lock`），每次调用在锁内重新读盘。
    6. 删除（`delete_key`）只吃**已撤销**记录（启用中 → `not_revoked`），且只在锁内写回
       剩余记录；记录一旦删除，其当月用量不再计入概览合计。

返回结构沿用项目约定：`{"success": bool, "data"?: ..., "reason"?: ..., "message"?: "中文原因"}`。
`reason` 只给路由选状态码用，**不上线**（响应体只留 `success` / `message` / `data`）。
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .file_lock import file_lock
from .storage import _resolve_upload_dir

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- 套餐与常量
# quota 是**展示额度**（`metered` 的 1000 就是内测演示护栏），hard_cap 是**放行上限**
# （429 阈值）。两字段分开，429 文案与列表/进度条就能各自取到正确数字而不做特判。
PLANS = {
    "trial": {
        "name": "内测邀请", "quota": 500, "hard_cap": 500, "monthly": 0,
        "overage": 0.0, "overage_allowed": False, "quota_kind": "quota",
    },
    "metered": {
        "name": "按量付费", "quota": 1000, "hard_cap": 1000, "monthly": 0,
        "overage": 0.50, "overage_allowed": False, "quota_kind": "guardrail",
    },
    "team": {
        "name": "团队版", "quota": 5000, "hard_cap": 10000, "monthly": 1500,
        "overage": 0.35, "overage_allowed": True, "quota_kind": "quota",
    },
    "business": {
        "name": "业务版", "quota": 30000, "hard_cap": 60000, "monthly": 6000,
        "overage": 0.25, "overage_allowed": True, "quota_kind": "quota",
    },
}
# 控制台可自助签发的四档（私有化 `private` 不在内 → 400）
ISSUABLE_PLANS = ("trial", "metered", "team", "business")
MAX_ACTIVE_KEYS = 10
NAME_MAX, NOTE_MAX = 32, 60

KEY_PREFIX = "vlk_"
KEY_RE = re.compile(r"^vlk_[0-9a-f]{32}$")
STORE_NAME = "_api_keys.json"
STORE_VERSION = 1
PEPPER_ENV = "VERILENS_KEY_PEPPER"

# 存储记录只允许这 12 个字段（写盘前必查，多一个都不落盘）：
# 没有 key / plaintext / secret / token 之类明文字段。
RECORD_FIELDS = (
    "id", "name", "note", "plan", "prefix", "key_hash", "state",
    "created_at", "revoked_at", "last_used_at", "period", "period_used",
)
REQUIRED_FIELDS = ("id", "name", "plan", "prefix", "key_hash", "state")
STATES = ("active", "revoked")

# 中文 message（与接口契约逐字一致；QA 按字搜）
MSG_STORE_UNAVAILABLE = "密钥存储不可用：文件损坏或不可读，原文件未被改动。"
MSG_STORE_READ_FAILED = "密钥读取失败，请重试。"
MSG_WRITE_FAILED = "密钥保存失败，请重试。"
MSG_INVALID_NAME = "密钥名称需为 1–32 个字符。"
MSG_INVALID_NOTE = "用途最多 60 个字符。"
MSG_INVALID_PLAN = "套餐不在内测自助签发范围内；可选：trial / metered / team / business。"
MSG_DUPLICATE = "已有同名的启用密钥。"
MSG_TOO_MANY = "启用中的密钥最多 10 把，请先撤销不用的。"
MSG_NOT_FOUND = "密钥不存在。"
# 删除（2027-01 增量）：只有已撤销的密钥可删；删掉后 id 查不到（含重复删除）
MSG_NOT_REVOKED = "只有已撤销的密钥才能删除；请先撤销再删除。"
MSG_DELETE_NOT_FOUND = "密钥不存在（可能已被删除）。"

# 进程内互斥（先线程锁、后文件锁；公开函数之间不嵌套）
_STORE_LOCK = threading.RLock()

# 读/写文件被瞬时占用时的退避次数（与 review_store 同值）
_IO_RETRIES = 3
_IO_RETRY_DELAY = 0.02


# ---------------------------------------------------------------- 时钟（测试唯一注入点）
def _now_dt() -> datetime:
    """当前时间（服务器本地时间）。测试 monkeypatch 这个函数来切账期。"""
    return datetime.now()


def current_period(now: datetime | None = None) -> str:
    """当前账期键 `YYYY-MM`（服务器本地时间自然月）。"""
    return (now or _now_dt()).strftime("%Y-%m")


def period_resets_on(period: str) -> str:
    """账期 `YYYY-MM` 的重置日：下月 1 日 `YYYY-MM-01`。

    跨年也算对：`"2027-12"` → `"2028-01-01"`。非法入参返回空串（前端只展示，不参与判断）。
    """
    text = str(period or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})$", text)
    if not m:
        return ""
    year, month = int(m.group(1)), int(m.group(2))
    if not 1 <= month <= 12:
        return ""
    if month == 12:
        return "%04d-01-01" % (year + 1)
    return "%04d-%02d-01" % (year, month + 1)


def _now_text(now: datetime | None = None) -> str:
    """存储与接口里统一的时间字符串：本地时间、无时区、到秒。"""
    return (now or _now_dt()).strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 路径
def store_path(upload_dir=None) -> Path:
    """密钥存储文件路径（每次调用时解析 uploads 目录，测试 monkeypatch 才生效）。"""
    return _resolve_upload_dir(upload_dir) / STORE_NAME


def lock_path(upload_dir=None) -> Path:
    """跨进程锁文件：与存储同目录的 `_api_keys.json.lock`。"""
    sp = store_path(upload_dir)
    return sp.with_name(sp.name + ".lock")


# ---------------------------------------------------------------- 纯函数
def new_secret() -> str:
    """生成一把新密钥明文：`vlk_` + 32 位小写 hex（16 字节 CSPRNG）。"""
    return KEY_PREFIX + secrets.token_hex(16)


def hash_secret(secret: str) -> str:
    """明文 → sha256 hexdigest（可选前缀 `VERILENS_KEY_PEPPER`）。

    pepper **在调用时**读环境变量：改了或移除它，已签发的密钥全部校验失败
    （不做双哈希兼容 —— 那会让「两种哈希都算过」的模糊态长期存在）。
    """
    pepper = os.environ.get(PEPPER_ENV, "").strip()
    return hashlib.sha256((pepper + str(secret or "")).encode("utf-8")).hexdigest()


def plan_of(plan: str) -> dict:
    """取套餐配置（副本）；不认识的套餐退回 `trial`，绝不让调用方拿到 None。"""
    info = PLANS.get(str(plan or "").strip())
    if info is None:
        info = PLANS[ISSUABLE_PLANS[0]]
    return dict(info)


def est_cost(plan: str, used: int) -> float:
    """预估费用（示意）：按套餐公式算，`Decimal` 半进位到分后返回 float。

        trial    → 0
        metered  → used × 0.50（无含内次数，从 0 起算；1000 是内测演示护栏）
        team     → 1500 + max(0, used − 5000) × 0.35
        business → 6000 + max(0, used − 30000) × 0.25
    """
    info = plan_of(plan)
    try:
        count = max(0, int(used or 0))
    except (TypeError, ValueError):
        count = 0
    base = Decimal(str(info["monthly"]))
    rate = Decimal(str(info["overage"]))
    if info["overage_allowed"]:
        total = base + Decimal(max(0, count - int(info["quota"]))) * rate
    elif info["quota_kind"] == "guardrail":
        total = Decimal(count) * rate
    else:
        total = base
    return float(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _as_int(value, default: int = 0) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number >= 0 else default


def _as_text(value) -> str:
    return value if isinstance(value, str) else ""


def snapshot(rec: dict, now: datetime | None = None) -> dict:
    """记录 → 对外快照（含**当前账期**的有效用量与预估费用）。

    有效用量：`rec["period"]` 与当前账期不同即视为 0（**读时不写盘**，只按账期比较）。
    快照里**不含** `key_hash`，也不含任何明文。
    """
    period = current_period(now)
    stored_period = _as_text(rec.get("period"))
    used = _as_int(rec.get("period_used"), 0) if stored_period == period else 0
    info = plan_of(rec.get("plan"))
    return {
        "id": _as_text(rec.get("id")),
        "name": _as_text(rec.get("name")),
        "note": _as_text(rec.get("note")),
        "plan": str(rec.get("plan") or ""),
        "plan_name": info["name"],
        "prefix": _as_text(rec.get("prefix")),
        "state": _as_text(rec.get("state")) or "active",
        "created_at": _as_text(rec.get("created_at")),
        "revoked_at": rec.get("revoked_at") if isinstance(rec.get("revoked_at"), str) else None,
        "last_used_at": rec.get("last_used_at") if isinstance(rec.get("last_used_at"), str) else None,
        "period": period,
        "used": used,
        "quota": int(info["quota"]),
        "hard_cap": int(info["hard_cap"]),
        "quota_kind": info["quota_kind"],
        "overage": float(info["overage"]),
        "overage_allowed": bool(info["overage_allowed"]),
        "est_cost": est_cost(rec.get("plan"), used),
    }


# ---------------------------------------------------------------- 存储（内部；只被持锁的对外函数调用）
def _load(upload_dir=None) -> tuple[str, dict]:
    """读存储。返回 `(status, data)`，status ∈ ok / missing / corrupt / unreadable。

    - 文件不存在 → `("ok", {"version":1,"keys":[]})` 语义上等同空表（**不是损坏**）；
      这里返回 `"missing"` 并给出空结构，调用方一律按「空表」继续。
    - `PermissionError` 重试 `_IO_RETRIES` 次仍不行 → `"unreadable"`；
      其它读错误（OSError 等）同样 `"unreadable"`。
    - JSON 解析失败 / 结构或字段不合 → `"corrupt"`。
    **两种失败都不修改原文件**（读路径没有任何写动作）。
    """
    path = store_path(upload_dir)
    if not path.is_file():
        return "missing", {"version": STORE_VERSION, "keys": []}

    text = None
    for attempt in range(_IO_RETRIES):
        try:
            text = path.read_text(encoding="utf-8")
            break
        except PermissionError:
            if attempt == _IO_RETRIES - 1:
                return "unreadable", {"version": STORE_VERSION, "keys": []}
            time.sleep(_IO_RETRY_DELAY * (attempt + 1))
        except OSError:
            return "unreadable", {"version": STORE_VERSION, "keys": []}
        except Exception:  # noqa: BLE001 —— 编码错误等一律按不可读处理
            return "unreadable", {"version": STORE_VERSION, "keys": []}
    if text is None:
        return "unreadable", {"version": STORE_VERSION, "keys": []}

    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001 —— 坏 JSON
        return "corrupt", {"version": STORE_VERSION, "keys": []}
    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        return "corrupt", {"version": STORE_VERSION, "keys": []}

    keys: list[dict] = []
    for rec in data["keys"]:
        if not isinstance(rec, dict):
            return "corrupt", {"version": STORE_VERSION, "keys": []}
        for field in REQUIRED_FIELDS:
            if not isinstance(rec.get(field), str) or not rec.get(field):
                return "corrupt", {"version": STORE_VERSION, "keys": []}
        if rec.get("state") not in STATES:
            return "corrupt", {"version": STORE_VERSION, "keys": []}
        if len(rec.get("prefix") or "") != 8:
            return "corrupt", {"version": STORE_VERSION, "keys": []}
        if rec.get("plan") not in PLANS:
            return "corrupt", {"version": STORE_VERSION, "keys": []}
        if "period_used" in rec and rec.get("period_used") is not None:
            value = rec["period_used"]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                return "corrupt", {"version": STORE_VERSION, "keys": []}
        keys.append(rec)
    return "ok", {"version": STORE_VERSION, "keys": keys}


def _save(keys: list, upload_dir=None) -> None:
    """原子写：临时文件 → `os.replace`；被占用时短暂退避重试。

    失败（重试用尽 / 其它 OSError）**把异常抛给调用方** —— 写失败绝不装作成功。
    """
    path = store_path(upload_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = [{field: rec.get(field) for field in RECORD_FIELDS} for rec in keys]
    payload = json.dumps({"version": STORE_VERSION, "keys": clean},
                         ensure_ascii=False, indent=1)
    tmp = path.with_suffix(path.suffix + ".tmp")
    last_err: Exception | None = None
    for attempt in range(_IO_RETRIES):
        try:
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(path)
            return
        except OSError as exc:  # 含 PermissionError / WinError 32
            last_err = exc
            time.sleep(_IO_RETRY_DELAY * (attempt + 1))
    raise last_err if last_err is not None else OSError("密钥存储写入失败")


@contextlib.contextmanager
def _store_guard(upload_dir=None):
    """一次「读-改-写」的完整互斥：进程内 RLock → 跨进程文件锁。"""
    with _STORE_LOCK:
        with file_lock(lock_path(upload_dir)):
            yield


def _load_error(status: str) -> dict:
    """读失败时统一的返回体（503 口径：原文件未被改动）。"""
    if status in ("corrupt", "unreadable"):
        return {"success": False, "reason": "store_unavailable",
                "message": MSG_STORE_UNAVAILABLE}
    return {"success": False, "reason": "store_unavailable",
            "message": MSG_STORE_READ_FAILED}


def _write_error(exc: Exception) -> dict:
    log.warning("[api-key] 密钥存储写入失败：%s", exc)
    return {"success": False, "reason": "write_failed", "message": MSG_WRITE_FAILED}


def _new_key_id(existing: set[str]) -> str:
    """新记录 id：`k_` + 8 位 hex，与密钥材料无关（不能是明文的子串或哈希碎片）。"""
    for _ in range(5):
        candidate = "k_" + secrets.token_hex(4)
        if candidate not in existing:
            return candidate
    return "k_" + secrets.token_hex(8)   # 极端撞车（实际不可能）：加长再取


def _new_record(name: str, note: str, plan: str, existing_ids: set[str],
                now: datetime) -> tuple[str, dict]:
    """构造一条新记录，返回 `(明文, 记录)`。明文只在这里产生，之后只存在于返回值里。"""
    secret = new_secret()
    record = {
        "id": _new_key_id(existing_ids),
        "name": name,
        "note": note,
        "plan": plan,
        "prefix": secret[:8],
        "key_hash": hash_secret(secret),
        "state": "active",
        "created_at": _now_text(now),
        "revoked_at": None,
        "last_used_at": None,
        "period": current_period(now),
        "period_used": 0,
    }
    return secret, record


# ---------------------------------------------------------------- 对外
def list_keys(upload_dir=None) -> dict:
    """列出全部密钥（新建在前）+ 概览合计。

    `summary.total_used` / `total_est_cost` 含**已撤销密钥**在撤销前的当月用量
    （用量是已发生的事实，不能因为撤销就消失）。记录被 `delete_key()` 删除后，
    这一条连同它的当月用量都不再出现在列表与合计里（删除即移除原文记录）。
    """
    with _store_guard(upload_dir):
        status, data = _load(upload_dir)
        if status in ("corrupt", "unreadable"):
            return _load_error(status)
        now = _now_dt()
        try:
            items = [snapshot(rec, now) for rec in data["keys"]]
        except Exception as exc:  # noqa: BLE001 —— 读成功但渲染失败按 500 处理
            log.warning("[api-key] 密钥列表渲染失败：%s", exc)
            return {"success": False, "reason": "store_unavailable",
                    "message": MSG_STORE_READ_FAILED}

        # created_at 倒序；同时间按 id 升序（两次稳定排序，保证结果确定）
        items.sort(key=lambda item: item["id"])
        items.sort(key=lambda item: item["created_at"], reverse=True)

        total_used = sum(item["used"] for item in items)
        total_cost = sum((Decimal(str(item["est_cost"])) for item in items), Decimal("0"))
        summary = {
            "active_keys": sum(1 for item in items if item["state"] == "active"),
            "revoked_keys": sum(1 for item in items if item["state"] == "revoked"),
            "total_keys": len(items),
            "total_used": total_used,
            "total_est_cost": float(total_cost.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        }
        period = current_period(now)
        return {"success": True, "data": {
            "period": period,
            "period_resets_on": period_resets_on(period),
            "keys": items,
            "summary": summary,
        }}


def create_key(name, note="", plan="", upload_dir=None) -> dict:
    """创建一把密钥。返回 `{"success":True,"data":{"key": 明文, "item": 快照}}`。

    校验顺序（即优先级）：
        1. name（空 / 超 32） 2. note（非字符串 / 超 60） 3. plan（缺失或不认识）
        —— 三条都在碰存储之前（字段错就该 400，不该被存储故障盖成 503）；
        4. 存储损坏/不可读 → 503；5. 启用中重名 → 409；6. 启用中已达上限 → 409；
        7. 写盘失败 → 500。
    `name` / `note` 均去首尾空白后落盘；重名按**去空白后的精确比较**（区分大小写），
    只与 `state=active` 的记录比（已撤销的名字可以复用）。
    """
    clean_name = name.strip() if isinstance(name, str) else ""
    if not clean_name or len(clean_name) > NAME_MAX:
        return {"success": False, "reason": "invalid_name", "message": MSG_INVALID_NAME}

    if note is None:
        clean_note = ""
    elif isinstance(note, str):
        clean_note = note.strip()
        if len(clean_note) > NOTE_MAX:
            return {"success": False, "reason": "invalid_note", "message": MSG_INVALID_NOTE}
    else:
        return {"success": False, "reason": "invalid_note", "message": MSG_INVALID_NOTE}

    plan_key = plan.strip() if isinstance(plan, str) else ""
    if plan_key not in ISSUABLE_PLANS:
        return {"success": False, "reason": "invalid_plan", "message": MSG_INVALID_PLAN}

    with _store_guard(upload_dir):
        status, data = _load(upload_dir)
        if status in ("corrupt", "unreadable"):
            return _load_error(status)
        keys = list(data["keys"])

        active = [rec for rec in keys if rec.get("state") == "active"]
        if any(rec.get("name") == clean_name for rec in active):
            return {"success": False, "reason": "duplicate", "message": MSG_DUPLICATE}
        if len(active) >= MAX_ACTIVE_KEYS:
            return {"success": False, "reason": "too_many", "message": MSG_TOO_MANY}

        now = _now_dt()
        secret, record = _new_record(clean_name, clean_note, plan_key,
                                     {rec.get("id") for rec in keys}, now)
        keys.append(record)
        try:
            _save(keys, upload_dir)
        except Exception as exc:  # noqa: BLE001 —— 写失败必须报错，不许假成功
            return _write_error(exc)
        return {"success": True, "data": {"key": secret, "item": snapshot(record, now)}}


def revoke_key(key_id, upload_dir=None) -> dict:
    """撤销一把密钥（幂等）。已撤销再撤仍是成功，且 `revoked_at` **保持原值**。

    撤销只改 `state` 与 `revoked_at`；`period_used` / `last_used_at` / `name` 全部保留
    （历史用量仍计入概览）。`key_id` 不存在（含乱码 / 路径穿越尝试）→ 404 语义。
    """
    target_id = key_id if isinstance(key_id, str) else ""
    target_id = target_id.strip()

    with _store_guard(upload_dir):
        status, data = _load(upload_dir)
        if status in ("corrupt", "unreadable"):
            return _load_error(status)
        keys = list(data["keys"])
        for rec in keys:
            if rec.get("id") != target_id:
                continue
            now = _now_dt()
            if rec.get("state") == "revoked":
                return {"success": True, "data": {"item": snapshot(rec, now)}}
            rec["state"] = "revoked"
            rec["revoked_at"] = _now_text(now)
            try:
                _save(keys, upload_dir)
            except Exception as exc:  # noqa: BLE001
                return _write_error(exc)
            return {"success": True, "data": {"item": snapshot(rec, now)}}
        return {"success": False, "reason": "not_found", "message": MSG_NOT_FOUND}


def delete_key(key_id, upload_dir=None) -> dict:
    """删除一条**已撤销**的密钥记录（不可恢复）。

    口径：
        · 只有 `state == "revoked"` 的记录可删；启用中 → `not_revoked`（路由映射 409），
          并给出「先撤销再删除」的说明；
        · 删除即把整条记录从存储里移除 —— 该记录的当月用量与预估费用随之不再计入
          `list_keys()` 的概览合计（`active_keys` / `revoked_keys` / `total_keys` /
          `total_used` / `total_est_cost` 同步变化）；
        · 不存在或**已被删除** → `not_found`（路由映射 404）；因此重复删除第二次返回 404
          （删除不是幂等成功：记录真的没了，调用方需要知道）；`key_id` 非字符串 / 乱码 /
          路径穿越尝试同样走 404，不抛异常；
        · 存储损坏 / 不可读 → `store_unavailable`（503），原文件一个字节不动；
        · 写盘失败 → `write_failed`（500），绝不静默成功（此时记录仍在，可重试）；
        · 并发：与创建 / 撤销 / 计次同一把锁（`_store_guard`：进程内 RLock → 跨进程文件锁），
          锁内重新读盘、只写回剩余记录（`_save` 原子替换），不会写坏 JSON 或覆盖并发改动。
    """
    target_id = key_id if isinstance(key_id, str) else ""
    target_id = target_id.strip()

    with _store_guard(upload_dir):
        status, data = _load(upload_dir)
        if status in ("corrupt", "unreadable"):
            return _load_error(status)
        keys = list(data["keys"])
        for index, rec in enumerate(keys):
            if rec.get("id") != target_id:
                continue
            if rec.get("state") != "revoked":
                return {"success": False, "reason": "not_revoked", "message": MSG_NOT_REVOKED}
            remaining = keys[:index] + keys[index + 1:]
            try:
                _save(remaining, upload_dir)
            except Exception as exc:  # noqa: BLE001 —— 写失败必须报错，不许假成功
                return _write_error(exc)
            return {"success": True, "data": {"deleted": target_id}}
        return {"success": False, "reason": "not_found", "message": MSG_DELETE_NOT_FOUND}


def authenticate(secret, upload_dir=None) -> dict:
    """按明文校验一把密钥。

    返回：
        `{"status": "ok", "key": 快照}`        有效且启用中
        `{"status": "invalid"}`                格式不合（不含 `KEY_RE`）或查无此哈希
        `{"status": "revoked", "key_id": id}`  命中但已撤销
        `{"status": "unavailable"}`            存储损坏 / 不可读

    比对方式：**对带来的明文算哈希后逐条 `hmac.compare_digest`**，绝不用前缀匹配。
    """
    text = secret.strip() if isinstance(secret, str) else ""
    if not KEY_RE.match(text):
        return {"status": "invalid"}

    digest = hash_secret(text)
    with _store_guard(upload_dir):
        status, data = _load(upload_dir)
        if status in ("corrupt", "unreadable"):
            return {"status": "unavailable"}
        now = _now_dt()
        for rec in data["keys"]:
            stored = rec.get("key_hash") or ""
            if not stored or not hmac.compare_digest(stored, digest):
                continue
            if rec.get("state") == "revoked":
                return {"status": "revoked", "key_id": rec.get("id")}
            return {"status": "ok", "key": snapshot(rec, now)}
        return {"status": "invalid"}


def charge(key_id, *, cached: bool = False, upload_dir=None) -> dict:
    """成功分析后计 1 次（A 口径：缓存命中不计次）。

    - `cached=True` → 直接返回，**不写盘、不动 `last_used_at`**；
    - 否则在锁内：账期归一（跨月归零）→ `period_used += 1` → `last_used_at = now`；
    - 找不到记录（存储被外部改过）→ 跳过写入，`reason="not_counted"`（调用方只记 warning）。

    ★ 计次写盘失败**不改分析请求的响应**（客户已经拿到结论），由调用方 `log.warning` 留痕。
    """
    if cached:
        return {"success": True, "data": {"counted": False, "reason": "cached"}}

    target_id = key_id if isinstance(key_id, str) else ""
    target_id = target_id.strip()
    if not target_id:
        return {"success": False, "reason": "not_counted", "message": "缺少密钥 id"}

    with _store_guard(upload_dir):
        status, data = _load(upload_dir)
        if status in ("corrupt", "unreadable"):
            return _load_error(status)
        keys = data["keys"]
        now = _now_dt()
        period = current_period(now)
        for rec in keys:
            if rec.get("id") != target_id:
                continue
            if rec.get("period") != period:
                rec["period"] = period
                rec["period_used"] = 0
            rec["period_used"] = _as_int(rec.get("period_used"), 0) + 1
            rec["last_used_at"] = _now_text(now)
            try:
                _save(keys, upload_dir)
            except Exception as exc:  # noqa: BLE001
                return _write_error(exc)
            return {"success": True,
                    "data": {"counted": True, "used": rec["period_used"], "period": period}}
        return {"success": False, "reason": "not_counted", "message": "密钥不存在"}
