"""批量送检（2027-01 第二轮）—— 存证 + 单 worker 顺序队列 + 批次记录 + CSV 导出。

定位（见 `docs/测试记录_20270102.md` 与 `/batch` 页面 FAQ）：
    一次选 1–10 张图片，服务端**排队逐张**分析（**不并发、不加速**），每张的结果与单张
    送检同一口径（同一个 `analysis.run_analysis`、同一套默认参数、同一份字段），
    风险档「中」及以上照单张同一规则自动进待复核，可导出 CSV。

设计要点（踩过的坑都在这里写明，改之前先看）：
    1. **文件即真相**：`uploads/_batch_jobs.json`（`{"version":1,"jobs":[…]}`，新→旧）。
       `counts` / `queue_position` 是**派生**字段，**不落盘**（落盘必然漂移）。
    2. **先落盘再继续**：每张 `pending→running` 写一次、`running→done/failed` 写一次，
       任意时刻读取看到的都是真实进度（不是「假装在跑」）。
    3. **单进程前提**：worker 是本进程的 daemon 线程；`_ACTIVE` 集合记录「本进程已受理且
       未终结」的批次。读路径发现 `queued/running` 但不在 `_ACTIVE` → 上一进程遗留：
       整批改 `interrupted`、其 `pending/running` 项改 `interrupted`（**不续跑、不假跑**）。
       多 worker 部署（`gunicorn -w 4`）会误判 —— 本方案明确不支持，只用单进程运行方式。
    4. **`_ACTIVE.add` 必须与「写 job」在同一把 `_LOCK` 内**：否则并发读会把刚写入的
       `queued` 当成「上一进程遗留」，一提交立刻变 interrupted。
    5. **拿锁顺序全局固定**：进程内 `RLock` → `uploads/_batch_jobs.json.lock` 文件锁；
       推理（几秒到几十秒）**绝不持锁**；`record_analysis` / `sync_item` / `audit_log`
       三步在**释放批次锁之后**执行，任一步抛错只记 warning，不改项状态。
    6. **损坏的存储绝不被改写**：读不出 / 非 JSON / 结构不对 → 读接口与提交一律 503，
       原文件一个字节都不动。
    7. 批量**不是公开 API**：不进 `/developers` 的接口清单、不进 `/api/health` 的 `api[]`、
       不计 API 密钥额度（`api_key_guard._is_business` 已把 `/api/batch` 排除）。
    8. **`kernel="auto"`（自动）按图像类型改道**（2027-01-02，QA I-01）：与单张工作台同一口径 ——
       推测出的图像类型给出建议内核（手机截图→ui_unet、文档→doc_unet、自然照片→daily_image、
       拼接→traditional），worker 就用那个内核调 `run_analysis`、`selection_source="auto"`；
       推测不可用 / 建议内核不在公开可选范围内 → 保持 legacy `auto` 回落。**显式指定内核时永不覆盖**。
       依据：「自动」若原样落到 `run_analysis(kernel="auto")`，深度通道是自然照片内核（`dfst`），
       再叠加 `guess_domain="ui"` 会让手机截图被判「0 分 / 低 / 不可用」，与单张不同口径。

返回结构沿用 storage / review_store 约定：
    `{"success": True, "data": ...}` 或 `{"success": False, "reason": <选状态码用>, "message": "中文原因"}`
"""
from __future__ import annotations

import contextlib
import json
import logging
import re
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

# 注意：不按名导入 DEFAULT_UPLOAD_DIR —— 否则 monkeypatch.setattr(storage, ...) 会失效。
from . import analysis, audit_log, domain_guess, review_store, storage
from .file_lock import IO_RETRIES, IO_RETRY_DELAY, file_lock

log = logging.getLogger(__name__)

# ------------------------------------------------------------------ 常量
JOBS_NAME = "_batch_jobs.json"
SCHEMA_VERSION = 1
MAX_JOBS = 20          # 记录上限（超出淘汰最旧；不删已存证图片）
LIST_LIMIT = 10        # `GET /api/batch/jobs` 返回条数
MAX_FILES = 10         # 每批最多张数
MAX_PENDING = 3        # 最多 3 个批次在排队
MAX_ACTIVE = 4         # 1 个在跑 + 3 个排队
CASE_ID = "default"    # 与单张同案例（同 `uploads/default/`、同去重键）
JOB_ID_RE = re.compile(r"^b_\d{8}_\d{6}_[0-9a-f]{4}$")

# ------------------------------------------------------------------ 文案（逐字，可被测试搜索）
MSG_NO_FILES = "请选择需要送检的图片（multipart 字段名：files；每批 1–10 张）。"
MSG_TOO_MANY_TMPL = "每批最多 10 张，本批 %d 张。"
MSG_BAD_KERNEL_TMPL = "未知检测模式：%s（可选 %s）。"
MSG_NOTHING_TMPL = "本批没有可送检的图片：%s"
MSG_NOT_FOUND = "批次不存在。"
MSG_NOT_FINISHED = "批次还没结束，结束后再导出。"
MSG_QUEUE_FULL = "排队已满：已有 3 个批次在等待。请等当前批次完成后再提交。"
MSG_SAVE_FAIL = "批次记录保存失败，请稍后重试。"
MSG_CORRUPT = "批次记录读取失败：文件损坏或不可读，原文件未被改动。"
MSG_INTERRUPTED = "服务在批次处理中重启，这一张没有处理；不会自动重跑。"
MSG_DUP_TMPL = "与本批第 %d 张内容相同（SHA-256 一致），未重复分析。"
MSG_ANALYZE_BOOM = "分析过程出错，请稍后重试。"

JOB_STATE_TEXT = {"queued": "排队中", "running": "处理中", "done": "已完成", "interrupted": "已中断"}
ITEM_STATE_TEXT = {
    "pending": "待处理", "running": "分析中", "done": "已完成",
    "failed": "失败", "skipped": "已跳过", "interrupted": "已中断",
}
USABILITY_TEXT = {"usable": "可用", "limited": "受限", "unusable": "不可用"}

# 自动模式可跟的「建议内核」白名单：公开内核里除 `auto` 之外的那 4 个（= `/api/kernels` 中
# selectable=True 的集合：ui_unet / doc_unet / traditional / daily_image）。
# 内部通道（dfst / open_vmunet / ai_generated 等）永不入列 —— 见 `_auto_kernel_of`。
AUTO_FOLLOW_KERNELS = tuple(k for k in analysis.PUBLIC_KERNELS if k != "auto")

# CSV 列（顺序固定，10 列）
CSV_HEADER = ("序号", "原始文件名", "归档文件名", "状态", "分数", "风险档",
              "证据解读", "实际内核", "SHA-256", "说明")

# 内核兜底显示名（与 `revamp.js` 的 PROVIDER_CN 同值；`/api/kernels` 查得到时用它的 label）
_FALLBACK_LABELS = {
    "traditional": "规则定位",
    "open_vmunet": "VM-UNet",
    "ui_unet": "手机截图（深度模型）",
    "doc_unet": "文档（深度模型）",
    "dfst": "自然照片（深度模型）",
    "daily_image": "自然照片",
    "ai_generated": "AI 生成鉴别",
}

# ------------------------------------------------------------------ 进程内状态
_LOCK = threading.RLock()          # 进程内互斥（可重入：读-改-写会嵌套）
_ACTIVE: set[str] = set()          # 本进程「已受理且未终结」的 job_id
_WAKE = threading.Event()          # worker 的唤醒信号（提交/完成都 set，最坏 0.5s 兜底）
_THREAD: threading.Thread | None = None
_TL = threading.local()            # 每线程当前是否已在临界区（同线程嵌套不再开第二个 fd 加锁）


# ------------------------------------------------------------------ 小工具
def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _fail(reason: str, message: str) -> dict:
    """失败信封（`reason` 只用于路由层选状态码，不透传给客户端）。"""
    return {"success": False, "reason": reason, "message": message}


def _store_path(upload_dir=None) -> Path:
    """批次记录文件路径（在**调用时**解析 uploads 根目录，测试 monkeypatch 才生效）。"""
    return storage._resolve_upload_dir(upload_dir) / JOBS_NAME


def _lock_path(upload_dir=None) -> Path:
    """跨进程锁文件：与记录同目录的 `<记录名>.lock`。"""
    p = _store_path(upload_dir)
    return p.with_name(p.name + ".lock")


@contextlib.contextmanager
def _store_guard(upload_dir=None):
    """一次「读-改-写」的完整互斥：进程内 RLock → 跨进程文件锁。

    同线程嵌套（`submit_job` → `_correct_stale` 之类）只拿一次文件锁：
    `flock` 按打开的文件描述符算，同一线程再开一个 fd 锁同一文件会被自己挡住。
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
        with file_lock(_lock_path(upload_dir)):
            _TL.depth = 1
            try:
                yield
            finally:
                del _TL.depth


# ------------------------------------------------------------------ 存储层
def _load(path: Path) -> tuple[str, list]:
    """读记录。返回 `("ok"|"missing"|"corrupt", jobs)`。

    任何结构不符都算 `corrupt`（不静默清空、不改写原文件）。
    `PermissionError`（Windows 上被别的进程短暂占用）退避重读 `IO_RETRIES` 次。
    """
    if not path.is_file():
        return "missing", []
    text = None
    for attempt in range(IO_RETRIES):
        try:
            text = path.read_text(encoding="utf-8")
            break
        except PermissionError:
            if attempt == IO_RETRIES - 1:
                return "corrupt", []
            time.sleep(IO_RETRY_DELAY * (attempt + 1))
        except Exception:  # noqa: BLE001 —— 读不出来就按损坏处理（不覆盖）
            return "corrupt", []
    if text is None:
        return "corrupt", []
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001
        return "corrupt", []
    if not isinstance(data, dict):
        return "corrupt", []
    jobs = data.get("jobs")
    if not isinstance(jobs, list) or not all(isinstance(j, dict) for j in jobs):
        return "corrupt", []
    return "ok", jobs


def _save(path: Path, jobs: list) -> None:
    """原子写（临时文件 + `os.replace`）。Windows 占用退避重试，仍失败**抛错**不假装成功。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"version": SCHEMA_VERSION, "jobs": jobs}, ensure_ascii=False, indent=1)
    tmp = path.with_suffix(path.suffix + ".tmp")
    last_err: OSError | None = None
    for attempt in range(IO_RETRIES):
        try:
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(path)
            return
        except PermissionError as exc:
            last_err = exc
            time.sleep(IO_RETRY_DELAY * (attempt + 1))
    raise last_err if last_err is not None else OSError("批次记录写入失败")


def _find(jobs: list, job_id: str) -> dict | None:
    target = str(job_id or "")
    for job in jobs:
        if str(job.get("job_id")) == target:
            return job
    return None


def _order_key(index: int, job: dict) -> tuple:
    """排序键：`created_at` 升序；同秒时靠列表下标定先后（存储是新→旧，下标大的更早）。

    同一秒内提交多个批次是常态（测试里是必然），没有这个 tiebreak 队列顺序会乱。
    """
    return (str(job.get("created_at") or ""), -index)


def _sorted_desc(jobs: list) -> list:
    """新 → 旧。"""
    pairs = list(enumerate(jobs))
    pairs.sort(key=lambda p: _order_key(p[0], p[1]), reverse=True)
    return [j for _, j in pairs]


def _counts(items: list) -> dict:
    """派生计数（不落盘）。`total` 恒等于条目数。"""
    out = {"total": len(items), "done": 0, "failed": 0, "skipped": 0,
           "interrupted": 0, "pending": 0, "running": 0}
    for it in items:
        state = it.get("state")
        if state in out and state != "total":
            out[state] += 1
    return out


def _queue_positions(jobs: list) -> dict:
    """`queued` 批次的排队位次（0 起，按 FIFO 顺序）。"""
    pairs = [(i, j) for i, j in enumerate(jobs) if j.get("state") == "queued"]
    pairs.sort(key=lambda p: _order_key(p[0], p[1]))
    return {str(j.get("job_id")): pos for pos, (_, j) in enumerate(pairs)}


def _correct_stale(jobs: list) -> bool:
    """中断校正：`queued/running` 但不在本进程 `_ACTIVE` → 上一进程遗留，整批 `interrupted`。

    已完成（`done/failed/skipped`）的项原样保留 —— 分数与待复核记录不动；
    只把 `pending` / `running` 项改为 `interrupted`（不补半成品字段、不续跑）。
    """
    changed = False
    for job in jobs:
        if job.get("state") not in ("queued", "running"):
            continue
        if str(job.get("job_id")) in _ACTIVE:
            continue
        job["state"] = "interrupted"
        job["finished_at"] = job.get("finished_at") or _now()
        for item in job.get("items") or []:
            if item.get("state") in ("pending", "running"):
                item["state"] = "interrupted"
                item["reason"] = MSG_INTERRUPTED
                for key in ("score", "risk_level", "risk_text", "usability",
                            "usability_text", "kernel_used", "final_status"):
                    item[key] = None
        changed = True
    return changed


def _serialize(job: dict, jobs: list) -> dict:
    """对外视图：补派生字段 `counts` / `queue_position`（`queue_position` 仅 queued 有值）。"""
    items = [dict(it) for it in (job.get("items") or [])]
    items.sort(key=lambda it: _safe_int(it.get("index")))
    out = {k: job.get(k) for k in ("job_id", "state", "kernel", "case_id",
                                   "created_at", "started_at", "finished_at")}
    state = job.get("state")
    out["queue_position"] = (_queue_positions(jobs).get(str(job.get("job_id")))
                             if state == "queued" else None)
    out["counts"] = _counts(items)
    out["items"] = items
    return out


def _safe_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _new_job_id(existing_ids) -> str:
    """`b_` + `YYYYMMDD_HHMMSS` + `_` + 4 位小写十六进制；与已有 id 撞了就重抽。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    taken = {str(x) for x in (existing_ids or ())}
    for _ in range(32):
        cand = "b_%s_%s" % (stamp, secrets.token_hex(2))
        if cand not in taken:
            return cand
    return "b_%s_%s" % (stamp, secrets.token_hex(2))


def _trim(jobs: list) -> list:
    """只留最近 `MAX_JOBS` 条（新→旧）；`queued/running` 永不淘汰（保护性跳过）。"""
    if len(jobs) <= MAX_JOBS:
        return jobs
    ordered = _sorted_desc(jobs)
    kept = ordered[:MAX_JOBS]
    for job in ordered[MAX_JOBS:]:
        if job.get("state") in ("queued", "running"):
            kept.append(job)
    return kept


def _new_item(index: int, name: str, size: int) -> dict:
    """一条条目的初始形态（字段齐全，避免下游到处 `.get` 判空）。"""
    return {
        "index": index,
        "original_name": name,
        "filename": None,
        "sha256": None,
        "size": size,
        "state": "pending",
        "score": None,
        "risk_level": None,
        "risk_text": None,
        "usability": None,
        "usability_text": None,
        "kernel_used": None,
        "final_status": None,
        "final_channel": None,   # 内部：供 record_analysis 用，页面不渲染
        "final_source": None,    # 内部诊断：live / cached / fallback（不渲染、不进 CSV）
        "reason": None,
    }


# ------------------------------------------------------------------ 提交
def _valid_kernel(kernel) -> bool:
    """检测模式白名单（`auto` + 4 个公开内核）。不用 `kernels_status()`：注册表异常不该把提交变 500。"""
    return isinstance(kernel, str) and kernel in analysis.PUBLIC_KERNELS


def submit_job(parts, kernel="auto", upload_dir=None) -> dict:
    """受理一批送检。

    参数：
        parts: `[{"name": <原始文件名>, "data": <完整字节>}]`，按提交顺序（路由已整份读好）
        kernel: `auto`（缺省）或 4 个公开内核之一
        upload_dir: 测试注入用（默认项目 `uploads/`）

    顺序（不可调换）：
        ① 入参校验（模式 / 张数）→ ② 读记录（损坏 503）→ ③ 逐项校验 + 批内去重（纯内存）
        → ④ 一个能送的都没有 → 400 → ⑤ 中断校正 + 容量检查（满 → 429）
        → ⑥ 存证落盘 → ⑦ 写记录 + 同锁登记 `_ACTIVE`。

    被拒（400 / 429 / 503 / 500）时**不落任何文件、不建批次**（不会在 `uploads/default/`
    留下孤儿文件）。
    """
    raw_kernel = kernel if isinstance(kernel, str) else ""
    chosen = raw_kernel.strip() or "auto"
    if not _valid_kernel(chosen):
        return _fail("bad_kernel", MSG_BAD_KERNEL_TMPL % (chosen[:40],
                                                          " / ".join(analysis.PUBLIC_KERNELS)))

    incoming = [p for p in (parts or []) if isinstance(p, dict)]
    count = len(incoming)
    if count == 0:
        return _fail("no_files", MSG_NO_FILES)
    if count > MAX_FILES:
        return _fail("too_many", MSG_TOO_MANY_TMPL % count)

    path = _store_path(upload_dir)
    job_id = ""
    with _store_guard(upload_dir):
        kind, jobs = _load(path)
        if kind == "corrupt":
            return _fail("corrupt", MSG_CORRUPT)

        # ③ 逐项校验 + 批内去重（纯内存，不落盘、不改存储）
        records: list[dict] = []
        pending: list[tuple[dict, dict]] = []
        seen: dict[str, int] = {}
        for pos, part in enumerate(incoming, start=1):
            name = str(part.get("name") or "")
            data = part.get("data") or b""
            if not isinstance(data, (bytes, bytearray)):
                data = b""
            rec = _new_item(pos, name, len(data))
            ok, reason = storage.validate_file(name, len(data))
            if not ok:
                rec["state"] = "failed"
                rec["reason"] = reason
                records.append(rec)
                continue
            digest = storage.sha256_bytes(bytes(data))
            rec["sha256"] = digest
            if digest in seen:
                rec["state"] = "skipped"
                rec["reason"] = MSG_DUP_TMPL % seen[digest]
                records.append(rec)
                continue
            seen[digest] = pos
            pending.append((rec, part))
            records.append(rec)

        if not pending:
            return _fail("nothing", MSG_NOTHING_TMPL % (records[0]["reason"] if records else ""))

        # ⑤ 中断校正（上一进程遗留的不占名额）→ 容量检查
        _correct_stale(jobs)
        active = [j for j in jobs if j.get("state") in ("queued", "running")]
        if len(active) >= MAX_ACTIVE:
            return _fail("queue_full", MSG_QUEUE_FULL)

        # ⑥ 存证落盘（与单张 multipart 同一函数、同一命名、同一 uploads/default/）
        for rec, part in pending:
            saved = storage.handle_upload(bytes(part.get("data") or b""), rec["original_name"],
                                          case_id=CASE_ID, upload_dir=upload_dir)
            if not saved.get("success"):
                rec["state"] = "failed"
                rec["reason"] = str(saved.get("message") or MSG_ANALYZE_BOOM)
                continue
            info = saved["data"]
            rec["filename"] = info["filename"]
            rec["sha256"] = info["sha256"]
            rec["size"] = info["size"]
            rec["state"] = "pending"

        if not any(r.get("state") == "pending" for r in records):
            first = next((r["reason"] for r in records if r.get("reason")), "")
            return _fail("nothing", MSG_NOTHING_TMPL % first)

        # ⑦ 写记录（`_ACTIVE.add` 与写在同一次 `_LOCK` 内，读路径看不到中间态）
        job_id = _new_job_id([j.get("job_id") for j in jobs])
        job = {
            "job_id": job_id,
            "state": "queued",
            "kernel": chosen,
            "case_id": CASE_ID,
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
            "items": records,
        }
        jobs = [job] + list(jobs)
        jobs = _trim(jobs)
        try:
            _save(path, jobs)
        except Exception as exc:  # noqa: BLE001 —— 写失败如实返回，不假装成功
            log.warning("[batch] 批次记录保存失败：%s", exc)
            return _fail("save_failed", MSG_SAVE_FAIL)
        _ACTIVE.add(job_id)
        view = _serialize(job, jobs)

    # 起 worker 与唤醒都在锁外（worker 一起就会来抢同一把锁）
    _ensure_worker()
    _WAKE.set()
    return {"success": True, "data": {"job": view}}


# ------------------------------------------------------------------ 读取
def list_jobs(upload_dir=None) -> dict:
    """最近 `LIST_LIMIT` 条批次摘要（新 → 旧，**不含 `items`**）。"""
    path = _store_path(upload_dir)
    with _store_guard(upload_dir):
        kind, jobs = _load(path)
        if kind == "corrupt":
            return _fail("corrupt", MSG_CORRUPT)
        if _correct_stale(jobs):
            try:
                _save(path, jobs)
            except Exception as exc:  # noqa: BLE001 —— 校正写回失败不改变本次返回
                log.warning("[batch] 中断校正写回失败：%s", exc)
        out = []
        for job in _sorted_desc(jobs)[:LIST_LIMIT]:
            view = _serialize(job, jobs)
            view.pop("items", None)
            out.append(view)
    return {"success": True, "data": {"jobs": out}}


def get_job(job_id, upload_dir=None) -> dict:
    """取单个批次详情（含 `items`）；读取时做中断校正。"""
    jid = str(job_id or "")
    path = _store_path(upload_dir)
    with _store_guard(upload_dir):
        kind, jobs = _load(path)
        if kind == "corrupt":
            return _fail("corrupt", MSG_CORRUPT)
        if not JOB_ID_RE.match(jid):
            return _fail("not_found", MSG_NOT_FOUND)
        target = _find(jobs, jid)
        if target is None:
            return _fail("not_found", MSG_NOT_FOUND)
        if _correct_stale(jobs):
            try:
                _save(path, jobs)
            except Exception as exc:  # noqa: BLE001
                log.warning("[batch] 中断校正写回失败：%s", exc)
        view = _serialize(target, jobs)
    return {"success": True, "data": {"job": view}}


# ------------------------------------------------------------------ 内核标签 / CSV
def kernel_label(provider) -> str:
    """内核实测标签：优先 `/api/kernels` 的 `label`（有 `note` 时括注），否则回落兜底表。

    与 `revamp.js` 的 `RV.kernelLabel` 同一套取法，CSV 的「实际内核」列与页面显示一致。
    """
    key = str(provider or "").strip()
    if not key:
        return ""
    try:
        for item in analysis.kernels_status():
            if str(item.get("provider")) == key:
                label = str(item.get("label") or "")
                note = str(item.get("note") or "")
                if label:
                    return "%s（%s）" % (label, note) if note else label
    except Exception as exc:  # noqa: BLE001 —— 注册表读不到就回落兜底表，不让导出失败
        log.warning("[batch] 读取内核标签失败：%s", exc)
    return _FALLBACK_LABELS.get(key, key)


def _csv_cell(value) -> str:
    """单元格转义：先公式注入前置 `'`，再按 RFC 4180 加双引号（顺序固定）。"""
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r", "\n"):
        text = "'" + text
    if any(ch in text for ch in (",", '"', "\n", "\r")):
        text = '"' + text.replace('"', '""') + '"'
    return text


def _csv_row(values) -> str:
    return ",".join(_csv_cell(v) for v in values)


def _build_csv(job: dict) -> bytes:
    """整份 CSV（UTF-8 **BOM** + CRLF + 一行一张，`index` 升序）。"""
    items = sorted(job.get("items") or [], key=lambda it: _safe_int(it.get("index")))
    lines = [_csv_row(CSV_HEADER)]
    for it in items:
        score = it.get("score")
        lines.append(_csv_row((
            it.get("index"),
            it.get("original_name") or "",
            it.get("filename") or "",
            ITEM_STATE_TEXT.get(str(it.get("state") or ""), str(it.get("state") or "")),
            "" if score is None else score,
            it.get("risk_level") or "",
            it.get("usability_text") or "",
            kernel_label(it.get("kernel_used")) if it.get("kernel_used") else "",
            it.get("sha256") or "",
            it.get("reason") or "",
        )))
    body = "\r\n".join(lines) + "\r\n"
    return b"\xef\xbb\xbf" + body.encode("utf-8")


def export_csv(job_id, upload_dir=None) -> dict:
    """导出 CSV。`queued/running` → 409；不存在 → 404；记录损坏 → 503。"""
    jid = str(job_id or "")
    path = _store_path(upload_dir)
    with _store_guard(upload_dir):
        kind, jobs = _load(path)
        if kind == "corrupt":
            return _fail("corrupt", MSG_CORRUPT)
        if not JOB_ID_RE.match(jid):
            return _fail("not_found", MSG_NOT_FOUND)
        target = _find(jobs, jid)
        if target is None:
            return _fail("not_found", MSG_NOT_FOUND)
        if _correct_stale(jobs):
            try:
                _save(path, jobs)
            except Exception as exc:  # noqa: BLE001
                log.warning("[batch] 中断校正写回失败：%s", exc)
        if target.get("state") in ("queued", "running"):
            return _fail("not_finished", MSG_NOT_FINISHED)
        body = _build_csv(target)
    filename = "VeriLens批量送检_%s.csv" % jid
    ascii_name = "VeriLens-batch_%s.csv" % jid
    return {"success": True, "data": {"body": body, "filename": filename,
                                      "ascii_name": ascii_name, "job_id": jid,
                                      "quoted": quote(filename, safe="")}}


# ------------------------------------------------------------------ worker / 队列
def _ensure_worker() -> None:
    """惰性启动 worker（一个进程一个 daemon 线程）。已在跑则什么都不做。"""
    global _THREAD
    with _LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return
        _THREAD = threading.Thread(target=_worker_loop, name="verilens-batch", daemon=True)
        _THREAD.start()


def _worker_loop() -> None:
    """worker 主循环：把能处理的批次跑完就等唤醒（最坏 0.5 秒兜底）。异常绝不能让线程死掉。

    `_THREAD` 不再是「我自己」时退出：正常运行时 `_ensure_worker` 只起一个线程，
    退出条件只在测试把 `_THREAD` 复位（`monkeypatch` 撤销）时成立 —— 这样 daemon 线程
    不会跨用例存活去抢下一个用例的假推理。
    """
    me = threading.current_thread()
    while True:
        if _THREAD is not me:
            return
        try:
            handled = process_pending()
        except Exception as exc:  # noqa: BLE001 —— worker 线程不能死
            log.warning("[batch] worker 异常：%s", exc)
            handled = 0
        if handled == 0:
            _WAKE.wait(0.5)
            _WAKE.clear()


def process_pending(upload_dir=None) -> int:
    """把当前所有可见的 `queued` 批次按 FIFO 顺序**同步**处理完，返回处理的批次数。

    worker 线程与测试共用这个入口（测试用它代替真实线程，避免真跑推理）。
    只处理 `job_id ∈ _ACTIVE` 的批次：不在 `_ACTIVE` 的是上一进程遗留，**不续跑**。
    """
    handled = 0
    while True:
        job_id = None
        path = _store_path(upload_dir)
        with _store_guard(upload_dir):
            kind, jobs = _load(path)
            if kind != "ok":
                return handled
            queued = [(i, j) for i, j in enumerate(jobs)
                      if j.get("state") == "queued" and str(j.get("job_id")) in _ACTIVE]
            if not queued:
                return handled
            queued.sort(key=lambda p: _order_key(p[0], p[1]))
            target = queued[0][1]
            target["state"] = "running"
            target["started_at"] = target.get("started_at") or _now()
            try:
                _save(path, jobs)
            except Exception as exc:  # noqa: BLE001 —— 起不来就别假装在跑
                log.warning("[batch] 批次 %s 启动落盘失败：%s", target.get("job_id"), exc)
                return handled
            job_id = str(target.get("job_id"))
        try:
            _run_job(job_id, upload_dir)
        except Exception as exc:  # noqa: BLE001 —— 一批出错不拖垮 worker
            log.warning("[batch] 批次 %s 处理异常：%s", job_id, exc)
        finally:
            _ACTIVE.discard(job_id)
        handled += 1


def _run_job(job_id: str, upload_dir=None) -> None:
    """处理一个批次：按 `index` 升序逐张（任何时刻最多 1 张 `running`）。失败项不中断后续项。"""
    while True:
        path = _store_path(upload_dir)
        with _store_guard(upload_dir):
            kind, jobs = _load(path)
            if kind != "ok":
                return
            job = _find(jobs, job_id)
            if job is None or job.get("state") not in ("running", "queued"):
                return
            items = job.get("items") or []
            todo = sorted((it for it in items if it.get("state") == "pending"),
                          key=lambda it: _safe_int(it.get("index")))
            if not todo:
                if job.get("state") != "done":
                    job["state"] = "done"
                    job["finished_at"] = job.get("finished_at") or _now()
                    try:
                        _save(path, jobs)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("[batch] 批次 %s 收尾落盘失败：%s", job_id, exc)
                return
            item = todo[0]
            item["state"] = "running"
            try:
                _save(path, jobs)     # 先落盘再分析：刷新页面看到的是真实进度
            except Exception as exc:  # noqa: BLE001
                log.warning("[batch] 批次 %s 落盘失败：%s", job_id, exc)
                return
            index = _safe_int(item.get("index"))
            snapshot = dict(item)
            kernel = str(job.get("kernel") or "auto")
            case_id = str(job.get("case_id") or CASE_ID)

        outcome = _analyze_item(snapshot, kernel, upload_dir)   # 推理不持锁

        with _store_guard(upload_dir):
            kind, jobs = _load(path)
            if kind != "ok":
                return
            job = _find(jobs, job_id)
            if job is None:
                return
            items = job.get("items") or []
            target = next((it for it in items if _safe_int(it.get("index")) == index), None)
            if target is None:
                return
            for key, value in (outcome.get("fields") or {}).items():
                target[key] = value
            target["state"] = outcome.get("state") or "failed"
            target["reason"] = outcome.get("reason")
            if not any(it.get("state") in ("pending", "running") for it in items):
                job["state"] = "done"
                job["finished_at"] = job.get("finished_at") or _now()
            try:
                _save(path, jobs)
            except Exception as exc:  # noqa: BLE001
                log.warning("[batch] 批次 %s 结果落盘失败：%s", job_id, exc)
                return
            done_item = dict(target)
            job_view = {"job_id": job_id, "case_id": case_id}

        # 锁外三步（档案 / 待复核 / 审计）：任一步失败都不改项状态、不阻塞下一张
        _post_actions(job_view, done_item, outcome, upload_dir)


def _auto_kernel_of(guess) -> str | None:
    """「自动（按图像类型）」要跟的建议内核 —— 只认**公开可选**的对外内核。

    背景（2027-01-02，QA I-01）：单张工作台的口径是「先推测图像类型 → 把下拉预选成建议内核
    → 用**那个内核**分析（`selection_source="auto"`）」。批量若在 `kernel="auto"` 时直接调
    `run_analysis(kernel="auto")`，深度通道会落到默认的自然照片内核（`dfst`），手机截图被送进
    自然照片模型、再叠加 `guess_domain="ui"` → `domain_match=mismatched` → 效果是「篡改件被判
    0 分 / 低 / 不可用」，与单张不同口径。所以自动模式在这里按建议内核改道。

    只接受 `analysis.PUBLIC_KERNELS` 里除 `auto` 以外的名字（= `/api/kernels` 里
    `selectable=True` 的那 4 个：ui_unet / doc_unet / traditional / daily_image）：
    内部通道（dfst / open_vmunet / ai_generated）永远不在候选里；建议缺失、非字符串、
    不在白名单 → 返回 None（调用方保持 legacy `auto` 回落）。
    """
    if not isinstance(guess, dict):
        return None
    candidate = guess.get("kernel")
    if not isinstance(candidate, str) or not candidate:
        return None
    return candidate if candidate in AUTO_FOLLOW_KERNELS else None


def _analyze_item(item: dict, kernel: str, upload_dir=None) -> dict:
    """分析一张图。**只调既有编排层**，不自己算分、不自己定档。

    `kernel` 是**批次级**的检测模式（用户选的）。当它是 `auto` 且域推测可用、建议内核是公开
    可选内核时，按建议内核调 `run_analysis`（见 `_auto_kernel_of` 的说明）；显式指定内核时
    一律不动。两种情形都按单张前端的同一判定式给 `selection_source`。

    返回 `{"state": "done"|"failed", "fields": {...}, "reason": str|None, ...}`。
    """
    fields = {"score": None, "risk_level": None, "risk_text": None, "usability": None,
              "usability_text": None, "kernel_used": None, "final_status": None,
              "final_channel": None, "final_source": None}
    filename = str(item.get("filename") or "")
    path = storage._resolve_upload_dir(upload_dir) / storage.sanitize_case_id(CASE_ID) / filename

    # 域推测：只读字节、不落盘；不可用 / 异常 → 不传（与单张前端同一分支）
    guess = None
    try:
        if filename and path.is_file():
            g = domain_guess.guess_bytes(path.read_bytes())
            if isinstance(g, dict) and g.get("available"):
                guess = g
    except Exception as exc:  # noqa: BLE001 —— 推测失败不该拖垮分析
        log.warning("[batch] 域推测失败（按不可用处理）：%s", exc)
        guess = None
    guess_domain = guess.get("domain") if guess else None
    guess_conf = guess.get("confidence") if guess else None

    effective = kernel
    selection_source = "manual"
    if kernel == "auto":
        followed = _auto_kernel_of(guess)
        if followed:                      # 自动 + 可用域推测 → 走「单张默认路径」建议的内核
            effective = followed
            selection_source = "auto"
    elif guess and str(guess.get("kernel") or "") == kernel:
        selection_source = "auto"         # 显式指定且恰好等于建议内核（与单张同一判定式）

    try:
        result = analysis.run_analysis(str(path), kernel=effective, guess_domain=guess_domain,
                                       guess_confidence=guess_conf,
                                       selection_source=selection_source, params=None)
    except Exception as exc:  # noqa: BLE001 —— 不落堆栈、不带路径
        log.warning("[batch] 单张分析异常：%s", exc)
        return {"state": "failed", "fields": fields, "reason": MSG_ANALYZE_BOOM}
    if not isinstance(result, dict):
        return {"state": "failed", "fields": fields, "reason": MSG_ANALYZE_BOOM}
    if "error" in result:
        msg = str(result.get("error") or "").strip() or MSG_ANALYZE_BOOM
        return {"state": "failed", "fields": fields, "reason": msg}

    final = result.get("final")
    final = final if isinstance(final, dict) else {}
    status = final.get("status")
    fields["final_status"] = status
    fields["final_source"] = final.get("source")

    if status == "failed":
        # 两条通道都不可用：无可用结论（与单张 503 同文案），不写分数、不进待复核
        reason = str(final.get("conclusion") or "").strip() or MSG_ANALYZE_BOOM
        return {"state": "failed", "fields": fields, "reason": reason}

    reading = final.get("reading")
    reading = reading if isinstance(reading, dict) else {}
    usability = reading.get("usability")
    fields.update({
        "score": final.get("score"),
        "risk_level": final.get("risk_level"),
        "risk_text": final.get("risk_text"),
        "usability": usability,
        "usability_text": USABILITY_TEXT.get(str(usability or "")),
        "kernel_used": result.get("kernel_used"),
        "final_channel": final.get("final_channel"),
    })
    return {"state": "done", "fields": fields, "reason": None,
            "conclusion": str(final.get("conclusion") or ""),
            "params_used": final.get("params_used")}


def _post_actions(job: dict, item: dict, outcome: dict, upload_dir=None) -> None:
    """`done` 后的三件后台动作（全部在批次锁之外；任一步失败只记 warning）。

    1. `storage.record_analysis` —— 与 `/api/analyze` 同一份字段，历史档案能看到最近结论；
    2. `review_store.sync_item` —— 与单张同一入口、同一去重键 `(case_id, sha256)`、
       同一降档规则（档位 ∈ {中, 高, 严重} 入队，否则按既有规则移出 / 标失效）；
    3. `audit_log.record("analyze")` —— 事件名沿用既有 `analyze`（不新增事件类型），
       detail 里只放标量，另加 `batch_job` 标明来自哪个批次。
    """
    job_id = str(job.get("job_id") or "")
    case_id = str(job.get("case_id") or CASE_ID)
    filename = str(item.get("filename") or "")
    state = str(item.get("state") or "")
    fields = outcome.get("fields") or {}

    if state == "done":
        try:
            storage.record_analysis(case_id, filename, {
                "score": fields.get("score"),
                "risk_level": fields.get("risk_level"),
                "risk_text": fields.get("risk_text"),
                "final_channel": fields.get("final_channel"),
                "kernel_used": fields.get("kernel_used"),
                "status": fields.get("final_status"),
                "params_used": outcome.get("params_used"),
                "params_nondefault": False,
            }, upload_dir=upload_dir)
        except Exception as exc:  # noqa: BLE001 —— 档案是旁路
            log.warning("[batch] 档案摘要写入失败 %s：%s", filename, exc)
        try:
            review_store.sync_item({
                "case_id": case_id,
                "filename": filename,
                "original_name": item.get("original_name") or filename,
                "sha256": item.get("sha256"),
                "score": fields.get("score"),
                "risk_level": fields.get("risk_level"),
                "conclusion": str(outcome.get("conclusion") or ""),
                "kernel_used": fields.get("kernel_used") or "",
            }, upload_dir=upload_dir)
        except Exception as exc:  # noqa: BLE001 —— 待复核是旁路
            log.warning("[batch] 待复核同步失败 %s：%s", filename, exc)

    try:
        if state == "done":
            audit_log.record("analyze", actor="本机", case_id=case_id, filename=filename,
                             result="ok", upload_dir=upload_dir,
                             detail={"score": fields.get("score"),
                                     "risk_level": fields.get("risk_level") or "",
                                     "kernel_used": fields.get("kernel_used") or "",
                                     "params_nondefault": False,
                                     "batch_job": job_id})
        else:
            audit_log.record("analyze", actor="本机", case_id=case_id, filename=filename,
                             result="failed", upload_dir=upload_dir,
                             detail={"reason": str(outcome.get("reason") or "")[:120],
                                     "batch_job": job_id})
    except Exception as exc:  # noqa: BLE001 —— 审计是旁路
        log.warning("[batch] 审计写入失败 %s：%s", filename, exc)
