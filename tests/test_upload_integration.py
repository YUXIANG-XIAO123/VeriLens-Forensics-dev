"""上传链路集成测试（#3）：应用工厂 + 真实 multipart 上传。

运行：pytest tests/test_upload_integration.py
"""
import io

from PIL import Image

import app.services.storage as storage
from app.app import create_app


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


def test_upload_page_ok():
    c = create_app().test_client()
    r = c.get("/")
    assert r.status_code == 200
    assert b"VeriLens" in r.data


def test_health_ok():
    c = create_app().test_client()
    j = c.get("/api/health").get_json()
    assert j["status"] == "running"


def test_upload_api_success(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path)
    c = create_app().test_client()
    r = c.post("/api/upload",
               data={"file": (io.BytesIO(_png_bytes()), "截图.png")},
               content_type="multipart/form-data")
    assert r.status_code == 200
    j = r.get_json()
    assert j["success"] is True
    assert len(j["data"]["sha256"]) == 64
    assert j["data"]["size"] > 0


def test_upload_api_reject_bad_type(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path)
    c = create_app().test_client()
    r = c.post("/api/upload",
               data={"file": (io.BytesIO(b"MZ"), "evil.exe")},
               content_type="multipart/form-data")
    assert r.status_code == 400
    assert r.get_json()["success"] is False
