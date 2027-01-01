# -*- coding: utf-8 -*-
"""API 密钥控制台 + 用量计量（内测，2027-01）后端测试。

覆盖四层：
    · 存储层（`app/services/api_keys.py`）：格式 / 哈希 / 账期 / 损坏判定 / 原子写；
    · 接入层（`app/api_key_guard.py`）：两模式鉴权决策表、403 / 401 / 429 / 503；
    · 计量：200 计次（A 口径：缓存命中不计次）、非 200 与其它接口不计、跨月归零；
    · 管理接口（`app/routes/console_api.py`）与并发（不丢计数、存储始终可解析）。

不依赖权重 / GPU：provider 用替身注入（结论仍由真实 `fuse()` 产出），
与 `tests/test_analyze_api.py` / `tests/test_cache_api.py` 同一套写法。
"""
from __future__ import annotations

import importlib
import io
import json
import threading
import time
from datetime import datetime

import pytest
from PIL import Image

from app import app as app_module
from app.api_key_guard import (
    INVALID_MSG,
    MANAGE_MSG,
    REVOKED_MSG,
    UNAVAILABLE_MSG,
    quota_message,
)
from app.app import create_app
from app.services import analysis, api_keys, storage

MULTIPART = "multipart/form-data"
KEY_HEADER = "X-API-Key"


# ------------------------------------------------------------------ 替身与夹具
class _FakeProvider:
    """最小 provider 替身：返回固定 schema dict，记录调用次数。"""

    def __init__(self, result: dict):
        self._result = result
        self.calls = 0

    def available(self) -> bool:
        return True

    def analyze(self, image_path: str) -> dict:
        self.calls += 1
        return self._result


class _CachedAfterFirstDeep(_FakeProvider):
    """第一次 live、之后 cached 的深度替身（模拟结果缓存命中的 source 语义）。"""

    def analyze(self, image_path: str) -> dict:
        self.calls += 1
        out = dict(self._result)
        out["source"] = "live" if self.calls == 1 else "cached"
        return out


def _deep_ok(score=80.0, source="live") -> dict:
    return {
        "provider": "open_vmunet", "status": "ok", "message": "深度内核分析完成",
        "score": score, "mask_path": None, "heatmap_path": None, "overlay_path": None,
        "type_hint": "unknown", "elapsed_ms": 1, "source": source, "meta": {},
    }


def _deep_failed() -> dict:
    return {
        "provider": "open_vmunet", "status": "failed", "message": "深度内核未就绪",
        "score": None, "mask_path": None, "heatmap_path": None, "overlay_path": None,
        "type_hint": None, "elapsed_ms": 0, "source": None, "meta": {},
    }


def _trad_ok(score=60.0) -> dict:
    return {
        "provider": "traditional", "status": "ok", "message": "传统取证线索分析完成",
        "score": score, "mask_path": None, "heatmap_path": None, "overlay_path": None,
        "type_hint": None, "elapsed_ms": 1, "source": "live", "meta": {"regions": 1},
    }


def _trad_failed() -> dict:
    return {
        "provider": "traditional", "status": "failed", "message": "传统分析失败",
        "score": None, "mask_path": None, "heatmap_path": None, "overlay_path": None,
        "type_hint": None, "elapsed_ms": 0, "source": None, "meta": {},
    }


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """隔离 uploads 目录 + 清掉会影响断言的两个环境变量。"""
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.delenv("VERILENS_KEY_PEPPER", raising=False)
    monkeypatch.delenv("VERILENS_AUTH", raising=False)
    return tmp_path


@pytest.fixture
def client(_isolate):
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client()


@pytest.fixture
def clock(monkeypatch):
    """把时钟钉在 2027-01-15 10:00:00；调用返回值可改月。"""

    def _set(year: int, month: int, day: int = 15, hour: int = 10):
        moment = datetime(year, month, day, hour, 0, 0)
        monkeypatch.setattr(api_keys, "_now_dt", lambda: moment)
        return moment

    _set(2027, 1)
    return _set


@pytest.fixture
def fake(monkeypatch):
    """注入假 provider。返回 install(deep=..., trad=..., deep_cls=...) → dict(deep/trad)。"""

    def install(deep_result=None, trad_result=None, deep_cls=_FakeProvider):
        box = {
            "deep": deep_cls(deep_result if deep_result is not None else _deep_ok()),
            "trad": _FakeProvider(trad_result if trad_result is not None else _trad_ok()),
        }

        def fake_get_provider(name=None):
            if name == analysis.DEEP_PROVIDER:
                return box["deep"]
            if name == analysis.TRAD_PROVIDER:
                return box["trad"]
            return None

        monkeypatch.setattr(analysis, "get_provider", fake_get_provider)
        return box

    return install


def _gate_client(monkeypatch, spec="verilens:secret"):
    """口令门禁开启的测试客户端（照 tests/test_basic_auth.py 的写法）。"""
    monkeypatch.setenv("VERILENS_AUTH", spec)
    importlib.reload(app_module)
    app = app_module.create_app()
    app.config.update(TESTING=True)
    return app.test_client()


def _basic(user="verilens", pwd="secret") -> dict:
    import base64

    token = base64.b64encode(("%s:%s" % (user, pwd)).encode()).decode()
    return {"Authorization": "Basic " + token}


# ------------------------------------------------------------------ 请求小工具
def _png(color=(120, 130, 140)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (48, 48), color).save(buf, format="PNG")
    return buf.getvalue()


def _headers(key=None, extra=None) -> dict:
    out = dict(extra or {})
    if key is not None:
        out[KEY_HEADER] = key
    return out


def _analyze(client, key=None, extra=None):
    """multipart 送检一张合法 PNG。"""
    return client.post(
        "/api/analyze",
        data={"file": (io.BytesIO(_png()), "a.png")},
        headers=_headers(key, extra),
        content_type=MULTIPART,
    )


def _upload(client, case_id="c1", name="a.png", key=None, extra=None, color=(120, 130, 140)):
    return client.post(
        "/api/upload",
        data={"file": (io.BytesIO(_png(color)), name), "case_id": case_id},
        headers=_headers(key, extra),
        content_type=MULTIPART,
    )


def _create(client, name="k1", plan="trial", note="", expect=201, headers=None):
    resp = client.post("/api/console/keys", json={"name": name, "note": note, "plan": plan},
                       headers=headers or {})
    assert resp.status_code == expect, resp.get_json()
    return resp.get_json()["data"]


def _list(client):
    resp = client.get("/api/console/keys")
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["data"]


def _used(client, key_id) -> int:
    for item in _list(client)["keys"]:
        if item["id"] == key_id:
            return item["used"]
    raise AssertionError("密钥不存在：%s" % key_id)


def _set_used(key_id, used, period="2027-01"):
    """直接改存储里的账期用量（构造额度边界用）。"""
    path = api_keys.store_path()
    data = json.loads(path.read_text(encoding="utf-8"))
    for rec in data["keys"]:
        if rec["id"] == key_id:
            rec["period"] = period
            rec["period_used"] = used
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _store_text() -> str:
    return api_keys.store_path().read_text(encoding="utf-8")


# =================================================================== A 格式与哈希
def test_new_secret_format_and_uniqueness():
    """明文形状 `vlk_` + 32 位小写 hex；连生成 20 把互不相同。"""
    secrets_ = {api_keys.new_secret() for _ in range(20)}
    assert len(secrets_) == 20
    for secret in secrets_:
        assert api_keys.KEY_RE.match(secret), secret


def test_created_key_matches_format_and_prefix_is_first_8(client):
    secret = _create(client)["key"]
    assert api_keys.KEY_RE.match(secret)
    item = _list(client)["keys"][0]
    assert item["prefix"] == secret[:8]
    assert len(item["prefix"]) == 8


def test_hash_secret_stable_and_sensitive():
    secret = "vlk_" + "ab" * 16
    digest = api_keys.hash_secret(secret)
    assert len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
    assert api_keys.hash_secret(secret) == digest
    a = "vlk_" + "ab" * 15 + "ac"
    assert api_keys.hash_secret(a) != digest


def test_pepper_changes_hash_and_invalidates_existing_keys(client, monkeypatch):
    """设了 `VERILENS_KEY_PEPPER` 之后，旧哈希校验失败（不做双哈希兼容）。"""
    secret = _create(client)["key"]
    assert api_keys.authenticate(secret)["status"] == "ok"

    monkeypatch.setenv("VERILENS_KEY_PEPPER", "pepper-2027")
    assert api_keys.authenticate(secret)["status"] == "invalid"
    # 加胡椒后新建的密钥自己认得（同 pepper 下稳定）
    monkeypatch.delenv("VERILENS_KEY_PEPPER", raising=False)
    assert api_keys.authenticate(secret)["status"] == "ok"


def test_pepper_roundtrip_with_same_pepper(monkeypatch):
    monkeypatch.setenv("VERILENS_KEY_PEPPER", "pepper-2027")
    secret = api_keys.new_secret()
    stored = api_keys.hash_secret(secret)
    assert stored != api_keys.__dict__["hashlib"].sha256(secret.encode()).hexdigest()
    assert api_keys.hash_secret(secret) == stored


def test_store_text_never_contains_plaintext(client):
    secret = _create(client)["key"]
    text = _store_text()
    assert secret not in text
    assert secret[4:] not in text          # 后 32 位 hex 也没有
    assert secret[:8] in text              # 只留前缀


def test_store_record_has_only_twelve_fields(client):
    _create(client)
    data = json.loads(_store_text())
    assert data["version"] == 1 and isinstance(data["keys"], list)
    record = data["keys"][0]
    assert set(record) == set(api_keys.RECORD_FIELDS)
    for banned in ("key", "plaintext", "secret", "token"):
        assert banned not in record
    assert record["period"] == "2027-01" or record["period"] == api_keys.current_period()
    assert record["period_used"] == 0 and record["state"] == "active"


# =================================================================== B 存储读写
def test_list_keys_when_store_missing_is_empty_not_error():
    res = api_keys.list_keys()
    assert res["success"] is True
    data = res["data"]
    assert data["keys"] == []
    assert data["summary"] == {"active_keys": 0, "revoked_keys": 0, "total_keys": 0,
                               "total_used": 0, "total_est_cost": 0.0}


@pytest.mark.parametrize("payload", [
    "{not json",
    "[]",
    '{"version": 1, "keys": {}}',
    '{"version": 1, "keys": ["x"]}',
    '{"version": 1, "keys": [{"id": "k_1", "name": "a", "plan": "trial", "prefix": "vlk_0000", "state": "active"}]}',
    '{"version": 1, "keys": [{"id": "k_1", "name": "a", "plan": "trial", "prefix": "vlk_0000", "key_hash": "h", "state": "paused"}]}',
    '{"version": 1, "keys": [{"id": "k_1", "name": "a", "plan": "trial", "prefix": "vlk_000", "key_hash": "h", "state": "active"}]}',
    '{"version": 1, "keys": [{"id": "k_1", "name": "a", "plan": "gold", "prefix": "vlk_0000", "key_hash": "h", "state": "active"}]}',
])
def test_corrupt_store_forms_are_all_rejected(payload):
    """8 种坏形态全部判为损坏（整份拒绝，不静默丢条目）。"""
    path = api_keys.store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload, encoding="utf-8")
    status, _ = api_keys._load()
    assert status == "corrupt", payload
    res = api_keys.list_keys()
    assert res["success"] is False and res["reason"] == "store_unavailable"
    assert res["message"] == api_keys.MSG_STORE_UNAVAILABLE


def test_corrupt_store_is_never_rewritten(tmp_path):
    """损坏后：列表 / 创建 / 撤销 / 校验 全部失败，且原文件字节一个都不变。"""
    path = api_keys.store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = "{ 坏掉的 json".encode("utf-8")
    path.write_bytes(raw)

    assert api_keys.list_keys()["reason"] == "store_unavailable"
    assert api_keys.create_key("n1", "", "trial")["reason"] == "store_unavailable"
    assert api_keys.revoke_key("k_00000000")["reason"] == "store_unavailable"
    assert api_keys.authenticate(api_keys.new_secret())["status"] == "unavailable"

    assert path.read_bytes() == raw


def test_unreadable_store_reports_unavailable(client, monkeypatch):
    """读盘异常（如一直被占用）→ 503 口径，不是「空表」。"""
    _create(client)
    calls = {"n": 0}
    real_read = api_keys.store_path().__class__.read_text

    def boom(self, *args, **kwargs):
        calls["n"] += 1
        raise PermissionError("in use")

    monkeypatch.setattr(api_keys.store_path().__class__, "read_text", boom)
    res = api_keys.list_keys()
    assert res["success"] is False and res["reason"] == "store_unavailable"
    assert calls["n"] == api_keys._IO_RETRIES      # 有退避重试，不是一次就放弃
    monkeypatch.setattr(api_keys.store_path().__class__, "read_text", real_read)


def test_lock_file_lives_next_to_store(client):
    _create(client)
    assert api_keys.lock_path().parent == api_keys.store_path().parent
    assert api_keys.lock_path().name == "_api_keys.json.lock"
    assert api_keys.lock_path().exists()


def test_save_is_atomic_and_leaves_no_tmp(client):
    _create(client)
    store_dir = api_keys.store_path().parent
    names = sorted(p.name for p in store_dir.iterdir() if p.is_file())
    assert "_api_keys.json.tmp" not in names
    assert "_api_keys.json" in names
    json.loads(_store_text())


def test_write_failure_is_reported_not_silent(client, monkeypatch):
    """写盘失败：创建 / 撤销都必须报错（不许假成功）。"""
    secret = _create(client)["key"]
    key_id = _list(client)["keys"][0]["id"]

    def boom(keys, upload_dir=None):
        raise OSError("disk full")

    real_save = api_keys._save
    monkeypatch.setattr(api_keys, "_save", boom)
    created = api_keys.create_key("n2", "", "trial")
    assert created["success"] is False and created["reason"] == "write_failed"
    assert created["message"] == api_keys.MSG_WRITE_FAILED
    revoked = api_keys.revoke_key(key_id)
    assert revoked["success"] is False and revoked["reason"] == "write_failed"

    # 原记录状态没变（没落盘 → 重新读到仍是启用、仍可校验通过）
    monkeypatch.setattr(api_keys, "_save", real_save)
    assert api_keys.authenticate(secret)["status"] == "ok"


# =================================================================== C 服务层校验
def test_create_returns_key_once_and_item_without_hash():
    res = api_keys.create_key("  联调密钥  ", " 只用于测试 ", "trial")
    assert res["success"] is True
    data = res["data"]
    assert api_keys.KEY_RE.match(data["key"])
    item = data["item"]
    assert item["name"] == "联调密钥" and item["note"] == "只用于测试"
    assert item["plan"] == "trial" and item["plan_name"] == "内测邀请"
    assert item["quota"] == 500 and item["hard_cap"] == 500
    assert "key_hash" not in item and "key" not in item


def test_duplicate_active_name_rejected(client):
    _create(client, name="dup")
    res = api_keys.create_key("dup", "", "trial")
    assert res["success"] is False and res["reason"] == "duplicate"
    assert res["message"] == api_keys.MSG_DUPLICATE


def test_revoked_name_can_be_reused(client):
    first = _create(client, name="reuse")
    client.post("/api/console/keys/%s/revoke" % first["item"]["id"])
    second = api_keys.create_key("reuse", "", "metered")
    assert second["success"] is True
    assert second["data"]["item"]["name"] == "reuse"


def test_eleventh_active_key_rejected(client):
    for i in range(api_keys.MAX_ACTIVE_KEYS):
        _create(client, name="k%02d" % i)
    res = api_keys.create_key("k-over", "", "trial")
    assert res["success"] is False and res["reason"] == "too_many"
    assert "10" in res["message"] and res["message"] == api_keys.MSG_TOO_MANY


def test_active_quota_counts_only_active_keys(client):
    """撤销一把后就能再建一把：上限只算启用中的。"""
    keys = [_create(client, name="a%d" % i) for i in range(api_keys.MAX_ACTIVE_KEYS)]
    client.post("/api/console/keys/%s/revoke" % keys[0]["item"]["id"])
    assert api_keys.create_key("a-new", "", "trial")["success"] is True


@pytest.mark.parametrize("name", ["", "   ", "a" * 33, None, 123])
def test_invalid_name_rejected(name):
    res = api_keys.create_key(name, "", "trial")
    assert res["success"] is False and res["reason"] == "invalid_name"
    assert res["message"] == api_keys.MSG_INVALID_NAME


def test_name_of_32_chars_is_accepted():
    name = "名" * 32
    res = api_keys.create_key(name, "", "trial")
    assert res["success"] is True and res["data"]["item"]["name"] == name


@pytest.mark.parametrize("note", ["a" * 61, 123, ["x"]])
def test_invalid_note_rejected(note):
    res = api_keys.create_key("ok-name", note, "trial")
    assert res["success"] is False and res["reason"] == "invalid_note"
    assert res["message"] == api_keys.MSG_INVALID_NOTE


def test_note_of_60_chars_is_accepted():
    note = "用" * 60
    res = api_keys.create_key("ok-note", note, "trial")
    assert res["success"] is True and res["data"]["item"]["note"] == note


@pytest.mark.parametrize("plan", ["private", "gold", "", None, "TRIAL"])
def test_private_and_unknown_plans_rejected(plan):
    res = api_keys.create_key("p1", "", plan)
    assert res["success"] is False and res["reason"] == "invalid_plan"
    assert res["message"] == api_keys.MSG_INVALID_PLAN
    assert "trial / metered / team / business" in res["message"]


def test_field_errors_precede_store_failure(client):
    """字段错就是 400：存储坏着也不该被盖成 503。"""
    path = api_keys.store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")
    res = api_keys.create_key("ok", "", "private")
    assert res["reason"] == "invalid_plan"


def test_revoke_marks_state_and_time(clock):
    res = api_keys.create_key("r1", "", "trial")
    key_id = res["data"]["item"]["id"]
    clock(2027, 1, 16, 9)
    revoked = api_keys.revoke_key(key_id)
    assert revoked["success"] is True
    item = revoked["data"]["item"]
    assert item["state"] == "revoked" and item["revoked_at"] == "2027-01-16 09:00:00"


def test_revoke_is_idempotent_and_keeps_original_time(clock):
    key_id = api_keys.create_key("r2", "", "trial")["data"]["item"]["id"]
    clock(2027, 1, 16, 9)
    first = api_keys.revoke_key(key_id)["data"]["item"]["revoked_at"]
    clock(2027, 1, 20, 9)
    second = api_keys.revoke_key(key_id)
    assert second["success"] is True
    assert second["data"]["item"]["revoked_at"] == first


def test_revoke_unknown_id_not_found():
    res = api_keys.revoke_key("k_deadbeef")
    assert res["success"] is False and res["reason"] == "not_found"
    assert res["message"] == api_keys.MSG_NOT_FOUND


def test_revoke_keeps_usage_and_last_used(client):
    """撤销只改 state / revoked_at：用量、最近使用、名称全部保留（概览仍计）。"""
    data = _create(client, name="keep")
    key_id = data["item"]["id"]
    _set_used(key_id, 7)
    assert client.post("/api/console/keys/%s/revoke" % key_id).status_code == 200
    item = [k for k in _list(client)["keys"] if k["id"] == key_id][0]
    assert item["used"] == 7 and item["name"] == "keep"


def test_key_ids_are_unique_and_random(client):
    ids = [_create(client, name="id%d" % i)["item"]["id"] for i in range(4)]
    assert len(set(ids)) == 4
    for key_id in ids:
        assert key_id.startswith("k_") and len(key_id) == 10


# =================================================================== D 管理接口 HTTP
def test_get_keys_shape(client):
    data = _create(client, name="k-a", plan="team")
    body = _list(client)
    assert body["period"] == data["item"]["period"]
    assert body["period_resets_on"] == api_keys.period_resets_on(body["period"])
    assert set(body["summary"]) == {"active_keys", "revoked_keys", "total_keys",
                                    "total_used", "total_est_cost"}
    item = body["keys"][0]
    for field in ("id", "name", "note", "plan", "plan_name", "prefix", "state",
                  "created_at", "revoked_at", "last_used_at", "used", "quota",
                  "hard_cap", "quota_kind", "overage", "overage_allowed", "est_cost"):
        assert field in item, field
    assert "key_hash" not in item and "key" not in item


def test_get_keys_does_not_leak_hash(client):
    _create(client)
    record = json.loads(_store_text())["keys"][0]
    body = client.get("/api/console/keys").get_data(as_text=True)
    assert record["key_hash"] not in body


def test_post_201_plaintext_only_in_that_response(client, caplog):
    """明文只在 201 响应体里出现一次：GET / 存储 / 审计 / 日志都没有。"""
    with caplog.at_level("DEBUG"):
        resp = client.post("/api/console/keys", json={"name": "once", "plan": "trial"})
    assert resp.status_code == 201
    body = resp.get_json()
    secret = body["data"]["key"]
    assert api_keys.KEY_RE.match(secret)
    assert "key" not in body["data"]["item"]

    assert secret not in client.get("/api/console/keys").get_data(as_text=True)
    assert secret not in _store_text()
    assert secret not in (client.get("/api/audit").get_data(as_text=True))
    assert secret not in caplog.text


def test_list_items_never_include_hash_or_key(client):
    _create(client, name="h1")
    _create(client, name="h2")
    raw = client.get("/api/console/keys").get_data(as_text=True)
    for record in json.loads(_store_text())["keys"]:
        assert record["key_hash"] not in raw


def test_console_endpoints_are_no_store(client):
    created = _create(client)
    key_id = created["item"]["id"]
    for resp in (
        client.get("/api/console/keys"),
        client.post("/api/console/keys", json={"name": "ns", "plan": "trial"}),
        client.post("/api/console/keys/%s/revoke" % key_id),
    ):
        assert resp.headers.get("Cache-Control") == "no-store"


@pytest.mark.parametrize("payload,status,message", [
    ({"name": "", "plan": "trial"}, 400, api_keys.MSG_INVALID_NAME),
    ({"name": "x" * 33, "plan": "trial"}, 400, api_keys.MSG_INVALID_NAME),
    ({"name": "ok", "plan": "trial", "note": "n" * 61}, 400, api_keys.MSG_INVALID_NOTE),
    ({"name": "ok", "plan": "private"}, 400, api_keys.MSG_INVALID_PLAN),
    ({"name": "ok"}, 400, api_keys.MSG_INVALID_PLAN),
])
def test_post_validation_errors_verbatim(client, payload, status, message):
    resp = client.post("/api/console/keys", json=payload)
    assert resp.status_code == status
    body = resp.get_json()
    assert body == {"success": False, "message": message}
    assert "code" not in body


def test_post_duplicate_and_too_many_return_409(client):
    _create(client, name="dup")
    resp = client.post("/api/console/keys", json={"name": "dup", "plan": "trial"})
    assert resp.status_code == 409 and resp.get_json()["message"] == api_keys.MSG_DUPLICATE

    for i in range(api_keys.MAX_ACTIVE_KEYS - 1):
        _create(client, name="f%d" % i)
    full = client.post("/api/console/keys", json={"name": "over", "plan": "trial"})
    assert full.status_code == 409 and full.get_json()["message"] == api_keys.MSG_TOO_MANY


def test_post_non_json_body_is_400(client):
    resp = client.post("/api/console/keys", data="not json", content_type="text/plain")
    assert resp.status_code == 400
    assert resp.get_json() == {"success": False, "message": api_keys.MSG_INVALID_NAME}


def test_post_json_array_body_is_400(client):
    resp = client.post("/api/console/keys", json=["name"])
    assert resp.status_code == 400 and resp.get_json()["message"] == api_keys.MSG_INVALID_NAME


def test_revoke_http_200_and_404(client):
    key_id = _create(client)["item"]["id"]
    ok = client.post("/api/console/keys/%s/revoke" % key_id)
    assert ok.status_code == 200
    assert ok.get_json()["data"]["item"]["state"] == "revoked"

    missing = client.post("/api/console/keys/k_notexist/revoke")
    assert missing.status_code == 404
    assert missing.get_json() == {"success": False, "message": api_keys.MSG_NOT_FOUND}


@pytest.mark.parametrize("bad_id", ["k_nope", "%3Cscript%3E", "k_' OR 1=1", "%2e%2e", "k_00000000"])
def test_revoke_bad_ids_are_404(client, bad_id):
    resp = client.post("/api/console/keys/%s/revoke" % bad_id)
    assert resp.status_code == 404
    assert resp.get_json()["message"] == api_keys.MSG_NOT_FOUND


def test_revoke_encoded_path_traversal_is_404(client):
    """带编码斜杠的 id 被路由规范化掉 → 仍是 404（不是 500、不越权）。"""
    resp = client.post("/api/console/keys/..%2F..%2Fetc/revoke")
    assert resp.status_code == 404
    assert resp.get_json()["message"].startswith("接口不存在：")


def test_console_api_write_failure_returns_500(client, monkeypatch):
    monkeypatch.setattr(api_keys, "_save", lambda keys, upload_dir=None: (_ for _ in ()).throw(OSError("x")))
    resp = client.post("/api/console/keys", json={"name": "w1", "plan": "trial"})
    assert resp.status_code == 500
    assert resp.get_json() == {"success": False, "message": api_keys.MSG_WRITE_FAILED}


def test_console_api_corrupt_store_returns_503(client):
    path = api_keys.store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{oops", encoding="utf-8")
    resp = client.get("/api/console/keys")
    assert resp.status_code == 503
    assert resp.get_json() == {"success": False, "message": api_keys.MSG_STORE_UNAVAILABLE}
    created = client.post("/api/console/keys", json={"name": "c1", "plan": "trial"})
    assert created.status_code == 503


def test_console_not_listed_in_health(client):
    """管理接口不进 `/api/health` 的 api[]（对外接口清单不含控制台）。"""
    api = client.get("/api/health").get_json()["api"]
    assert len(api) == 23
    assert not any("/api/console" in entry for entry in api)
    assert any("不含控制台管理接口" in entry for entry in api)


# =================================================================== E 鉴权两模式
def test_nogate_valid_key_counts(client, fake):
    fake()
    data = _create(client)
    secret = data["key"]
    resp = _analyze(client, key=secret)
    assert resp.status_code == 200, resp.get_json()
    assert _used(client, data["item"]["id"]) == 1


def test_nogate_invalid_key_is_401_without_www(client, fake):
    fake()
    resp = _analyze(client, key="vlk_" + "f" * 32)
    assert resp.status_code == 401
    assert resp.get_json() == {"success": False, "message": INVALID_MSG}
    assert "WWW-Authenticate" not in resp.headers


def test_nogate_malformed_key_is_401(client, fake):
    fake()
    resp = _analyze(client, key="not-a-key")
    assert resp.status_code == 401 and resp.get_json()["message"] == INVALID_MSG
    assert "WWW-Authenticate" not in resp.headers


def test_nogate_revoked_key_is_401(client, fake, clock):
    fake()
    data = _create(client)
    client.post("/api/console/keys/%s/revoke" % data["item"]["id"])
    resp = _analyze(client, key=data["key"])
    assert resp.status_code == 401
    assert resp.get_json() == {"success": False, "message": REVOKED_MSG}
    assert "WWW-Authenticate" not in resp.headers


def test_nogate_no_key_is_open_and_not_counted(client, fake):
    fake()
    data = _create(client)
    resp = _analyze(client)
    assert resp.status_code == 200
    assert _used(client, data["item"]["id"]) == 0


def test_nogate_blank_key_header_is_treated_as_absent(client, fake):
    """A1：全空白的 `X-API-Key` 视同未带（不判 401）。"""
    fake()
    data = _create(client)
    resp = _analyze(client, key="   ")
    assert resp.status_code == 200
    assert _used(client, data["item"]["id"]) == 0


def test_nogate_key_on_other_endpoints_passes(client, fake):
    fake()
    data = _create(client)
    secret = data["key"]
    assert _upload(client, key=secret).status_code == 200
    assert client.get("/api/kernels", headers=_headers(secret)).status_code == 200
    assert client.get("/api/cases", headers=_headers(secret)).status_code == 200
    assert client.get("/media/uploads/c1/none.png", headers=_headers(secret)).status_code == 404
    assert _used(client, data["item"]["id"]) == 0


def test_gate_no_credentials_is_plain_401_with_www(monkeypatch, fake):
    fake()
    client = _gate_client(monkeypatch)
    resp = client.get("/api/health")
    assert resp.status_code == 401
    assert resp.get_data(as_text=True) == "需要口令才能访问。"
    header = resp.headers.get("WWW-Authenticate", "")
    assert 'Basic realm="VeriLens"' in header


def test_gate_valid_key_only_can_analyze(monkeypatch, fake, clock):
    fake()
    client = _gate_client(monkeypatch)
    created = api_keys.create_key("gate-k", "", "trial")
    secret = created["data"]["key"]
    resp = _analyze(client, key=secret)
    assert resp.status_code == 200, resp.get_json()
    body = client.get("/api/console/keys", headers=_basic()).get_json()["data"]
    assert body["keys"][0]["used"] == 1


def test_gate_valid_key_does_not_open_pages(monkeypatch, fake):
    fake()
    client = _gate_client(monkeypatch)
    secret = api_keys.create_key("page-k", "", "trial")["data"]["key"]
    for path in ("/console", "/developers", "/", "/workbench"):
        resp = client.get(path, headers=_headers(secret))
        assert resp.status_code == 401, path
        assert 'Basic realm="VeriLens"' in resp.headers.get("WWW-Authenticate", "")


def test_gate_valid_key_opens_upload_and_media(monkeypatch, fake):
    fake()
    client = _gate_client(monkeypatch)
    secret = api_keys.create_key("up-k", "", "trial")["data"]["key"]
    assert _upload(client, key=secret).status_code == 200
    assert client.get("/media/uploads/c1/x.png", headers=_headers(secret)).status_code == 404


def test_gate_basic_opens_console_api(monkeypatch, fake):
    fake()
    client = _gate_client(monkeypatch)
    resp = client.get("/api/console/keys", headers=_basic())
    assert resp.status_code == 200


def test_gate_key_with_valid_basic_on_console_is_403(monkeypatch, fake):
    """S5：带密钥访问管理接口一律 403 —— 即使同时带了正确 Basic。"""
    fake()
    client = _gate_client(monkeypatch)
    created = api_keys.create_key("mgmt-k", "", "trial")
    secret = created["data"]["key"]
    key_id = created["data"]["item"]["id"]
    headers = _headers(secret, _basic())
    for resp in (
        client.get("/api/console/keys", headers=headers),
        client.post("/api/console/keys", json={"name": "x", "plan": "trial"}, headers=headers),
        client.post("/api/console/keys/%s/revoke" % key_id, headers=headers),
    ):
        assert resp.status_code == 403
        assert resp.get_json() == {"success": False, "message": MANAGE_MSG}


def test_gate_invalid_key_on_console_is_also_403(monkeypatch, fake):
    fake()
    client = _gate_client(monkeypatch)
    resp = client.get("/api/console/keys", headers=_headers("vlk_" + "e" * 32, _basic()))
    assert resp.status_code == 403 and resp.get_json()["message"] == MANAGE_MSG


def test_gate_key_on_console_page_is_403_without_basic(monkeypatch, fake):
    fake()
    client = _gate_client(monkeypatch)
    secret = api_keys.create_key("page-mgmt", "", "trial")["data"]["key"]
    resp = client.get("/api/console/keys", headers=_headers(secret))
    assert resp.status_code == 403 and resp.get_json()["message"] == MANAGE_MSG


def test_gate_key_on_unknown_console_path_is_403(monkeypatch, fake):
    """`before_request` 在路由匹配失败时也跑：`/api/console/不存在` + 密钥 → 403（不是 404）。"""
    fake()
    client = _gate_client(monkeypatch)
    secret = api_keys.create_key("unknown-path", "", "trial")["data"]["key"]
    resp = client.get("/api/console/nope", headers=_headers(secret, _basic()))
    assert resp.status_code == 403 and resp.get_json()["message"] == MANAGE_MSG


def test_gate_unknown_api_path_with_valid_key_is_404_json(monkeypatch, fake):
    fake()
    client = _gate_client(monkeypatch)
    secret = api_keys.create_key("unknown-api", "", "trial")["data"]["key"]
    resp = client.get("/api/nope", headers=_headers(secret))
    assert resp.status_code == 404
    assert resp.get_json()["message"] == "接口不存在：/api/nope"


def test_gate_wrong_basic_on_console_api_is_401(monkeypatch, fake):
    fake()
    client = _gate_client(monkeypatch)
    resp = client.get("/api/console/keys", headers=_basic(pwd="wrong"))
    assert resp.status_code == 401
    assert resp.get_data(as_text=True) == "需要口令才能访问。"


def test_nogate_console_open_without_any_credential(client, fake):
    fake()
    assert client.get("/console").status_code == 200
    data = _create(client, name="open-nogate")
    assert client.post("/api/console/keys/%s/revoke" % data["item"]["id"]).status_code == 200


def test_store_unavailable_reports_503_on_business_api(client, fake):
    """Q8：存储损坏时带密钥调业务 API → 503（不伪装成「密钥无效」）。"""
    fake()
    secret = _create(client, name="corrupt-k")["key"]
    api_keys.store_path().write_text("{broken", encoding="utf-8")
    resp = _analyze(client, key=secret)
    assert resp.status_code == 503
    assert resp.get_json() == {"success": False, "message": UNAVAILABLE_MSG}


def test_store_unavailable_does_not_affect_keyless_calls(client, fake):
    """不带密钥的调用完全不读密钥存储 → 存储损坏对它零影响。"""
    fake()
    _create(client, name="any")
    api_keys.store_path().write_text("{broken", encoding="utf-8")
    assert _analyze(client).status_code == 200


# =================================================================== F 计量
def test_analyze_200_updates_used_and_last_used(client, fake, clock):
    fake()
    clock(2027, 1, 15, 11)
    data = _create(client, name="m1")
    assert _analyze(client, key=data["key"]).status_code == 200
    item = _list(client)["keys"][0]
    assert item["used"] == 1
    assert item["last_used_at"] == "2027-01-15 11:00:00"


def test_analyze_fallback_source_counts(client, fake):
    """`final.source=fallback`（kernel=traditional）视作真实计算 → 计次。"""
    fake()
    data = _create(client, name="m2")
    resp = client.post(
        "/api/analyze",
        data={"file": (io.BytesIO(_png()), "a.png"), "kernel": "traditional"},
        headers=_headers(data["key"]),
        content_type=MULTIPART,
    )
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["data"]["final"]["source"] == "fallback"
    assert _used(client, data["item"]["id"]) == 1


def test_analyze_cached_does_not_count_nor_touch_last_used(client, fake, clock):
    """A 口径：缓存命中不计次，也不更新 last_used_at。"""
    clock(2027, 1, 15, 10)
    box = fake(deep_cls=_CachedAfterFirstDeep)
    data = _create(client, name="m3")
    secret = data["key"]

    first = _analyze(client, key=secret)
    assert first.status_code == 200
    assert first.get_json()["data"]["final"]["source"] == "live"
    item = _list(client)["keys"][0]
    assert item["used"] == 1 and item["last_used_at"] == "2027-01-15 10:00:00"

    clock(2027, 1, 15, 18)
    second = _analyze(client, key=secret)
    assert second.status_code == 200
    assert second.get_json()["data"]["final"]["source"] == "cached"
    item = _list(client)["keys"][0]
    assert item["used"] == 1
    assert item["last_used_at"] == "2027-01-15 10:00:00"
    assert box["deep"].calls == 2


def test_analyze_400_missing_file_not_counted(client, fake):
    fake()
    data = _create(client, name="m4")
    resp = client.post("/api/analyze", data={}, headers=_headers(data["key"]),
                       content_type=MULTIPART)
    assert resp.status_code == 400
    assert _used(client, data["item"]["id"]) == 0


def test_analyze_404_missing_case_not_counted(client, fake):
    fake()
    data = _create(client, name="m5")
    resp = client.post("/api/analyze", json={"case_id": "nope", "filename": "x.png"},
                       headers=_headers(data["key"]))
    assert resp.status_code == 404
    assert _used(client, data["item"]["id"]) == 0


def test_analyze_413_too_large_not_counted(client, fake):
    fake()
    data = _create(client, name="m6")
    big = b"\0" * (24 * 1024 * 1024 + 1024)
    resp = client.post("/api/analyze",
                       data={"file": (io.BytesIO(big), "big.png")},
                       headers=_headers(data["key"]),
                       content_type=MULTIPART)
    assert resp.status_code == 413
    assert _used(client, data["item"]["id"]) == 0
    assert _analyze(client, key=data["key"]).status_code == 200   # 密钥仍然可用


def test_analyze_503_both_channels_failed_not_counted(client, fake):
    fake(deep_result=_deep_failed(), trad_result=_trad_failed())
    data = _create(client, name="m7")
    resp = _analyze(client, key=data["key"])
    assert resp.status_code == 503
    assert _used(client, data["item"]["id"]) == 0


def test_other_endpoints_never_count(client, fake):
    """M2：`/api/analyze` 以外的接口带密钥调用一律不计次。"""
    fake()
    data = _create(client, name="m8")
    secret = data["key"]
    up = _upload(client, key=secret).get_json()["data"]
    headers = _headers(secret)

    calls = [
        client.post("/api/guess_domain", data={"file": (io.BytesIO(_png()), "a.png")},
                    headers=headers, content_type=MULTIPART),
        client.get("/api/cases", headers=headers),
        client.get("/api/cases/c1", headers=headers),
        client.get("/api/kernels", headers=headers),
        client.get("/api/audit", headers=headers),
        client.get("/api/status", headers=headers),
        client.get("/api/cache", headers=headers),
        client.get("/api/health", headers=headers),
        client.get("/api/review/queue", headers=headers),
        client.post("/api/report/generate", json={}, headers=headers),
        client.get("/api/report/download/none", headers=headers),
        client.get("/api/cache/clear", headers=headers),
        client.get("/media/uploads/%s/%s" % (up["case_id"], up["filename"]), headers=headers),
        client.get("/media/artifacts/masks/x.png", headers=headers),
    ]
    for resp in calls:
        assert resp.status_code not in (401, 403, 429)
    assert _used(client, data["item"]["id"]) == 0


def test_keyless_calls_never_count_any_key(client, fake):
    """M3：未带密钥的调用不计次（不占任何密钥的额度）。"""
    fake()
    data = _create(client, name="m9")
    assert _analyze(client).status_code == 200
    assert _used(client, data["item"]["id"]) == 0


def test_key_with_basic_still_counts_once(client, fake):
    """同时带 Basic 与有效密钥：按密钥裁决并计次（不去重、不双计）。"""
    fake()
    data = _create(client, name="m10")
    resp = _analyze(client, key=data["key"], extra=_basic())
    assert resp.status_code == 200
    assert _used(client, data["item"]["id"]) == 1


def test_usage_never_written_into_audit(client, fake):
    """Q9：密钥事件不进审计；审计里不出现明文/前缀。"""
    fake()
    data = _create(client, name="m11")
    secret = data["key"]
    assert _analyze(client, key=secret).status_code == 200
    audit = client.get("/api/audit").get_data(as_text=True)
    assert secret not in audit
    assert "vlk_" not in audit


# ---------------------------------------------------------------- A2：计次失败不静默（QA I-02）
def test_charge_exception_keeps_200_and_warns(client, fake, monkeypatch, caplog):
    """A2：计次抛异常 → 响应仍是 200 / success=true，但**必须** log.warning 留痕。

    这条锁的是 QA 变异 M6b（把 analyze 里的 try/except 去掉 → 整个请求 500）：
    变异后本用例必红（未捕获异常直接把请求打挂）。
    """
    fake()
    data = _create(client, name="a2-raise")
    key_id = data["item"]["id"]
    secret = data["key"]

    def boom(*args, **kwargs):
        raise OSError("disk full (simulated)")

    monkeypatch.setattr(api_keys, "charge", boom)
    with caplog.at_level("WARNING"):
        resp = _analyze(client, key=secret)

    assert resp.status_code == 200
    assert resp.get_json()["success"] is True
    assert "final" in resp.get_json()["data"]
    assert _used(client, key_id) == 0                      # 没落盘就是没落盘
    assert "计次失败" in caplog.text
    assert "disk full (simulated)" in caplog.text
    assert key_id in caplog.text


def test_charge_write_failure_keeps_200_and_warns(client, fake, monkeypatch, caplog):
    """A2 的另一半：charge 内部写盘失败（返回 success=False、不抛异常）同样要留痕。

    只 catch 异常是不够的 —— `_save` 失败时 charge 走的是「返回 error dict」这条路，
    若 analyze 不看返回值，「计次没落盘」就静默过去了。
    """
    fake()
    data = _create(client, name="a2-write")
    key_id = data["item"]["id"]
    secret = data["key"]
    real_save = api_keys._save

    def boom(keys, upload_dir=None):
        raise OSError("disk full")

    monkeypatch.setattr(api_keys, "_save", boom)
    with caplog.at_level("WARNING"):
        resp = _analyze(client, key=secret)

    assert resp.status_code == 200
    assert resp.get_json()["success"] is True
    assert _used(client, key_id) == 0
    assert "计次失败" in caplog.text
    assert "write_failed" in caplog.text

    # 写盘恢复后再来一次：从 0 计到 1（没有半写状态）
    monkeypatch.setattr(api_keys, "_save", real_save)
    assert _analyze(client, key=secret).status_code == 200
    assert _used(client, key_id) == 1


def test_cached_hit_never_logs_charge_failure(client, fake, caplog):
    """缓存命中不写盘 → 不该出现「计次失败」的假告警。"""
    box = fake(deep_cls=_CachedAfterFirstDeep)
    data = _create(client, name="a2-cached")
    secret = data["key"]
    assert _analyze(client, key=secret).status_code == 200
    with caplog.at_level("WARNING"):
        second = _analyze(client, key=secret)
    assert second.status_code == 200
    assert second.get_json()["data"]["final"]["source"] == "cached"
    assert "计次失败" not in caplog.text
    assert box["deep"].calls == 2


# =================================================================== G 额度与 429
def _quota_body(key_id, resp, plan_name, quota, used, period="2027-01"):
    assert resp.status_code == 429, resp.get_json()
    body = resp.get_json()
    assert body == {"success": False, "message": quota_message({
        "plan_name": plan_name, "quota": quota, "used": used, "period": period})}
    assert "data" not in body


def test_trial_blocks_at_500_with_verbatim_message(client, fake, clock):
    clock(2027, 1, 15, 10)
    box = fake()
    data = _create(client, name="q-trial", plan="trial")
    _set_used(data["item"]["id"], 500)
    uploads_before = sorted(p.name for p in api_keys.store_path().parent.iterdir())

    resp = _analyze(client, key=data["key"])
    _quota_body(data["item"]["id"], resp, "内测邀请", 500, 500)
    assert resp.get_json()["message"] == (
        "本月分析额度已用尽：内测邀请 月度额度 500 次，已用 500 次。"
        "账期 2027-01，下月 1 日（服务器本地时间）自动重置。")
    assert _used(client, data["item"]["id"]) == 500
    assert box["deep"].calls == 0 and box["trad"].calls == 0        # 没有推理
    assert sorted(p.name for p in api_keys.store_path().parent.iterdir()) == uploads_before
    assert "Retry-After" not in resp.headers
    assert not any(k.lower().startswith("x-ratelimit") for k in resp.headers.keys())


def test_metered_blocks_at_1000(client, fake):
    fake()
    data = _create(client, name="q-metered", plan="metered")
    _set_used(data["item"]["id"], 1000)
    _quota_body(data["item"]["id"], _analyze(client, key=data["key"]), "按量付费", 1000, 1000)


def test_team_overage_allowed_at_5001(client, fake):
    """团队版额度 5000，超出仍放行（记超额），到 10000 才 429。"""
    fake()
    data = _create(client, name="q-team", plan="team")
    _set_used(data["item"]["id"], 5000)
    resp = _analyze(client, key=data["key"])
    assert resp.status_code == 200
    item = _list(client)["keys"][0]
    assert item["used"] == 5001 and item["overage_allowed"] is True
    assert item["est_cost"] == api_keys.est_cost("team", 5001)


def test_team_blocks_at_10000(client, fake):
    fake()
    data = _create(client, name="q-team-max", plan="team")
    _set_used(data["item"]["id"], 10000)
    _quota_body(data["item"]["id"], _analyze(client, key=data["key"]), "团队版", 5000, 10000)


def test_business_overage_allowed_at_30001(client, fake):
    fake()
    data = _create(client, name="q-biz", plan="business")
    _set_used(data["item"]["id"], 30000)
    assert _analyze(client, key=data["key"]).status_code == 200
    assert _used(client, data["item"]["id"]) == 30001


def test_business_blocks_at_60000(client, fake):
    fake()
    data = _create(client, name="q-biz-max", plan="business")
    _set_used(data["item"]["id"], 60000)
    _quota_body(data["item"]["id"], _analyze(client, key=data["key"]), "业务版", 30000, 60000)


def test_quota_is_per_key(client, fake):
    fake()
    capped = _create(client, name="q-a", plan="trial")
    other = _create(client, name="q-b", plan="trial")
    _set_used(capped["item"]["id"], 500)
    assert _analyze(client, key=capped["key"]).status_code == 429
    assert _analyze(client, key=other["key"]).status_code == 200
    assert _used(client, other["item"]["id"]) == 1
    assert _used(client, capped["item"]["id"]) == 500


def test_429_is_sticky_and_does_not_consume(client, fake):
    fake()
    data = _create(client, name="q-sticky", plan="trial")
    _set_used(data["item"]["id"], 500)
    for _ in range(2):
        assert _analyze(client, key=data["key"]).status_code == 429
    assert _used(client, data["item"]["id"]) == 500


def test_429_only_guards_post_analyze(client, fake):
    """额度满只拦 `POST /api/analyze`；其它方法与接口照常（没有限流中间件）。"""
    fake()
    data = _create(client, name="q-scope", plan="trial")
    _set_used(data["item"]["id"], 500)
    headers = _headers(data["key"])
    assert client.get("/api/kernels", headers=headers).status_code == 200
    assert _upload(client, key=data["key"]).status_code == 200
    assert client.get("/api/audit", headers=headers).status_code == 200
    assert _analyze(client, key=data["key"]).status_code == 429


def test_quota_message_is_single_template():
    """429 文案只有一个模板（metered 的 1000 护栏与 team 的 10000 到顶都走同一句）。"""
    snap = api_keys.snapshot({
        "id": "k_1", "name": "n", "plan": "metered", "prefix": "vlk_0000",
        "key_hash": "h", "state": "active", "period": api_keys.current_period(),
        "period_used": 1000,
    })
    assert quota_message(snap).startswith("本月分析额度已用尽：按量付费 月度额度 1000 次，已用 1000 次。")


def test_429_body_has_no_retry_or_ratelimit_headers(client, fake):
    fake()
    data = _create(client, name="q-headers", plan="trial")
    _set_used(data["item"]["id"], 500)
    resp = _analyze(client, key=data["key"])
    assert resp.status_code == 429
    for name in resp.headers.keys():
        lowered = name.lower()
        assert lowered not in ("retry-after",)
        assert not lowered.startswith("x-ratelimit")


# =================================================================== H 账期
def test_period_rollover_reads_zero_then_counts_from_one(client, fake, clock):
    fake()
    data = _create(client, name="p-roll", plan="trial")
    _set_used(data["item"]["id"], 7, period="2027-01")

    clock(2027, 2, 1, 0)
    body = _list(client)
    assert body["period"] == "2027-02" and body["period_resets_on"] == "2027-03-01"
    item = body["keys"][0]
    assert item["used"] == 0 and item["period"] == "2027-02"

    assert _analyze(client, key=data["key"]).status_code == 200
    assert _used(client, data["item"]["id"]) == 1          # 不结转旧账期的 7
    stored = json.loads(_store_text())["keys"][0]
    assert stored["period"] == "2027-02" and stored["period_used"] == 1


def test_period_resets_on_december_rolls_over_year():
    assert api_keys.period_resets_on("2027-12") == "2028-01-01"
    assert api_keys.period_resets_on("2027-01") == "2027-02-01"


def test_period_resets_on_rejects_garbage():
    assert api_keys.period_resets_on("2027-13") == ""
    assert api_keys.period_resets_on("not-a-period") == ""
    assert api_keys.period_resets_on(None) == ""


def test_snapshot_does_not_write_on_read(client):
    """读路径只按账期比较，不写盘（文件字节不变）。"""
    data = _create(client, name="p-ro")
    _set_used(data["item"]["id"], 3, period="2020-01")
    before = api_keys.store_path().read_bytes()
    assert _list(client)["keys"][0]["used"] == 0
    assert api_keys.store_path().read_bytes() == before


# =================================================================== I 预估费用
def test_est_cost_examples():
    assert api_keys.est_cost("trial", 500) == 0.0
    assert api_keys.est_cost("metered", 1000) == 500.0
    assert api_keys.est_cost("team", 5000) == 1500.0
    assert api_keys.est_cost("team", 5230) == 1580.5
    assert api_keys.est_cost("team", 10000) == 3250.0
    assert api_keys.est_cost("business", 30000) == 6000.0
    assert api_keys.est_cost("business", 60000) == 13500.0


def test_est_cost_zero_usage():
    """0 次也不改月费口径：内测邀请 / 按量从 0 起算，团队版与业务版仍按月费。"""
    assert api_keys.est_cost("trial", 0) == 0.0
    assert api_keys.est_cost("metered", 0) == 0.0
    assert api_keys.est_cost("team", 0) == 1500.0
    assert api_keys.est_cost("business", 0) == 6000.0


def test_est_cost_two_decimals():
    for plan, used in (("trial", 12), ("metered", 7), ("team", 5231), ("business", 30001)):
        value = api_keys.est_cost(plan, used)
        assert round(value, 2) == value


def test_summary_total_includes_revoked_key_usage(client, fake):
    fake()
    alive = _create(client, name="c-alive", plan="team")
    dead = _create(client, name="c-dead", plan="metered")
    _set_used(alive["item"]["id"], 5230)      # 1500 + 230×0.35 = 1580.50
    _set_used(dead["item"]["id"], 1000)       # 1000×0.50 = 500.00
    client.post("/api/console/keys/%s/revoke" % dead["item"]["id"])

    body = _list(client)
    assert body["summary"]["active_keys"] == 1 and body["summary"]["revoked_keys"] == 1
    assert body["summary"]["total_used"] == 6230
    assert body["summary"]["total_est_cost"] == 2080.5
    item = [k for k in body["keys"] if k["id"] == dead["item"]["id"]][0]
    assert item["state"] == "revoked" and item["est_cost"] == 500.0


def test_list_sorted_newest_first(client, fake, clock):
    clock(2027, 1, 10, 9)
    _create(client, name="s1")
    clock(2027, 1, 11, 9)
    _create(client, name="s2")
    clock(2027, 1, 12, 9)
    _create(client, name="s3")
    names = [item["name"] for item in _list(client)["keys"]]
    assert names == ["s3", "s2", "s1"]


# =================================================================== J 并发
def test_concurrent_charges_no_loss(client, fake):
    """C1：8 线程 × 20 次成功 analyze → `used` 增量恰为 160，存储始终可解析。"""
    fake()
    data = _create(client, name="c-160", plan="business")
    secret = data["key"]
    up = _upload(client).get_json()["data"]
    app = create_app()
    app.config.update(TESTING=True)

    errors: list = []
    barrier = threading.Barrier(8)

    def worker():
        local = app.test_client()
        barrier.wait()
        for _ in range(20):
            resp = local.post("/api/analyze",
                              json={"case_id": up["case_id"], "filename": up["filename"]},
                              headers={KEY_HEADER: secret})
            if resp.status_code != 200:
                errors.append(resp.status_code)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors
    assert _used(client, data["item"]["id"]) == 160
    json.loads(_store_text())


def test_concurrent_two_keys_do_not_mix(client, fake):
    """C2：两把密钥各 40 次并发 → 各 +40，不串账。"""
    fake()
    a = _create(client, name="c-a", plan="business")
    b = _create(client, name="c-b", plan="business")
    up = _upload(client).get_json()["data"]
    app = create_app()
    app.config.update(TESTING=True)
    errors: list = []

    def worker(secret):
        local = app.test_client()
        for _ in range(40):
            resp = local.post("/api/analyze",
                              json={"case_id": up["case_id"], "filename": up["filename"]},
                              headers={KEY_HEADER: secret})
            if resp.status_code != 200:
                errors.append(resp.status_code)

    threads = [threading.Thread(target=worker, args=(a["key"],)),
               threading.Thread(target=worker, args=(b["key"],))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors
    assert _used(client, a["item"]["id"]) == 40
    assert _used(client, b["item"]["id"]) == 40


def test_concurrent_creates_all_persist(client):
    """C3：并发创建 5 把（不同名）→ 5 条记录，id 互异，文件可解析。"""
    errors: list = []
    barrier = threading.Barrier(5)

    def worker(i):
        barrier.wait()
        res = api_keys.create_key("并发-%d" % i, "", "trial")
        if not res.get("success"):
            errors.append(res)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors
    data = _list(client)
    ids = [item["id"] for item in data["keys"]]
    assert len(ids) == 5 and len(set(ids)) == 5
    json.loads(_store_text())


def test_concurrent_revokes_leave_others_active(client):
    """C3 续：并发撤销 3 把 → 状态正确，剩余那把不受影响。"""
    keys = [_create(client, name="rv-%d" % i) for i in range(4)]
    barrier = threading.Barrier(3)

    def worker(key_id):
        barrier.wait()
        api_keys.revoke_key(key_id)

    threads = [threading.Thread(target=worker, args=(keys[i]["item"]["id"],)) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    states = {item["id"]: item["state"] for item in _list(client)["keys"]}
    for i in range(3):
        assert states[keys[i]["item"]["id"]] == "revoked"
    assert states[keys[3]["item"]["id"]] == "active"


def test_store_stays_parseable_during_concurrent_writes(client, fake):
    """C5：并发写期间反复读存储文件，每次都必须能解析成合法 JSON。"""
    fake()
    data = _create(client, name="c-parse", plan="business")
    secret = data["key"]
    up = _upload(client).get_json()["data"]
    app = create_app()
    app.config.update(TESTING=True)
    stop = threading.Event()
    bad: list = []

    stats = {"reads": 0, "transient": 0}

    def reader():
        while not stop.is_set():
            try:
                json.loads(api_keys.store_path().read_text(encoding="utf-8"))
                stats["reads"] += 1
            except FileNotFoundError:
                continue
            except PermissionError:
                # Windows：别人正在 os.replace 时读会被瞬时挡掉（占用），不是内容坏了
                stats["transient"] += 1
                continue
            except Exception as exc:  # noqa: BLE001 —— 真损坏（半截 JSON / 解析失败）才算
                bad.append(repr(exc))
            time.sleep(0.005)

    def writer():
        local = app.test_client()
        for _ in range(25):
            local.post("/api/analyze",
                       json={"case_id": up["case_id"], "filename": up["filename"]},
                       headers={KEY_HEADER: secret})

    tail = threading.Thread(target=reader)
    tail.start()
    workers = [threading.Thread(target=writer) for _ in range(4)]
    for t in workers:
        t.start()
    for t in workers:
        t.join()
    stop.set()
    tail.join()

    assert not bad, bad[:3]
    assert stats["reads"] > 0, "读线程一次都没读到（测试没跑起来）"
    assert _used(client, data["item"]["id"]) == 100


# =================================================================== E 删除已撤销记录（2027-01 增量）
def _revoke(client, key_id):
    resp = client.post("/api/console/keys/%s/revoke" % key_id)
    assert resp.status_code == 200, resp.get_json()
    return resp


def _delete(client, key_id, headers=None):
    return client.delete("/api/console/keys/%s" % key_id, headers=headers or {})


def test_delete_messages_are_verbatim():
    """两条删除口径的中文 message 逐字锁定（前端与文档都按这两句抄）。"""
    assert api_keys.MSG_NOT_REVOKED == "只有已撤销的密钥才能删除；请先撤销再删除。"
    assert api_keys.MSG_DELETE_NOT_FOUND == "密钥不存在（可能已被删除）。"


def test_delete_active_key_is_409_and_keeps_record(client):
    """启用中的密钥不能直接删：409 + 中文说明，记录、状态与可用性都不变。"""
    created = _create(client, name="stay-active")
    key_id, secret = created["item"]["id"], created["key"]
    resp = _delete(client, key_id)
    assert resp.status_code == 409
    assert resp.get_json() == {"success": False, "message": api_keys.MSG_NOT_REVOKED}
    assert "code" not in resp.get_json()

    data = _list(client)
    assert [item["id"] for item in data["keys"]] == [key_id]
    assert data["keys"][0]["state"] == "active"
    assert data["summary"]["active_keys"] == 1 and data["summary"]["total_keys"] == 1
    assert api_keys.authenticate(secret)["status"] == "ok"


def test_delete_unknown_key_is_404(client):
    resp = _delete(client, "k_deadbeef")
    assert resp.status_code == 404
    assert resp.get_json() == {"success": False, "message": api_keys.MSG_DELETE_NOT_FOUND}


def test_delete_without_store_is_404(client):
    """空存储（文件都不存在）删任何 id → 404，不落盘、不报 503。"""
    resp = _delete(client, "k_00000000")
    assert resp.status_code == 404
    assert resp.get_json()["message"] == api_keys.MSG_DELETE_NOT_FOUND
    assert not api_keys.store_path().exists()


def test_delete_revoked_key_removes_record_and_usage(client):
    """撤销后删除 → 200 + `data.deleted`；记录消失、概览计数与用量/费用同步减少。"""
    keep = _create(client, name="keep", plan="trial")
    gone = _create(client, name="gone", plan="team")
    gone_id, gone_secret = gone["item"]["id"], gone["key"]
    _set_used(gone_id, 7)
    _set_used(keep["item"]["id"], 3)

    before = _list(client)
    assert before["summary"] == {
        "active_keys": 2, "revoked_keys": 0, "total_keys": 2,
        "total_used": 10, "total_est_cost": 1500.0,
    }

    _revoke(client, gone_id)
    revoked = _list(client)
    assert revoked["summary"]["revoked_keys"] == 1 and revoked["summary"]["total_used"] == 10

    resp = _delete(client, gone_id)
    assert resp.status_code == 200
    assert resp.get_json() == {"success": True, "data": {"deleted": gone_id}}

    after = _list(client)
    assert [item["id"] for item in after["keys"]] == [keep["item"]["id"]]
    assert after["summary"] == {
        "active_keys": 1, "revoked_keys": 0, "total_keys": 1,
        "total_used": 3, "total_est_cost": 0.0,
    }
    # 记录真的从存储文件里移除；被删的密钥不再能通过校验（不是「已撤销」，是查无此哈希）
    stored = json.loads(_store_text())["keys"]
    assert [rec["id"] for rec in stored] == [keep["item"]["id"]]
    assert all(set(rec) == set(api_keys.RECORD_FIELDS) for rec in stored)
    assert api_keys.authenticate(gone_secret)["status"] == "invalid"
    assert api_keys.authenticate(keep["key"])["status"] == "ok"


def test_delete_twice_is_404_second_time(client):
    """删除不是幂等成功：第二次删同一个 id → 404，并说明可能已被删除。"""
    key_id = _create(client, name="twice")["item"]["id"]
    _revoke(client, key_id)
    first = _delete(client, key_id)
    assert first.status_code == 200 and first.get_json()["data"]["deleted"] == key_id
    second = _delete(client, key_id)
    assert second.status_code == 404
    assert second.get_json() == {"success": False, "message": api_keys.MSG_DELETE_NOT_FOUND}
    assert "可能已被删除" in second.get_json()["message"]


def test_delete_only_affects_target_record(client):
    """删一条不影响同名的另一条 / 其它记录：只移走目标那一行。"""
    a = _create(client, name="same", plan="trial")["item"]["id"]
    b = _create(client, name="other", plan="trial")["item"]["id"]
    _revoke(client, a)
    _revoke(client, b)
    assert _delete(client, a).status_code == 200
    left = _list(client)
    assert [item["id"] for item in left["keys"]] == [b]
    assert left["summary"]["revoked_keys"] == 1 and left["summary"]["total_keys"] == 1


@pytest.mark.parametrize("bad_id", ["k_nope", "%3Cscript%3E", "k_' OR 1=1", "%2e%2e", "k_00000000"])
def test_delete_bad_ids_are_404(client, bad_id):
    resp = _delete(client, bad_id)
    assert resp.status_code == 404
    assert resp.get_json()["message"] == api_keys.MSG_DELETE_NOT_FOUND


def test_delete_encoded_path_traversal_is_404(client):
    """带编码斜杠的 id 被路由规范化掉 → 仍是 404（不是 500、不越权删除）。"""
    resp = _delete(client, "..%2F..%2Fetc")
    assert resp.status_code == 404
    assert resp.get_json()["message"].startswith("接口不存在：")


def test_delete_on_unknown_path_is_405_or_404_not_500(client):
    """没有 id 段的 `DELETE /api/console/keys` 不改动任何记录（405，Flask 默认）。"""
    key_id = _create(client, name="no-seg")["item"]["id"]
    _revoke(client, key_id)
    resp = client.delete("/api/console/keys")
    assert resp.status_code == 405
    assert [item["id"] for item in _list(client)["keys"]] == [key_id]


def test_delete_corrupt_store_is_503_and_file_untouched(client):
    """存储损坏：删除 → 503（既有文案），原文件字节一个都不变。"""
    key_id = _create(client, name="corrupt-del")["item"]["id"]
    _revoke(client, key_id)
    path = api_keys.store_path()
    raw = "{ 坏掉的 json".encode("utf-8")
    path.write_bytes(raw)

    resp = _delete(client, key_id)
    assert resp.status_code == 503
    assert resp.get_json() == {"success": False, "message": api_keys.MSG_STORE_UNAVAILABLE}
    assert api_keys.delete_key(key_id)["reason"] == "store_unavailable"
    assert path.read_bytes() == raw


def test_delete_write_failure_is_500_and_keeps_record(client, monkeypatch):
    """写盘失败：500（不静默成功），记录仍在、仍是已撤销。"""
    key_id = _create(client, name="wfail")["item"]["id"]
    _revoke(client, key_id)
    real_save = api_keys._save

    def boom(keys, upload_dir=None):
        raise OSError("disk full")

    monkeypatch.setattr(api_keys, "_save", boom)
    resp = _delete(client, key_id)
    assert resp.status_code == 500
    assert resp.get_json() == {"success": False, "message": api_keys.MSG_WRITE_FAILED}
    assert api_keys.delete_key(key_id)["reason"] == "write_failed"

    monkeypatch.setattr(api_keys, "_save", real_save)
    data = _list(client)
    assert [item["id"] for item in data["keys"]] == [key_id]
    assert data["keys"][0]["state"] == "revoked"


def test_delete_endpoint_is_no_store(client):
    """删除接口的每种状态码响应都带 `Cache-Control: no-store`。"""
    active = _create(client, name="ns-active")["item"]["id"]
    revoked = _create(client, name="ns-revoked")["item"]["id"]
    _revoke(client, revoked)
    for resp in (_delete(client, active), _delete(client, "k_nope"), _delete(client, revoked)):
        assert resp.headers.get("Cache-Control") == "no-store", resp.status_code


def test_delete_with_api_key_is_403_even_nogate(client):
    """无门口令环境里带 `X-API-Key` 删 → 403（guard 的 /api/console 规则先于一切）。"""
    created = _create(client, name="key-del")
    key_id, secret = created["item"]["id"], created["key"]
    _revoke(client, key_id)
    resp = _delete(client, key_id, headers=_headers(secret))
    assert resp.status_code == 403
    assert resp.get_json() == {"success": False, "message": MANAGE_MSG}
    assert [item["id"] for item in _list(client)["keys"]] == [key_id]


def test_gate_basic_and_key_rules_on_delete(monkeypatch):
    """口令门禁开启时：无凭证 401、正确 Basic 可删、带密钥（即使带 Basic）一律 403。"""
    client = _gate_client(monkeypatch)
    created = _create(client, name="gate-del", headers=_basic())
    key_id, secret = created["item"]["id"], created["key"]
    assert client.post("/api/console/keys/%s/revoke" % key_id, headers=_basic()).status_code == 200

    assert client.delete("/api/console/keys/%s" % key_id).status_code == 401
    with_key = client.delete("/api/console/keys/%s" % key_id, headers=_headers(secret, _basic()))
    assert with_key.status_code == 403 and with_key.get_json()["message"] == MANAGE_MSG

    ok = client.delete("/api/console/keys/%s" % key_id, headers=_basic())
    assert ok.status_code == 200 and ok.get_json()["data"]["deleted"] == key_id
    again = client.delete("/api/console/keys/%s" % key_id, headers=_basic())
    assert again.status_code == 404
    assert again.get_json()["message"] == api_keys.MSG_DELETE_NOT_FOUND


def test_delete_after_revoke_via_store_api_only(client):
    """撤销 + 删除走同一个存储：被删的 id 在 `revoke_key` 里也已经找不到。"""
    key_id = _create(client, name="svc-flow")["item"]["id"]
    assert api_keys.delete_key(key_id)["reason"] == "not_revoked"
    assert api_keys.revoke_key(key_id)["success"] is True
    deleted = api_keys.delete_key(key_id)
    assert deleted == {"success": True, "data": {"deleted": key_id}}
    assert api_keys.revoke_key(key_id)["reason"] == "not_found"
    assert api_keys.delete_key(key_id)["reason"] == "not_found"


def test_delete_revoked_key_frees_slot_and_name_is_reusable(client):
    """删掉已撤销的记录后：启用数上限照旧只看启用中，同名可再建（记录已彻底消失）。"""
    key_id = _create(client, name="reuse-after-del", plan="trial")["item"]["id"]
    _revoke(client, key_id)
    assert _delete(client, key_id).status_code == 200
    again = _create(client, name="reuse-after-del", plan="trial")
    assert again["item"]["name"] == "reuse-after-del"
    assert len(_list(client)["keys"]) == 1


def test_concurrent_delete_and_revoke_keeps_store_valid(client):
    """并发：删除已撤销的 + 撤销启用的同时进行 → 不坏 JSON、结果自洽、无 500。"""
    keys = [_create(client, name="cd-%d" % i)["item"]["id"] for i in range(5)]
    for key_id in keys[:3]:
        _revoke(client, key_id)

    errors: list = []
    barrier = threading.Barrier(7)

    def deleter(key_id):
        barrier.wait()
        resp = _delete(client, key_id)
        if resp.status_code not in (200, 404):
            errors.append((key_id, resp.status_code, resp.get_json()))

    def revoker(key_id):
        barrier.wait()
        res = api_keys.revoke_key(key_id)
        if not res.get("success"):
            errors.append((key_id, res))

    threads = [threading.Thread(target=deleter, args=(keys[i],)) for i in range(3)]
    threads += [threading.Thread(target=deleter, args=(keys[0],))]      # 同 id 并发删
    threads += [threading.Thread(target=revoker, args=(keys[3],)),
                threading.Thread(target=revoker, args=(keys[4],)),
                threading.Thread(target=revoker, args=(keys[4],))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors
    stored = json.loads(_store_text())["keys"]
    stored_ids = {rec["id"] for rec in stored}
    assert stored_ids == {keys[3], keys[4]}, stored_ids
    assert all(rec["state"] == "revoked" for rec in stored)
    assert all(set(rec) == set(api_keys.RECORD_FIELDS) for rec in stored)
    assert all(rec["key_hash"] for rec in stored)
