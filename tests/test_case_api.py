"""案例管理（case_id）路由集成测试（#3 剩余工作）。

运行：pytest tests/test_case_api.py
"""
import io

from PIL import Image

import app.services.storage as storage
from app.app import create_app


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (0, 90, 160)).save(buf, format="PNG")
    return buf.getvalue()


def _client(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path)
    return create_app().test_client()


def test_api_create_and_list_cases(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    r = c.post("/api/cases", json={"case_id": "case-1", "label": "案件1"})
    assert r.status_code == 201
    r = c.get("/api/cases")
    assert r.status_code == 200
    assert r.get_json()["success"] is True
    ids = [x["case_id"] for x in r.get_json()["data"]["cases"]]
    assert "case-1" in ids


def test_api_get_case_detail(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    c.post("/api/cases", json={"case_id": "case-1"})
    c.post("/api/upload", data={
        "file": (io.BytesIO(_png_bytes()), "s.png"),
        "case_id": "case-1",
    }, content_type="multipart/form-data")
    r = c.get("/api/cases/case-1")
    assert r.status_code == 200
    j = r.get_json()
    assert j["success"] is True
    assert j["data"]["file_count"] == 1


def test_api_upload_with_case_id(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    r = c.post("/api/upload", data={
        "file": (io.BytesIO(_png_bytes()), "s.png"),
        "case_id": "case-2",
    }, content_type="multipart/form-data")
    assert r.status_code == 200
    assert r.get_json()["data"]["case_id"] == "case-2"


def test_api_case_missing_returns_404(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    r = c.get("/api/cases/not-exist")
    assert r.status_code == 404
    assert r.get_json()["success"] is False
