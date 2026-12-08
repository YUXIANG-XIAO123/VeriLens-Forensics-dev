"""文件存证服务（#3）：类型/大小校验、SHA256 计算、案例（case_id）归档与列表/详情。

核心逻辑与 Flask 解耦（handle_upload 接收 bytes），便于 pytest 直接单测。
案例即 `uploads/<case_id>/` 目录，元信息存于目录内 `case.json`。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
MAX_BYTES = 20 * 1024 * 1024  # 20MB（与 README/契约保持一致）
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_UPLOAD_DIR = PROJECT_ROOT / "uploads"
META_NAME = "case.json"
DEFAULT_CASE_ID = "default"


def _safe_stem(name: str) -> str:
    """取文件名主干并清理危险字符（防止路径穿越/注入）。"""
    stem = Path(name).stem.strip()
    cleaned = "".join(ch for ch in stem if ch.isalnum() or ch in "_-.").strip(" ._")
    return cleaned or "upload"


def sanitize_case_id(case_id: str) -> str:
    """规范化 case_id：仅保留字母/数字/下划线/连字符，最长 64；空或非法回退 default。"""
    if not isinstance(case_id, str):
        return DEFAULT_CASE_ID
    cleaned = "".join(ch for ch in case_id if ch.isalnum() or ch in "_-").strip("_-")
    return (cleaned or DEFAULT_CASE_ID)[:64]


def _resolve_upload_dir(upload_dir) -> Path:
    return Path(upload_dir) if upload_dir is not None else DEFAULT_UPLOAD_DIR


def _case_dir(upload_dir: Path, case_id: str) -> Path:
    return upload_dir / sanitize_case_id(case_id)


def _read_meta(case_dir: Path) -> dict:
    mp = case_dir / META_NAME
    if mp.exists():
        try:
            return json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    return {}


def _write_meta(case_dir: Path, meta: dict) -> None:
    (case_dir / META_NAME).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _list_files(case_dir: Path) -> list[dict]:
    """列出案例目录下的存证文件（不含元信息），按文件名排序。

    2026-11-07 Owner：附带该文件「最近一次分析」摘要（若已分析过）。
    档案此前只存原件与 SHA256，看不出当时判了多少分；摘要按归档文件名存在
    case.json 的 `analyses` 里，同一文件重复分析只保留最近一次。
    """
    if not case_dir.is_dir():
        return []
    analyses = _read_meta(case_dir).get("analyses")
    analyses = analyses if isinstance(analyses, dict) else {}
    files = []
    for p in sorted(case_dir.iterdir()):
        if p.is_file() and p.name != META_NAME:
            item = {"filename": p.name, "size": p.stat().st_size}
            if isinstance(analyses.get(p.name), dict):
                item["analysis"] = analyses[p.name]
            files.append(item)
    return files


def _case_summary(case_dir: Path, case_id: str) -> dict:
    meta = _read_meta(case_dir)
    return {
        "case_id": case_id,
        "label": meta.get("label", ""),
        "created_at": meta.get("created_at", ""),
        "file_count": len(_list_files(case_dir)),
    }


def create_case(case_id: str, label: str = "", upload_dir=None) -> dict:
    """创建（或复用）一个案例目录并写入元信息。"""
    upload_dir = _resolve_upload_dir(upload_dir)
    cid = sanitize_case_id(case_id)
    case_dir = _case_dir(upload_dir, cid)
    case_dir.mkdir(parents=True, exist_ok=True)
    meta = _read_meta(case_dir)
    meta["case_id"] = cid
    meta.setdefault("created_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    if label:
        meta["label"] = label
    _write_meta(case_dir, meta)
    return {"success": True, "data": _case_summary(case_dir, cid)}


def list_cases(upload_dir=None) -> dict:
    """列出全部案例（含文件数）。"""
    upload_dir = _resolve_upload_dir(upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    cases = []
    for d in sorted(upload_dir.iterdir()):
        if d.is_dir():
            cases.append(_case_summary(d, d.name))
    return {"success": True, "data": {"cases": cases}}


def get_case(case_id: str, upload_dir=None) -> dict:
    """查看单个案例详情（含存证文件列表）。"""
    upload_dir = _resolve_upload_dir(upload_dir)
    cid = sanitize_case_id(case_id)
    case_dir = _case_dir(upload_dir, cid)
    if not case_dir.is_dir():
        return {"success": False, "message": f"案例 {cid} 不存在"}
    summary = _case_summary(case_dir, cid)
    summary["files"] = _list_files(case_dir)
    return {"success": True, "data": summary}


ANALYSIS_FIELDS = ("score", "risk_level", "risk_text", "final_channel", "kernel_used", "status")

# 判读参数留痕（专业模式，2026-12）：与摘要一起写入档案，历史记录口径一致 ——
#   默认参数时也写（值为默认、params_nondefault=false），不因「没调参」就缺字段。
PARAM_FIELDS = ("w_deep", "conflict_deep_max", "conflict_trad_min", "deep_timeout")


def _default_params() -> dict:
    """判读参数默认值（与编排层同源，避免两处各写一份常量）。

    用函数内延迟 import：storage 被编排层/routes 双向引用，模块级 import 会成环。
    取不到时回落到契约默认值（0.7 / 15 / 40 / 60s），保证写入不失败。
    """
    try:
        from .analysis import DEFAULT_PARAMS

        return dict(DEFAULT_PARAMS)
    except Exception:  # pragma: no cover —— 理论上不会失败，兜底不影响档案写入
        return {"w_deep": 0.7, "conflict_deep_max": 15.0,
                "conflict_trad_min": 40.0, "deep_timeout": 60.0}


def _params_entry(raw) -> dict:
    """把 `params_used` 规整成可写入 case.json 的四项数值（缺项补默认值）。

    只保留白名单字段且只接受有限数值：档案里不写字符串 / NaN / 任意嵌套结构。
    """
    entry = _default_params()
    if isinstance(raw, dict):
        for name in PARAM_FIELDS:
            value = raw.get(name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            if value != value or value in (float("inf"), float("-inf")):
                continue
            entry[name] = value
    return {name: entry[name] for name in PARAM_FIELDS}


def _nondefault_of(params: dict) -> bool:
    """按 `params_used` 与默认值逐项比较，判断本次是否用了非默认参数。"""
    defaults = _default_params()
    return any(abs(float(params[name]) - float(defaults[name])) > 1e-9
               for name in PARAM_FIELDS if name in params)


def record_analysis(case_id: str, filename: str, summary: dict, upload_dir=None) -> dict:
    """记录某存证文件「最近一次分析」的摘要，供档案页展示。

    - 只取白名单字段（ANALYSIS_FIELDS），其余忽略，避免把整份 payload 写进 case.json
    - 同一 (case_id, filename) 重复分析覆盖更新，不留历史版本
    - 案例或文件不存在时不新建，返回 success=False（分析本身不受影响）
    - 判读参数（专业模式）：`params_used` 与 `params_nondefault` 一并写入，
      默认参数时也写（值为默认、false），保证历史档案口径一致；
      `params_nondefault` 以调用方传入值为准，但若 params_used 明显偏离默认值也会置真，
      避免调用方漏传标记导致档案里「参数非默认却记成默认」。
    """
    upload_dir = _resolve_upload_dir(upload_dir)
    cid = sanitize_case_id(case_id)
    case_dir = _case_dir(upload_dir, cid)
    if not case_dir.is_dir():
        return {"success": False, "message": f"案例 {cid} 不存在"}
    if not (case_dir / filename).is_file():
        return {"success": False, "message": f"案例 {cid} 内无文件 {filename}"}

    meta = _read_meta(case_dir)
    analyses = meta.get("analyses")
    analyses = analyses if isinstance(analyses, dict) else {}
    entry = {k: summary.get(k) for k in ANALYSIS_FIELDS if k in summary}
    # 判读参数留痕（专业模式）：始终写这两个键，默认参数下写默认值 + false
    params_used = _params_entry(summary.get("params_used"))
    entry["params_used"] = params_used
    entry["params_nondefault"] = bool(
        summary.get("params_nondefault") is True or _nondefault_of(params_used)
    )
    entry["analyzed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    analyses[filename] = entry
    meta["analyses"] = analyses
    _write_meta(case_dir, meta)
    return {"success": True, "data": entry}


def validate_file(filename: str, size: int) -> tuple[bool, str]:
    """校验文件名后缀与大小。返回 (是否通过, 中文消息)。"""
    ext = Path(filename).suffix.lower()
    if not ext or ext not in ALLOWED_EXTS:
        support = "/".join(sorted(ALLOWED_EXTS))
        return False, f"不支持的文件类型（仅支持 {support}）"
    if size <= 0:
        return False, "文件内容为空"
    if size > MAX_BYTES:
        return False, f"文件过大（{size / 1024 / 1024:.1f}MB），超过 20MB 限制"
    return True, "ok"


def sha256_bytes(data: bytes) -> str:
    """计算字节流 SHA256（存证指纹）。"""
    return hashlib.sha256(data).hexdigest()


def handle_upload(
    file_bytes: bytes,
    filename: str,
    case_id: str = DEFAULT_CASE_ID,
    upload_dir=None,
    dry_run: bool = False,
) -> dict:
    """核心存证逻辑（与 Flask 解耦，便于单测）。

    参数：
        file_bytes: 上传文件的完整字节流
        filename:   原始文件名（用于后缀白名单与归档命名）
        case_id:    目标案例 ID（目录不存在时自动创建；默认 default）
        upload_dir: 归档根目录（测试可注入 tmp_path；默认项目 uploads/）

    返回统一 dict：
        success=True  → data={filename, original_name, sha256, size, case_id, saved_path}
        success=False → message=中文原因
    """
    upload_dir = _resolve_upload_dir(upload_dir)
    ok, msg = validate_file(filename, len(file_bytes))
    if not ok:
        return {"success": False, "message": msg}

    cid = sanitize_case_id(case_id)
    ext = Path(filename).suffix.lower()
    digest = sha256_bytes(file_bytes)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    saved_name = f"{_safe_stem(filename)}_{ts}_{digest[:8]}{ext}"

    case_dir = _case_dir(upload_dir, cid)
    # 2026-09-19 Owner：dry_run 只做校验与命名推算，**不落盘**。
    #   用于「先识别图像域 → 用户确认内核 → 再存证」的流程，
    #   避免同一张图在 uploads/ 里被保存两次（此前 guess_domain 与 analyze 各存一次）。
    if dry_run:
        return {
            "success": True,
            "data": {
                "filename": saved_name,
                "original_name": filename,
                "sha256": digest,
                "size": len(file_bytes),
                "case_id": cid,
                "saved_path": str(Path(cid) / saved_name),
                "stored": False,
            },
        }
    case_dir.mkdir(parents=True, exist_ok=True)
    if not (case_dir / META_NAME).exists():
        create_case(cid, upload_dir=upload_dir)

    dest = case_dir / saved_name
    try:
        dest.write_bytes(file_bytes)
    except OSError:
        return {"success": False, "message": "保存文件失败，请稍后重试"}

    return {
        "success": True,
        "data": {
            "filename": saved_name,
            "original_name": Path(filename).name,
            "sha256": digest,
            "size": len(file_bytes),
            "case_id": cid,
            "saved_path": str(dest.relative_to(upload_dir)),
            "stored": True,
        },
    }
