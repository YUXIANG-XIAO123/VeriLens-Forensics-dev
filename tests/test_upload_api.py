"""上传存证核心逻辑单测（#3 初版）。

运行：pytest tests/test_upload_api.py
"""
import io

from PIL import Image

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
