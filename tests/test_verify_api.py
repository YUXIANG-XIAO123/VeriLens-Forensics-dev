# -*- coding: utf-8 -*-
"""`POST /verify/api/verify` 接口层测试（路由 / 错误码 / 413 / 404 / 门禁 / 隐私 / 不落盘）。

隔离：`report_attest.DEFAULT_OUT_DIR` 指向 `tmp_path`；报告用真实 `generate_report(out_dir=tmp_path)` 生成。
"""
from __future__ import annotations

import io
import json
from datetime import datetime
from pathlib import Path

import pytest

from app import api_key_guard
from app.app import create_app
from app.services import audit_log
from app.services import report_attest as attest
from app.services import report_generator as rg

SHA_A = "3efd03b4" + "0" * 56


def _analysis() -> dict:
    return {
        "image": {
            "filename": "借款截图_20270102_153012_3efd03b4.png",
            "original_name": "借款截图.png",
            "sha256": SHA_A, "size": 23743, "case_id": "c001",
        },
        "final": {
            "score": 87, "status": "ok", "risk_level": "高", "risk_text": "高风险",
            "conclusion": "检测到可疑区域，建议人工复核。", "mode": "deep", "source": "live",
            "reading": {"usability": "usable", "headline": "检测到可疑区域。",
                        "next_step": "", "limits": [], "basis": []},
        },
        "deep": {}, "traditional": {}, "kernel_used": "ui_unet",
    }


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("VERILENS_AUTH", raising=False)
    monkeypatch.setattr(attest, "DEFAULT_OUT_DIR", tmp_path)
    res = rg.generate_report(_analysis(), out_dir=tmp_path,
                             generated_at=datetime(2027, 1, 2, 15, 30, 12))
    assert res["success"], res
    data = res["data"]
    client = create_app().test_client()
    return {
        "client": client,
        "dir": tmp_path,
        "res": data,
        "rid": data["report_id"],
        "pdf": Path(data["path"]).read_bytes(),
        "path": Path(data["path"]),
        "rec_path": tmp_path / ("%s.json" % data["report_id"]),
    }


def _part(content: bytes, name: str = "report.pdf", mime: str = "application/pdf"):
    """test_client 的 multipart 文件元组：(fileobj, filename, content_type)。"""
    return (io.BytesIO(content), name, mime)


def _post(client, rid, data=None, upload=None, headers=None):
    payload = dict(data or {})
    if rid is not None:
        payload["report_id"] = rid
    if upload is not None:
        payload["file"] = upload
    return client.post("/verify/api/verify", data=payload, headers=headers or {},
                       content_type="multipart/form-data")


# ------------------------------------------------------------------ 成功态（5）
def test_urlencoded_only_id_returns_found_without_upload(env):
    resp = env["client"].post("/verify/api/verify", data={"report_id": env["rid"]})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    data = body["data"]
    assert data["found"] is True and data["recorded"] is True
    assert data["file_present"] is True and data["file_intact"] is True
    assert data["upload"] is None
    assert data["record"]["sha256"] == env["res"]["sha256"]
    assert data["file"]["sha256"] == env["res"]["sha256"]
    assert data["file"]["size"] == env["res"]["size"]


def test_upload_identical_pdf_matches_record(env):
    resp = _post(env["client"], env["rid"], upload=_part(env["pdf"]))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["upload"]["matched"] is True
    assert data["upload"]["baseline"] == "record"
    assert data["upload"]["sha256"] == env["res"]["sha256"]
    assert data["file_intact"] is True


def test_upload_one_byte_changed_reports_mismatch(env):
    changed = env["pdf"][:-1] + bytes([env["pdf"][-1] ^ 0x01])
    resp = _post(env["client"], env["rid"], upload=_part(changed))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["upload"]["matched"] is False
    assert data["upload"]["baseline"] == "record"
    assert data["upload"]["sha256"] != data["record"]["sha256"]
    assert data["file_intact"] is True  # 服务端文件没动


def test_legacy_report_without_json_uses_current_baseline(env):
    env["rec_path"].unlink()
    resp = _post(env["client"], env["rid"], upload=_part(env["pdf"]))
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["found"] is True and data["recorded"] is False
    assert data["record"] is None and data["file_intact"] is None
    assert data["file"]["sha256"] == env["res"]["sha256"]
    assert data["upload"]["matched"] is True
    assert data["upload"]["baseline"] == "current"


def test_not_found_returns_200_with_exact_nine_keys(env):
    resp = _post(env["client"], "VL-20990101-000000-deadbeef")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["success"] is True
    data = body["data"]
    assert len(data) == 9
    assert set(data.keys()) == {
        "report_id", "checked_at", "found", "recorded", "file_present",
        "file_intact", "record", "file", "upload",
    }
    assert data["found"] is False
    assert data["record"] is None and data["file"] is None and data["upload"] is None


# ------------------------------------------------------------------ 错误态
def test_missing_report_id_400(env):
    resp = env["client"].post("/verify/api/verify", data={}, content_type="multipart/form-data")
    assert resp.status_code == 400
    assert resp.get_json() == {"success": False, "message": "请填写报告编号。"}


def test_empty_report_id_400(env):
    resp = _post(env["client"], "   ")
    assert resp.status_code == 400
    assert resp.get_json()["message"] == "请填写报告编号。"


@pytest.mark.parametrize("bad", ["../x", "VL-2027-1", "VL-20270102-153012-zzzzzzzz"])
def test_bad_format_400(env, bad):
    resp = _post(env["client"], bad)
    assert resp.status_code == 400
    assert resp.get_json() == {
        "success": False,
        "message": "编号格式不对：应形如 VL-20270102-153012-3efd03b4（或后缀为 noimg）。",
    }


def test_empty_file_part_400(env):
    resp = _post(env["client"], env["rid"], upload=_part(b""))
    assert resp.status_code == 400
    assert resp.get_json()["message"] == "你上传的文件是空的（0 字节）。"


def test_non_pdf_file_400(env):
    resp = _post(env["client"], env["rid"], upload=_part(b"hello world"))
    assert resp.status_code == 400
    assert resp.get_json()["message"] == "你上传的不是 PDF 文件（文件头不是 %PDF）。"


def test_corrupt_record_500_is_json(env):
    env["rec_path"].write_text("{broken json", encoding="utf-8")
    resp = _post(env["client"], env["rid"])
    assert resp.status_code == 500
    assert resp.is_json and resp.mimetype == "application/json"
    assert resp.get_json() == {
        "success": False,
        "message": "存证记录损坏，无法核验该编号。请稍后重试。",
    }
    assert "outputs/" not in resp.get_data(as_text=True)


def test_empty_file_picker_part_is_treated_as_no_upload(env):
    """浏览器空文件选择器形态：filename 为空且 0 字节 → 未上传（不是 400 空文件）。"""
    resp = _post(env["client"], env["rid"], upload=_part(b"", ""))
    assert resp.status_code == 200
    assert resp.get_json()["data"]["upload"] is None


# ------------------------------------------------------------------ 413
def test_too_large_returns_413_and_defaults_unchanged(env, monkeypatch):
    from app import app as app_module

    assert app_module.MAX_CONTENT_LENGTH_BYTES == 24 * 1024 * 1024
    app = create_app()
    assert app.config["MAX_CONTENT_LENGTH"] == 24 * 1024 * 1024
    app.config["MAX_CONTENT_LENGTH"] = 4096
    try:
        resp = app.test_client().post(
            "/verify/api/verify",
            data={"report_id": env["rid"],
                  "file": (io.BytesIO(b"%PDF-" + b"x" * 8192), "big.pdf")},
            content_type="multipart/form-data",
        )
    finally:
        app.config["MAX_CONTENT_LENGTH"] = 24 * 1024 * 1024
    assert resp.status_code == 413
    assert resp.get_json() == {"success": False, "message": app_module.TOO_LARGE_MESSAGE}


# ------------------------------------------------------------------ 响应头 / 404 / 既有 404 回归
def test_no_store_header_on_success_and_errors(env):
    ok = _post(env["client"], env["rid"])
    assert ok.headers.get("Cache-Control") == "no-store"
    bad = _post(env["client"], "bad")
    assert bad.status_code == 400 and bad.headers.get("Cache-Control") == "no-store"
    env["rec_path"].write_text("[]", encoding="utf-8")
    corrupt = _post(env["client"], env["rid"])
    assert corrupt.status_code == 500 and corrupt.headers.get("Cache-Control") == "no-store"


def test_too_large_413_has_no_store_header(env):
    """QA 次要修复：413 走 app 全局 handler，也要带 Cache-Control: no-store（body/状态码不变）。"""
    from app import app as app_module

    app = create_app()
    app.config["MAX_CONTENT_LENGTH"] = 4096
    try:
        resp = app.test_client().post(
            "/verify/api/verify",
            data={"report_id": env["rid"],
                  "file": (io.BytesIO(b"%PDF-" + b"x" * 8192), "big.pdf")},
            content_type="multipart/form-data",
        )
    finally:
        app.config["MAX_CONTENT_LENGTH"] = 24 * 1024 * 1024
    assert resp.status_code == 413
    assert resp.headers.get("Cache-Control") == "no-store"
    assert resp.get_json() == {"success": False, "message": app_module.TOO_LARGE_MESSAGE}


def test_unknown_verify_api_404_has_no_store_header(env):
    """QA 次要修复：`/verify/api` 与 `/verify/api/*` 的未知路径 JSON 404 也带 no-store。"""
    client = env["client"]
    for method, path in (("post", "/verify/api/nope"), ("get", "/verify/api"),
                         ("post", "/verify/api/verify/extra"), ("get", "/verify/api/nope")):
        resp = getattr(client, method)(path)
        assert resp.status_code == 404, path
        assert resp.is_json and resp.get_json() == {
            "success": False, "message": "接口不存在：%s" % path}
        assert resp.headers.get("Cache-Control") == "no-store", path
    # 既有 `/api/*` 404 口径不变（JSON body/状态码不动）
    api_resp = client.get("/api/nope")
    assert api_resp.status_code == 404
    assert api_resp.get_json() == {"success": False, "message": "接口不存在：/api/nope"}


def test_get_on_verify_api_verify_is_json_405_with_no_store(env):
    """QA 次要修复（原已知限制）：`GET /verify/api/verify` 从 Flask 默认 HTML 405 收敛为 JSON 405。"""
    resp = env["client"].get("/verify/api/verify")
    assert resp.status_code == 405
    assert resp.is_json and resp.mimetype == "application/json"
    assert resp.get_json() == {
        "success": False, "message": "请求方法不允许：/verify/api/verify"}
    assert resp.headers.get("Cache-Control") == "no-store"
    assert "POST" in resp.headers.get("Allow", "")
    # 非 verify 路径 405 保持 Flask 默认（既有 console 用例的回归探针）
    other = env["client"].delete("/api/console/keys")
    assert other.status_code == 405


def test_unknown_verify_api_paths_return_json_404(env):
    client = env["client"]
    r1 = client.post("/verify/api/nope")
    assert r1.status_code == 404 and r1.is_json
    assert r1.get_json() == {"success": False, "message": "接口不存在：/verify/api/nope"}
    r2 = client.get("/verify/api")
    assert r2.status_code == 404 and r2.is_json
    assert r2.get_json() == {"success": False, "message": "接口不存在：/verify/api"}


def test_existing_404_behaviour_unchanged(env):
    client = env["client"]
    r1 = client.get("/api/nope")
    assert r1.status_code == 404 and r1.is_json
    assert r1.get_json() == {"success": False, "message": "接口不存在：/api/nope"}
    r2 = client.get("/nope")
    assert r2.status_code == 302 and r2.headers["Location"].endswith("/")
    r3 = client.get("/static/nope")
    assert r3.status_code == 404
    assert "接口不存在" not in r3.get_data(as_text=True)


# ------------------------------------------------------------------ 门禁（不改 api_key_guard，锁行为）
def test_is_business_excludes_verify_api():
    assert api_key_guard._is_business("/verify/api/verify") is False
    assert api_key_guard._is_business("/api/analyze") is True
    assert api_key_guard._is_business("/media/uploads/default/a.png") is True


def test_invalid_api_key_does_not_401_without_password(env):
    resp = _post(env["client"], env["rid"], headers={"X-API-Key": "vlk_invalid_key_value"})
    assert resp.status_code == 200
    assert resp.get_json()["success"] is True


def test_password_gate_applies_when_auth_env_set(env, monkeypatch):
    monkeypatch.setenv("VERILENS_AUTH", "admin:secret")
    client = create_app().test_client()
    anon = _post(client, env["rid"])
    assert anon.status_code == 401
    assert anon.get_data(as_text=True) == api_key_guard.NEED_PASSWORD
    assert "Basic" in anon.headers.get("WWW-Authenticate", "")

    key_only = _post(client, env["rid"], headers={"X-API-Key": "vlk_whatever"})
    assert key_only.status_code == 401
    assert key_only.get_data(as_text=True) == api_key_guard.NEED_PASSWORD

    import base64
    token = base64.b64encode(b"admin:secret").decode("ascii")
    authed = _post(client, env["rid"], headers={"Authorization": "Basic " + token})
    assert authed.status_code == 200
    assert authed.get_json()["data"]["found"] is True


# ------------------------------------------------------------------ 不写审计 / 不落盘
def test_verify_does_not_write_audit_or_touch_directory(env, monkeypatch):
    def forbid(*args, **kwargs):
        raise AssertionError("核验不得写审计")

    monkeypatch.setattr(audit_log, "record_http", forbid)
    before = sorted(p.name for p in env["dir"].iterdir())
    resp = _post(env["client"], env["rid"], upload=_part(env["pdf"]))
    assert resp.status_code == 200
    assert sorted(p.name for p in env["dir"].iterdir()) == before
    # 上传内容也不得回显文件名
    body = resp.get_data(as_text=True)
    assert "report.pdf" not in body and "uploads/" not in body and "outputs/" not in body


def test_verify_response_contains_no_internal_kernel_names(env):
    resp = _post(env["client"], env["rid"])
    text = resp.get_data(as_text=True)
    data = json.loads(text)
    assert data["data"]["record"]["kernel_label"] == "手机截图"
    for token in ("ui_unet", "dfst", "open_vmunet", "ai_generated", "daily_image",
                  "doc_unet", "traditional", "kernel_used", "recorded_at"):
        assert token not in text, token
