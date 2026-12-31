"""上传存证核心逻辑单测（#3 初版）。

运行：pytest tests/test_upload_api.py
"""
import io

import pytest
from PIL import Image

from app.app import create_app
from app.services import storage
from app.services.storage import ALLOWED_EXTS, handle_upload, sha256_bytes, validate_file


def _png_bytes(size=(64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def test_validate_ok():
    ok, msg = validate_file("a.png", 100)
    assert ok is True


def test_validate_bad_ext():
    ok, msg = validate_file("a.exe", 100)
    assert ok is False and "不支持" in msg


def test_validate_too_large():
    ok, msg = validate_file("a.png", 20 * 1024 * 1024 + 1)
    assert ok is False and "20MB" in msg


def test_validate_empty():
    ok, msg = validate_file("a.png", 0)
    assert ok is False and "为空" in msg


def test_handle_upload_success(tmp_path):
    r = handle_upload(_png_bytes(), "转账截图.png", upload_dir=tmp_path)
    assert r["success"] is True
    d = r["data"]
    assert d["size"] > 0
    assert len(d["sha256"]) == 64
    assert (tmp_path / "default" / d["filename"]).exists()


def test_handle_upload_reject_bad_type(tmp_path):
    r = handle_upload(b"MZ....", "evil.exe", upload_dir=tmp_path)
    assert r["success"] is False
    assert "不支持" in r["message"]


def test_sha256_known_vector():
    # "abc" 的标准 SHA256 前 16 位
    assert sha256_bytes(b"abc").startswith("ba7816bf8f01cfea")


# ------------------------------------------------- 限额读与请求体上限（F21）

@pytest.fixture
def client(tmp_path, monkeypatch):
    """隔离 uploads/ 到 tmp，避免往仓库目录写东西。"""
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path / "uploads")
    return create_app().test_client()


def _big_bytes(size: int) -> bytes:
    """造一段指定大小的假 PNG 字节（够 validate_file 走「过大」分支即可）。"""
    return b"\x89PNG\r\n\x1a\n" + b"\x00" * (size - 8)


def test_upload_over_20mb_is_rejected_with_20mb_hint(client):
    """21MB 的文件（请求体 < 24MB）→ 400，提示仍含「20MB」。"""
    r = client.post(
        "/api/upload",
        data={"file": (io.BytesIO(_big_bytes(21 * 1024 * 1024)), "huge.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 400
    body = r.get_json()
    assert body["success"] is False
    assert "20MB" in body["message"]


def test_upload_body_over_24mb_returns_413_json(client):
    """请求体超过 24MB → 413 + 中文 JSON（不是 Flask 的英文错误页）。"""
    payload = b"\x00" * (25 * 1024 * 1024)
    r = client.post(
        "/api/upload",
        data={"file": (io.BytesIO(payload), "huge.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 413
    body = r.get_json()
    assert body["success"] is False
    assert "24MB" in body["message"]


def test_upload_within_limit_still_ok(client):
    r = client.post(
        "/api/upload",
        data={"file": (io.BytesIO(_png_bytes()), "normal.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 200
    assert r.get_json()["success"] is True
