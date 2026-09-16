"""媒体资源路由（前端看图用）：把存证原图与分析产物安全地暴露给页面。

接口：
    GET /media/uploads/<case_id>/<filename>     送检原图（uploads/<案例>/<文件>）
    GET /media/artifacts/<kind>/<filename>      分析产物（outputs/<kind>/<文件>）
                                                kind ∈ {masks, heatmaps}

安全约束（避免把整个磁盘暴露出去）：
- `case_id` 走 `storage.sanitize_case_id`，`filename` 只允许裸文件名（不含路径分隔符）；
- `kind` 白名单；
- 只允许图片扩展名；
- 解析后的绝对路径必须仍在允许目录内（二次校验防穿越）。

注：报告 PDF 不走这里，用 `GET /api/report/download/<report_id>`（带附件下载头）。
"""
from __future__ import annotations

from pathlib import Path

from flask import Blueprint, jsonify, send_file

from ..services import storage

media_bp = Blueprint("media", __name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
UPLOAD_ROOT = PROJECT_ROOT / "uploads"
ARTIFACT_ROOT = PROJECT_ROOT / "outputs"
ALLOWED_KINDS = {"masks", "heatmaps"}
ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
              ".bmp": "image/bmp", ".webp": "image/webp"}


def _safe_name(filename: str) -> str | None:
    """只接受裸文件名 + 白名单扩展名。"""
    if not filename or Path(filename).name != filename:
        return None
    return filename if Path(filename).suffix.lower() in ALLOWED_EXTS else None


def _inside(root: Path, target: Path) -> bool:
    """目标路径必须落在允许目录内（防 `..` 穿越）。"""
    try:
        target.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _send(path: Path):
    return send_file(path, mimetype=IMAGE_MIME.get(path.suffix.lower(), "application/octet-stream"))


@media_bp.get("/media/uploads/<case_id>/<filename>")
def media_upload(case_id: str, filename: str):
    name = _safe_name(filename)
    if name is None:
        return jsonify({"success": False, "message": "文件名非法（仅允许图片且不含路径）"}), 400
    upload_root = Path(storage.DEFAULT_UPLOAD_DIR)   # 请求时读取，便于测试/配置注入
    path = upload_root / storage.sanitize_case_id(case_id) / name
    if not _inside(upload_root, path):
        return jsonify({"success": False, "message": "路径非法"}), 400
    if not path.is_file():
        return jsonify({"success": False, "message": f"图片不存在：{name}"}), 404
    return _send(path)


@media_bp.get("/media/artifacts/<kind>/<filename>")
def media_artifact(kind: str, filename: str):
    if kind not in ALLOWED_KINDS:
        return jsonify({"success": False,
                        "message": f"未知产物类型：{kind}（可选 {', '.join(sorted(ALLOWED_KINDS))}）"}), 400
    name = _safe_name(filename)
    if name is None:
        return jsonify({"success": False, "message": "文件名非法（仅允许图片且不含路径）"}), 400
    path = ARTIFACT_ROOT / kind / name
    if not _inside(ARTIFACT_ROOT / kind, path):
        return jsonify({"success": False, "message": "路径非法"}), 400
    if not path.is_file():
        return jsonify({"success": False, "message": f"产物不存在：{name}"}), 404
    return _send(path)
