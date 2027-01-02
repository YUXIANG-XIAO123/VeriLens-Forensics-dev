"""报告存证记录（/verify 页面自用）—— 侧写读写与核验服务。

口径（与 PRD / 架构裁定一致）：
- 报告生成时，`generate_report()` 在 PDF **同目录同名前缀**旁路写一份
  `outputs/reports/<report_id>.json`（单报告单文件，不建索引，无锁）。
- 该记录只是一份**同机普通文件**：与 PDF 同目录同权限 —— 能改 PDF 的人也能改它。
  它只能回答「此刻这份文件与记录是否一致」，**不提供 HMAC / 数字签名 / 证书 /
  可信时间戳**，更不构成任何效力认定。
- 核验只吐摘要：接口响应绝不含路径、`case_id`、原图 / 证据图、下载链接与内部内核名；
  上传的 PDF 只在内存里算一次 SHA-256，不落盘、不进日志、不进响应、不写审计。
- 旧报告（没有 `.json`）走降级口径：仍可确认编号对应文件存在，并现算 SHA-256 供比对，
  比对基准为现算值（`baseline="current"`）；`.json` 存在但损坏/非法时**不降级**，
  直接 500（损坏本身就是完整性信号，静默降级会误导）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

# 严格报告编号：VL-<YYYYMMDD>-<HHMMSS>-<8 位小写 hex | noimg>
ID_RE = re.compile(r"^VL-\d{8}-\d{6}-(?:[0-9a-f]{8}|noimg)$")
# 路径寻址前的最后一层防御（与 report_generator.REPORT_ID_RE 同义，避免循环 import）
PATH_ID_RE = re.compile(r"^[A-Za-z0-9\-]{4,64}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# 默认存证记录目录：与 report_generator.DEFAULT_REPORT_DIR 同一路径（测试可注入）
DEFAULT_OUT_DIR = Path(__file__).resolve().parents[2] / "outputs" / "reports"

# 接口 / 服务层中文消息（逐字，与 PRD §6.3、架构 §1.3 一致）
MSG_EMPTY_ID = "请填写报告编号。"
MSG_BAD_FORMAT = "编号格式不对：应形如 VL-20270102-153012-3efd03b4（或后缀为 noimg）。"
MSG_EMPTY_FILE = "你上传的文件是空的（0 字节）。"
MSG_NOT_PDF = "你上传的不是 PDF 文件（文件头不是 %PDF）。"
MSG_CORRUPT = "存证记录损坏，无法核验该编号。请稍后重试。"
MSG_READ_FAIL = "读取报告文件失败，请稍后重试。"
MSG_INTERNAL = "核验暂时不可用，请稍后重试。"

# 存证记录 schema v1 的键与顺序（写盘白名单：多余键一律丢弃）
RECORD_KEYS = (
    "v",
    "report_id",
    "generated_at",
    "recorded_at",
    "sha256",
    "size",
    "file_name",
    "image_sha256",
    "score",
    "risk_level",
    "risk_text",
    "kernel_used",
    "kernel_label",
    "reading_usability",
    "reading_headline",
)

# 出口白名单（11 键）：接口 record 视图只允许这 11 个键
VIEW_KEYS = (
    "generated_at",
    "sha256",
    "size",
    "file_name",
    "image_sha256",
    "score",
    "risk_level",
    "risk_text",
    "kernel_label",
    "usability_text",
    "reading_headline",
)

# 送检文件名回显上限（与报告封面同一字段）
FILE_NAME_MAX = 80
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _dir(out_dir=None) -> Path:
    """存证记录目录：注入优先，否则用模块级 DEFAULT_OUT_DIR（测试会 monkeypatch）。"""
    if out_dir is not None:
        return Path(out_dir)
    return Path(DEFAULT_OUT_DIR)


def _ok(data: dict) -> dict:
    return {"success": True, "status": 200, "data": data}


def _fail(status: int, message: str) -> dict:
    return {"success": False, "status": status, "message": message}


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _as_text(value):
    """非空字符串原样返回，其余一律 None（不把数字 / 布尔 / 空串当文本）。"""
    if isinstance(value, str) and value != "":
        return value
    return None


def sanitize_file_name(name) -> str | None:
    """送检文件名清洗：只取 basename（POSIX 与 Windows 两种分隔符），去控制字符，≤80 字符。

    - 非字符串 / 空串 / 清洗后为空 → None（不编造）。
    - 超过 80 字符：截断到 79 字符并补 `…`（总长 ≤ 80）。
    """
    if not isinstance(name, str):
        return None
    text = name.replace("\\", "/").rsplit("/", 1)[-1]
    text = _CTRL_RE.sub("", text).strip()
    if not text:
        return None
    if len(text) > FILE_NAME_MAX:
        text = text[: FILE_NAME_MAX - 1] + "…"
    return text


def normalize_report_id(raw) -> str | None:
    """规范化并校验报告编号；不合法返回 None。

    规则：去首尾空白 → 前 3 字符按 `VL-`（大小写不敏感）统一 → 按 `-` 切分必须恰 4 段
    → 末段小写 → 过严格正则。**不做整段文本提取**（接口保持确定；提取在前端做）。
    """
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or len(text) > 64:
        return None
    if text[:3].lower() == "vl-":
        text = "VL-" + text[3:]
    parts = text.split("-")
    if len(parts) != 4:
        return None
    parts[3] = parts[3].lower()
    text = "-".join(parts)
    if not ID_RE.match(text) or not PATH_ID_RE.match(text):
        return None
    return text


def _valid_id(report_id) -> bool:
    return (isinstance(report_id, str)
            and bool(ID_RE.match(report_id))
            and bool(PATH_ID_RE.match(report_id)))


def write_record(report_id: str, record: dict, out_dir=None) -> bool:
    """原子写存证记录 `<dir>/<report_id>.json`。成功 True；**任何异常都不外抛**，返回 False。

    - 白名单裁剪（`RECORD_KEYS` 顺序，`v` 强制为 `SCHEMA_VERSION`），多余键丢弃；
    - 写临时文件 `.<id>.json.tmp` 再 `os.replace` 到 `<id>.json`（同目录，覆盖同名）；
    - 失败时尽力删除临时文件并 `log.warning`（不写绝对路径）。
    """
    tmp_path = None
    try:
        if not _valid_id(report_id) or not isinstance(record, dict):
            return False
        clean = {}
        for key in RECORD_KEYS:
            clean[key] = SCHEMA_VERSION if key == "v" else record.get(key)
        sha = clean.get("sha256")
        if not isinstance(sha, str) or not SHA256_RE.match(sha):
            return False
        directory = _dir(out_dir)
        directory.mkdir(parents=True, exist_ok=True)
        tmp_path = directory / (".%s.json.tmp" % report_id)
        target = directory / ("%s.json" % report_id)
        tmp_path.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(tmp_path), str(target))
        return True
    except Exception as exc:
        log.warning("[attest] 写存证记录失败：%s", exc)
        if tmp_path is not None:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except Exception:
                pass
        return False


def load_record(report_id: str, out_dir=None) -> tuple:
    """读存证记录，返回 `(state, record)`：

    - `("absent", None)`：`.json` 不存在（旧报告，走降级口径）；
    - `("ok", dict)`：合法 JSON 对象且 `sha256` 是 64 位小写 hex；
    - `("corrupt", None)`：存在但不可读 / 非法 JSON / 非对象 / `sha256` 非法（**不降级**）。
    """
    try:
        if not _valid_id(report_id):
            return ("absent", None)
        path = _dir(out_dir) / ("%s.json" % report_id)
        if not path.is_file():
            return ("absent", None)
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return ("corrupt", None)
        if not isinstance(rec, dict):
            return ("corrupt", None)
        sha = rec.get("sha256")
        if not isinstance(sha, str) or not SHA256_RE.match(sha):
            return ("corrupt", None)
        return ("ok", rec)
    except Exception:
        return ("corrupt", None)


def _usability_text(key):
    """把记录的 reading_usability 映射成与 PDF 同一张表的中文短语（惰性 import 复用单一数据源）。"""
    if not isinstance(key, str) or not key:
        return None
    try:
        from . import report_generator as _rg
        table = getattr(_rg, "_USABILITY_TEXT", None) or {}
        fallback = getattr(_rg, "_USABILITY_FALLBACK", "受限 · 需人工复核")
    except Exception:
        table = {"usable": "可用 · 仅供辅助筛查", "limited": "受限 · 需人工复核", "unusable": "不可用"}
        fallback = "受限 · 需人工复核"
    return table.get(key, fallback)


def _record_view(rec: dict) -> dict:
    """接口出口的 record 白名单视图（11 键）：绝不含 `v` / `recorded_at` / `kernel_used` / 未知键。"""
    rec = rec if isinstance(rec, dict) else {}
    us = _usability_text(rec.get("reading_usability"))
    head = _as_text(rec.get("reading_headline"))
    if us is None and head is None:
        us = None
        head = None
    size = rec.get("size")
    if isinstance(size, bool) or not isinstance(size, int):
        size = None
    score = rec.get("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        score = None
    return {
        "generated_at": _as_text(rec.get("generated_at")),
        "sha256": rec.get("sha256"),
        "size": size,
        "file_name": _as_text(rec.get("file_name")),
        "image_sha256": _as_text(rec.get("image_sha256")),
        "score": score,
        "risk_level": _as_text(rec.get("risk_level")),
        "risk_text": _as_text(rec.get("risk_text")),
        "kernel_label": _as_text(rec.get("kernel_label")),
        "usability_text": us,
        "reading_headline": head,
    }


def _hash_file(path: Path) -> tuple:
    """1MB 分块算文件 SHA-256，返回 `(hexdigest, size)`；IO 异常向上抛。"""
    digest = hashlib.sha256()
    total = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest(), total


def verify_report(report_id, upload_bytes=None, out_dir=None) -> dict:
    """核验一个报告编号（可选上传 PDF 字节）。

    返回：成功 `{"success": True, "status": 200, "data": {...}}`；
          失败 `{"success": False, "status": 400|500, "message": 中文原因}`。

    校验顺序（严格按此，短路）：编号空 → 格式 → 上传空 → 非 %PDF → 读记录（损坏 500）
    → 查文件 → 读文件失败 500 → 未找到（200 found:false）→ 否则计算 file_intact / upload。
    """
    try:
        if not isinstance(report_id, str) or not report_id.strip():
            return _fail(400, MSG_EMPTY_ID)
        rid = normalize_report_id(report_id)
        if rid is None:
            return _fail(400, MSG_BAD_FORMAT)
        if upload_bytes is not None:
            if not isinstance(upload_bytes, (bytes, bytearray)) or len(upload_bytes) == 0:
                return _fail(400, MSG_EMPTY_FILE)
            if bytes(upload_bytes[:5]) != b"%PDF-":
                return _fail(400, MSG_NOT_PDF)

        directory = _dir(out_dir)
        checked_at = _now_text()
        state, rec = load_record(rid, directory)
        if state == "corrupt":
            return _fail(500, MSG_CORRUPT)

        pdf_path = directory / ("%s.pdf" % rid)
        file_present = pdf_path.is_file()
        if state == "absent" and not file_present:
            return _ok({
                "report_id": rid,
                "checked_at": checked_at,
                "found": False,
                "recorded": False,
                "file_present": False,
                "file_intact": None,
                "record": None,
                "file": None,
                "upload": None,
            })

        file_sha = None
        file_size = None
        if file_present:
            try:
                file_sha, file_size = _hash_file(pdf_path)
            except OSError:
                return _fail(500, MSG_READ_FAIL)

        recorded = state == "ok"
        file_intact = (file_sha == rec["sha256"]) if (recorded and file_present) else None

        upload = None
        if isinstance(upload_bytes, (bytes, bytearray)) and len(upload_bytes) > 0:
            up = bytes(upload_bytes)
            up_sha = hashlib.sha256(up).hexdigest()
            if recorded:
                baseline, kind = rec["sha256"], "record"
            else:
                baseline, kind = file_sha, "current"
            upload = {
                "sha256": up_sha,
                "size": len(up),
                "matched": bool(up_sha == baseline),
                "baseline": kind,
            }

        return _ok({
            "report_id": rid,
            "checked_at": checked_at,
            "found": True,
            "recorded": recorded,
            "file_present": file_present,
            "file_intact": file_intact,
            "record": _record_view(rec) if recorded else None,
            "file": {"sha256": file_sha, "size": file_size},
            "upload": upload,
        })
    except Exception as exc:  # 兜底：绝不外抛、绝不吐 traceback / 路径
        log.warning("[attest] 核验异常：%s", exc)
        return _fail(500, MSG_INTERNAL)
