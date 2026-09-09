"""文件存证服务（#3 初版）：类型/大小校验、SHA256 计算、归档保存。

核心逻辑与 Flask 解耦（handle_upload 接收 bytes），便于 pytest 直接单测。
TODO(#3)：案例（case_id）管理、文件重名策略、更多图片格式支持。
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
MAX_BYTES = 20 * 1024 * 1024  # 20MB（与 README/契约保持一致）
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_UPLOAD_DIR = PROJECT_ROOT / "uploads"


def _safe_stem(name: str) -> str:
    """取文件名主干并清理危险字符（防止路径穿越/注入）。"""
    stem = Path(name).stem.strip()
    cleaned = "".join(ch for ch in stem if ch.isalnum() or ch in "_-.").strip(" ._")
    return cleaned or "upload"


def validate_file(filename: str, size: int) -> tuple[bool, str]:
    """校验文件名后缀与大小。返回 (是否通过, 中文消息)。"""
    ext = Path(filename).suffix.lower()
    if not ext or ext not in ALLOWED_EXTS:
        support = "/".join(sorted(ALLOWED_EXTS))
        return False, f"不支持的文件类型（仅支持 {support}）"
    if size <= 0:
        return False, "文件内容为空"
    if size > MAX_BYTES:
        return False, "文件超过 20MB 限制"
    return True, "ok"


def sha256_bytes(data: bytes) -> str:
    """计算字节流 SHA256（存证指纹）。"""
    return hashlib.sha256(data).hexdigest()


def handle_upload(file_bytes: bytes, filename: str, upload_dir: Path | None = None) -> dict:
    """核心存证逻辑（与 Flask 解耦，便于单测）。

    参数：
        file_bytes: 上传文件的完整字节流
        filename:   原始文件名（用于后缀白名单与归档命名）
        upload_dir: 归档根目录（测试可注入 tmp_path；默认项目 uploads/）

    返回统一 dict：
        success=True  → data={filename, original_name, sha256, size, saved_path}
        success=False → message=中文原因
    """
    upload_dir = Path(upload_dir or DEFAULT_UPLOAD_DIR)
    ok, msg = validate_file(filename, len(file_bytes))
    if not ok:
        return {"success": False, "message": msg}

    ext = Path(filename).suffix.lower()
    digest = sha256_bytes(file_bytes)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    saved_name = f"{_safe_stem(filename)}_{ts}_{digest[:8]}{ext}"

    # 归档目录先按 case 分（初版固定 default，案例管理见 TODO）
    dest_dir = upload_dir / "default"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / saved_name
    dest.write_bytes(file_bytes)

    return {
        "success": True,
        "data": {
            "filename": saved_name,
            "original_name": Path(filename).name,
            "sha256": digest,
            "size": len(file_bytes),
            "saved_path": str(dest.relative_to(upload_dir)),
        },
    }
