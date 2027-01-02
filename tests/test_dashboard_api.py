# -*- coding: utf-8 -*-
"""`GET /dashboard` 页面路由 + `GET /dashboard/api/overview` 接口层测试。

覆盖：页面直出三件套引用、接口信封与 10 块形状、`Cache-Control: no-store`、
逐块降级仍 200、服务层整体抛错 → 500 固定中文句、405 / 404 收敛（含 `/verify/api` 与
`/api/*` 回归）、口令门禁（`X-API-Key` 对它无效、不计次、不写审计）、请求前后零写盘。

隔离：`storage.DEFAULT_UPLOAD_DIR` / `report_attest.DEFAULT_OUT_DIR` 指向 `tmp_path`，
夹具预建 3 个跨进程锁文件（各带 1 字节哨兵），**不碰仓库真实 `uploads/` 与 `outputs/`**。
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from types import SimpleNamespace

import pytest

from app import api_key_guard
from app.app import create_app
from app.services import (
    analysis,
    api_keys,
    audit_log,
    batch_jobs,
    dashboard as dashboard_service,
    report_attest,
    review_store,
    storage,
)

PAGE_TITLE = "<title>VeriLens · 明鉴 — 运营看板</title>"
LOCK_NAMES = ("_api_keys.json.lock", "_review_queue.json.lock", "_batch_jobs.json.lock")
KERNELS3 = [
    {"provider": "ui_unet", "label": "手机截图", "available": True},
    {"provider": "doc_unet", "label": "文档与票据", "available": True},
    {"provider": "dfst", "label": "自然照片（深度模型）", "available": False},
]


def _write_case(root, case_id, files, analyses=None) -> None:
    case_dir = root / case_id
    case_dir.mkdir(parents=True, exist_ok=True)
    for name in files:
        (case_dir / name).write_bytes(b"x")
    payload = {"case_id": case_id, "created_at": "2027-01-01 10:00:00"}
    if analyses:
        payload["analyses"] = analyses
    (case_dir / "case.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _seed(root, out) -> None:
    analyses = {
        "a_20270101_100000_11111111.png": {"risk_level": "严重", "kernel_used": "ui_unet"},
        "b_20270101_100001_22222222.png": {"risk_level": "中", "kernel_used": "dfst"},
    }
    _write_case(root, "default", list(analyses) + ["c_20270101_100002_33333333.png"], analyses)
    _write_case(root, "emptycase", [])
    lines = [
        {"ts": "2027-01-01 09:00:00", "event": "analyze", "result": "ok", "case_id": "default",
         "filename": "a_20270101_090000_aaaaaaaa.png", "actor": "127.0.0.1",
         "detail": {"score": 91, "kernel_used": "ui_unet"}},
        {"ts": "2027-01-02 12:00:00", "event": "analyze", "result": "failed", "case_id": "default",
         "filename": "屏幕截图 2026-12-07 215955_20270102_120000_bbbbbbbb.png",
         "actor": "127.0.0.1", "detail": {"score": 12}},
    ]
    (root / "_audit.log").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")
    queue = [{"id": "r%d" % i, "case_id": "default", "filename": "f%d.png" % i,
              "risk_level": "严重" if i < 2 else "高", "score": 80,
              "original_name": "SECRET_ORIGINAL.png",
              "added_at": "2027-01-01 10:0%d:00" % i,
              "updated_at": "2027-01-01 10:0%d:00" % i} for i in range(3)]
    (root / review_store.QUEUE_NAME).write_text(
        json.dumps(queue, ensure_ascii=False), encoding="utf-8")
    period = api_keys.current_period()
    store = {"version": 1, "keys": [
        {"id": "k_a", "name": "一号", "note": "", "plan": "metered", "prefix": "abcd1234",
         "key_hash": "SECRETHASH" + "0" * 55, "state": "active",
         "created_at": "2027-01-01 09:00:00", "revoked_at": None, "last_used_at": None,
         "period": period, "period_used": 3}]}
    (root / api_keys.STORE_NAME).write_text(json.dumps(store, ensure_ascii=False), encoding="utf-8")
    jobs = {"version": 1, "jobs": [
        {"job_id": "b_20270101_230021_c30e", "state": "done", "kernel": "auto",
         "case_id": "default", "created_at": "2027-01-01 23:00:21",
         "started_at": "2027-01-01 23:00:22", "finished_at": "2027-01-01 23:00:40",
         "items": [{"index": 1, "state": "done"}]}]}
    (root / batch_jobs.JOBS_NAME).write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")
    for name in ("VL-20270102-153012-3efd03b4.pdf", "VL-20270102-153013-3efd03b4.pdf",
                 "VL-20270102-153013-3efd03b4.json"):
        (out / name).write_bytes(b"%PDF-1.4\n")


def _without_stamp(payload: bytes) -> bytes:
    """把响应里的秒级 `generated_at` 换成定值，只比较「除时间外」的整段结构。

    2027-01-02 QA（F1）：两次 GET 逐字节比对时，若刚好跨秒，`generated_at` 会差 1 秒 →
    假红。归一化后仍能锁住「无效 X-API-Key 与不带密钥的响应完全一致」。
    """
    return re.sub(rb'"generated_at":\s*"[^"]*"', b'"generated_at":"<stamp>"', payload)


def _snapshot(*dirs):
    snap = {}
    for base in dirs:
        for path in sorted(base.rglob("*")):
            key = str(path.relative_to(base.parent))
            snap[key] = "dir" if path.is_dir() else hashlib.sha256(path.read_bytes()).hexdigest()
    return snap


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "uploads"
    root.mkdir()
    out = tmp_path / "reports"
    out.mkdir()
    for name in LOCK_NAMES:
        (root / name).write_bytes(b"\0")
    monkeypatch.delenv("VERILENS_AUTH", raising=False)
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", root)
    monkeypatch.setattr(report_attest, "DEFAULT_OUT_DIR", out)
    monkeypatch.setattr(analysis, "kernels_status", lambda: [dict(x) for x in KERNELS3])
    _seed(root, out)
    client = create_app().test_client()
    return SimpleNamespace(client=client, root=root, out=out, tmp=tmp_path)


# ------------------------------------------------------------------ 页面路由
def test_dashboard_route_serves_page(env):
    resp = env.client.get("/dashboard")
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    body = resp.get_data(as_text=True)
    assert PAGE_TITLE in body
    for needle in ("/static/vendor/ak-ui.min.css",
                   "/static/revamp/revamp.css?v=20270102c",
                   "/static/revamp/dashboard.css?v=20270102a",
                   "/static/revamp/dashboard.js?v=20270102b"):
        assert needle in body, needle
    assert "<base" not in body
    assert "no-store" in resp.headers.get("Cache-Control", "")


def test_dashboard_page_has_no_inline_script_or_style(env):
    body = env.client.get("/dashboard").get_data(as_text=True)
    assert "/static/revamp/dashboard.js?v=20270102b" in body
    assert body.count("<script") == 1
    assert "<style" not in body


# ------------------------------------------------------------------ 接口形状
def test_overview_ok_envelope_and_blocks(env):
    resp = env.client.get("/dashboard/api/overview")
    assert resp.status_code == 200
    assert resp.mimetype == "application/json"
    payload = resp.get_json()
    assert payload["success"] is True
    data = payload["data"]
    assert len(data) == 11
    for block in ("archive", "risk", "kernels", "trend", "review", "reports",
                  "api", "batch", "runtime", "recent"):
        assert isinstance(data[block], dict), block
        assert data[block]["ok"] is True, block
        assert data[block]["error"] == "", block
    assert set(payload) == {"success", "data"}
    # 生成时间与全站同口径（本地时间 YYYY-MM-DD HH:MM:SS）
    assert len(data["generated_at"]) == 19 and data["generated_at"][4] == "-"


def test_overview_no_store_header(env):
    resp = env.client.get("/dashboard/api/overview")
    assert "no-store" in resp.headers.get("Cache-Control", "")


def test_overview_values_on_fixture(env):
    data = env.client.get("/dashboard/api/overview").get_json()["data"]
    assert data["archive"] == {"ok": True, "error": "", "cases": 2, "files": 3, "analyzed": 2}
    assert data["risk"]["total"] == 2 and data["risk"]["unrated"] == 0
    assert data["risk"]["buckets"] == [
        {"level": "低", "count": 0}, {"level": "轻度", "count": 0},
        {"level": "中", "count": 1}, {"level": "高", "count": 0},
        {"level": "严重", "count": 1}]
    assert data["kernels"]["total"] == 2
    assert [(b["label"], b["count"]) for b in data["kernels"]["buckets"]] == [
        ("手机截图", 1), ("文档与票据", 0), ("自然照片", 0),
        ("自然照片（深度模型）", 1), ("拼接与合成", 0), ("其他", 0)]
    assert data["trend"]["window_days"] == 14 and data["trend"]["total"] == 2
    assert data["review"]["total"] == 3 and data["review"]["severe"] == 2
    assert data["reports"] == {"ok": True, "error": "", "pdfs": 2, "attested": 1, "legacy": 1}
    assert data["api"]["active"] == 1 and data["api"]["used"] == 3
    assert data["api"]["est_cost"] == api_keys.est_cost("metered", 3)
    assert data["batch"] == {"ok": True, "error": "", "jobs": 1, "active": 0, "done": 1,
                             "interrupted": 0, "failed_items": 0}
    assert data["runtime"] == {"ok": True, "error": "", "ready": 2, "total": 3}
    assert len(data["recent"]["items"]) == 2


def test_overview_buckets_shape(env):
    from datetime import date
    data = env.client.get("/dashboard/api/overview").get_json()["data"]
    assert len(data["risk"]["buckets"]) == 5
    assert [b["level"] for b in data["risk"]["buckets"]] == ["低", "轻度", "中", "高", "严重"]
    assert len(data["kernels"]["buckets"]) == 6
    assert [b["label"] for b in data["kernels"]["buckets"]] == [
        "手机截图", "文档与票据", "自然照片", "自然照片（深度模型）", "拼接与合成", "其他"]
    dates = [b["date"] for b in data["trend"]["buckets"]]
    assert len(dates) == 14 and dates == sorted(dates)
    assert dates[-1] == date.today().isoformat()
    assert len(data["recent"]["items"]) <= 8
    stamps = [item["ts"] for item in data["recent"]["items"]]
    assert stamps == sorted(stamps, reverse=True)


def test_overview_recent_items_only_five_keys(env):
    items = env.client.get("/dashboard/api/overview").get_json()["data"]["recent"]["items"]
    assert items, "夹具应有审计记录"
    for item in items:
        assert set(item) == {"ts", "event", "result", "target", "case"}


def test_overview_json_has_no_private_tokens(env):
    text = env.client.get("/dashboard/api/overview").get_data(as_text=True)
    for banned in ("key_hash", "prefix", "vlk_", "SECRET", "original_name", "original",
                   "127.0.0.1", "localhost", "uploads/", "outputs/", "reports/",
                   "C:\\\\", "F:\\\\", "saved_path", "detail", "actor", "kernel_used",
                   "ui_unet", "doc_unet", "daily_image", "dfst", "screen", "屏幕截图"):
        assert banned not in text, banned


def test_overview_single_block_degraded_still_200(env, monkeypatch):
    monkeypatch.setattr(api_keys, "list_keys",
                        lambda *a, **k: {"success": False, "message": "SECRET_MSG"})
    resp = env.client.get("/dashboard/api/overview")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["success"] is True
    data = payload["data"]
    assert data["api"] == {"ok": False, "error": "该数据暂不可用"}
    for block in ("archive", "risk", "kernels", "trend", "review", "reports",
                  "batch", "runtime", "recent"):
        assert data[block]["ok"] is True, block
    assert "SECRET_MSG" not in resp.get_data(as_text=True)


def test_overview_audit_failure_degrades_two_blocks(env, monkeypatch):
    def boom(*args, **kwargs):
        raise PermissionError("C:/secret/_audit.log")
    monkeypatch.setattr(audit_log, "log_path", boom)
    data = env.client.get("/dashboard/api/overview").get_json()["data"]
    assert data["trend"] == {"ok": False, "error": "该数据暂不可用"}
    assert data["recent"] == {"ok": False, "error": "该数据暂不可用"}
    assert data["archive"]["ok"] is True


def test_overview_summary_raises_500_json(env, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("C:/secret/path")

    monkeypatch.setattr(dashboard_service, "build_overview", boom)
    resp = env.client.get("/dashboard/api/overview")
    assert resp.status_code == 500
    assert resp.mimetype == "application/json"
    assert resp.get_json() == {"success": False, "message": "看板数据汇总失败，请稍后重试。"}
    assert "no-store" in resp.headers.get("Cache-Control", "")
    text = resp.get_data(as_text=True)
    assert "secret" not in text and "RuntimeError" not in text and "C:" not in text


# ------------------------------------------------------------------ 405 / 404
def test_post_overview_is_json_405(env):
    resp = env.client.post("/dashboard/api/overview")
    assert resp.status_code == 405
    assert resp.mimetype == "application/json"
    assert resp.get_json() == {"success": False,
                               "message": "请求方法不允许：/dashboard/api/overview"}
    assert "no-store" in resp.headers.get("Cache-Control", "")
    assert "GET" in resp.headers.get("Allow", "")


@pytest.mark.parametrize("path", ["/dashboard/api", "/dashboard/api/nope",
                                 "/dashboard/api/overview/x"])
def test_unknown_dashboard_api_paths_are_json_404(env, path):
    resp = env.client.get(path)
    assert resp.status_code == 404
    assert resp.mimetype == "application/json"
    assert resp.get_json() == {"success": False, "message": "接口不存在：%s" % path}
    assert "no-store" in resp.headers.get("Cache-Control", "")


def test_regression_api_404_unchanged(env):
    resp = env.client.get("/api/nope")
    assert resp.status_code == 404
    assert resp.get_json() == {"success": False, "message": "接口不存在：/api/nope"}
    # `/api/*` 不扩散 no-store（既有行为逐字保持）
    assert "no-store" not in resp.headers.get("Cache-Control", "")


def test_regression_page_redirects_and_static_404(env):
    assert env.client.get("/nope").status_code == 302
    assert env.client.get("/nope").headers["Location"].endswith("/")
    assert env.client.get("/static/nope").status_code == 404
    assert env.client.get("/media/nope").status_code == 404
    # `/verify/apiary` 不在前缀内 → 仍 302（前缀匹配必须是 `前缀/`）
    assert env.client.get("/verify/apiary").status_code == 302
    assert env.client.get("/dashboard/apiary").status_code == 302


def test_regression_verify_api_handlers_unchanged(env):
    for path in ("/verify/api", "/verify/api/nope"):
        resp = env.client.get(path)
        assert resp.status_code == 404, path
        assert resp.get_json() == {"success": False, "message": "接口不存在：%s" % path}
        assert "no-store" in resp.headers.get("Cache-Control", "")
    resp = env.client.get("/verify/api/verify")
    assert resp.status_code == 405
    assert resp.get_json() == {"success": False,
                               "message": "请求方法不允许：/verify/api/verify"}
    assert "no-store" in resp.headers.get("Cache-Control", "")
    assert "POST" in resp.headers.get("Allow", "")
    resp = env.client.post("/verify/api/verify", data={})
    assert resp.status_code == 400
    assert resp.get_json() == {"success": False, "message": "请填写报告编号。"}


def test_regression_console_delete_still_default_405(env):
    resp = env.client.delete("/api/console/keys")
    assert resp.status_code == 405
    assert "请求方法不允许" not in resp.get_data(as_text=True)


# ------------------------------------------------------------------ 门禁
def test_not_business_api():
    assert api_key_guard._is_business("/dashboard/api/overview") is False
    assert api_key_guard._is_business("/dashboard/api") is False
    assert api_key_guard._is_business("/dashboard/api/x") is False
    assert api_key_guard._is_business("/dashboard") is False
    # 既有口径不变
    assert api_key_guard._is_business("/api/analyze") is True
    assert api_key_guard._is_business("/api/console/keys") is False
    assert api_key_guard._is_business("/api/batch/jobs") is False


def test_bad_api_key_same_as_no_key(env, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("看板接口不得走密钥校验")

    monkeypatch.setattr(api_keys, "authenticate", boom)
    plain = env.client.get("/dashboard/api/overview")
    keyed = env.client.get("/dashboard/api/overview", headers={"X-API-Key": "vlk_bad"})
    assert plain.status_code == 200 and keyed.status_code == 200
    # 归一化掉秒级 generated_at（跨秒会变）后逐字节比较；其余部分必须完全一致
    assert _without_stamp(plain.get_data()) == _without_stamp(keyed.get_data())
    # 且两次都真的读到了同一份数据（防止「两边都是空响应」的假通过）
    assert plain.get_json()["data"]["archive"]["ok"] is True
    assert keyed.get_json()["data"]["archive"] == plain.get_json()["data"]["archive"]


def test_auth_required_when_password_set(tmp_path, monkeypatch):
    root = tmp_path / "uploads"
    root.mkdir()
    out = tmp_path / "reports"
    out.mkdir()
    for name in LOCK_NAMES:
        (root / name).write_bytes(b"\0")
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", root)
    monkeypatch.setattr(report_attest, "DEFAULT_OUT_DIR", out)
    monkeypatch.setattr(analysis, "kernels_status", lambda: [])
    monkeypatch.setenv("VERILENS_AUTH", "verilens:secret")
    client = create_app().test_client()

    anon = client.get("/dashboard/api/overview")
    assert anon.status_code == 401
    assert "Basic" in anon.headers.get("WWW-Authenticate", "")
    assert anon.get_data(as_text=True) == api_key_guard.NEED_PASSWORD

    keyed = client.get("/dashboard/api/overview", headers={"X-API-Key": "vlk_bad"})
    assert keyed.status_code == 401

    assert client.get("/dashboard").status_code == 401

    token = base64.b64encode(b"verilens:secret").decode()
    ok = client.get("/dashboard/api/overview", headers={"Authorization": "Basic " + token})
    assert ok.status_code == 200
    assert ok.get_json()["success"] is True


# ------------------------------------------------------------------ 零副作用
def test_overview_does_not_write_anything(env):
    before = _snapshot(env.root, env.out)
    keys_before = (env.root / api_keys.STORE_NAME).read_bytes()
    audit_before = (env.root / "_audit.log").read_text(encoding="utf-8")
    assert env.client.get("/dashboard/api/overview").status_code == 200
    assert env.client.get("/dashboard/api/overview").status_code == 200
    assert _snapshot(env.root, env.out) == before
    assert (env.root / api_keys.STORE_NAME).read_bytes() == keys_before
    assert (env.root / "_audit.log").read_text(encoding="utf-8") == audit_before


def test_overview_does_not_change_key_usage(env):
    store = json.loads((env.root / api_keys.STORE_NAME).read_text(encoding="utf-8"))
    before = [(k.get("period_used"), k.get("last_used_at")) for k in store["keys"]]
    env.client.get("/dashboard/api/overview")
    after = json.loads((env.root / api_keys.STORE_NAME).read_text(encoding="utf-8"))
    assert [(k.get("period_used"), k.get("last_used_at")) for k in after["keys"]] == before


def test_overview_writes_no_audit(env, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("看板不得写审计")

    monkeypatch.setattr(audit_log, "record", boom)
    monkeypatch.setattr(audit_log, "record_http", boom)
    assert env.client.get("/dashboard/api/overview").status_code == 200


def test_overview_does_not_charge_keys(env, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("看板不得计次/扣额度")

    monkeypatch.setattr(api_keys, "charge", boom)
    monkeypatch.setattr(api_keys, "authenticate", boom)
    assert env.client.get("/dashboard/api/overview").status_code == 200


def test_overview_does_not_import_selfcheck(env, monkeypatch):
    from app.services import selfcheck

    def boom(*args, **kwargs):
        raise AssertionError("看板不得调用 selfcheck.build_status")

    monkeypatch.setattr(selfcheck, "build_status", boom)
    data = env.client.get("/dashboard/api/overview").get_json()["data"]
    assert data["runtime"]["ok"] is True


def test_overview_works_with_empty_storage(tmp_path, monkeypatch):
    """空数据：接口仍 200，十块全 ok 且计数为 0（前端据此渲染零态）。"""
    root = tmp_path / "uploads"
    root.mkdir()
    out = tmp_path / "reports"
    out.mkdir()
    for name in LOCK_NAMES:
        (root / name).write_bytes(b"\0")
    monkeypatch.delenv("VERILENS_AUTH", raising=False)
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", root)
    monkeypatch.setattr(report_attest, "DEFAULT_OUT_DIR", out)
    monkeypatch.setattr(analysis, "kernels_status", lambda: [])
    client = create_app().test_client()
    resp = client.get("/dashboard/api/overview")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    for block in ("archive", "risk", "kernels", "trend", "review", "reports",
                  "api", "batch", "runtime", "recent"):
        assert data[block]["ok"] is True, block
    assert data["archive"]["cases"] == 0 and data["api"]["est_cost"] == 0.0
    assert data["recent"]["items"] == []
