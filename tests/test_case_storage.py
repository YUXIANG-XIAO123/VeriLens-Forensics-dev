"""案例管理（case_id）存储层单测（#3 剩余工作）。

运行：pytest tests/test_case_storage.py
"""
import io

from PIL import Image

import app.services.storage as storage
from app.services.storage import (
    create_case,
    get_case,
    handle_upload,
    list_cases,
    sanitize_case_id,
)


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (0, 90, 160)).save(buf, format="PNG")
    return buf.getvalue()


def test_sanitize_case_id():
    assert sanitize_case_id("case-01") == "case-01"
    assert sanitize_case_id("  a/b\\c*") == "abc"
    assert sanitize_case_id("") == "default"
    assert sanitize_case_id(None) == "default"


def test_create_and_list_cases(tmp_path):
    create_case("case-a", label="案件A", upload_dir=tmp_path)
    create_case("case-b", upload_dir=tmp_path)
    r = list_cases(upload_dir=tmp_path)
    assert r["success"] is True
    ids = [c["case_id"] for c in r["data"]["cases"]]
    assert "case-a" in ids and "case-b" in ids
    a = [c for c in r["data"]["cases"] if c["case_id"] == "case-a"][0]
    assert a["label"] == "案件A"


def test_get_case_detail(tmp_path):
    create_case("case-a", upload_dir=tmp_path)
    handle_upload(_png_bytes(), "a.png", case_id="case-a", upload_dir=tmp_path)
    r = get_case("case-a", upload_dir=tmp_path)
    assert r["success"] is True
    assert r["data"]["file_count"] == 1
    assert len(r["data"]["files"]) == 1


def test_get_case_missing(tmp_path):
    r = get_case("not-exist", upload_dir=tmp_path)
    assert r["success"] is False


def test_upload_archives_under_case(tmp_path):
    r = handle_upload(_png_bytes(), "b.png", case_id="case-x", upload_dir=tmp_path)
    assert r["success"] is True
    assert r["data"]["case_id"] == "case-x"
    assert (tmp_path / "case-x" / r["data"]["filename"]).exists()


def test_validate_size_boundary_message():
    ok, msg = storage.validate_file("a.png", 20 * 1024 * 1024 + 1)
    assert ok is False and "20MB" in msg and "MB" in msg
