"""口令门禁（2026-11-25）：VERILENS_AUTH 设置后才生效。"""
import base64
import importlib

from app import app as app_module


def _client(monkeypatch, auth_spec):
    if auth_spec is None:
        monkeypatch.delenv("VERILENS_AUTH", raising=False)
    else:
        monkeypatch.setenv("VERILENS_AUTH", auth_spec)
    importlib.reload(app_module)
    app = app_module.create_app()
    app.config.update(TESTING=True)
    return app.test_client()


def test_no_auth_env_keeps_public(monkeypatch):
    client = _client(monkeypatch, None)
    assert client.get("/api/health").status_code == 200


def test_auth_env_blocks_without_credentials(monkeypatch):
    client = _client(monkeypatch, "verilens:secret")
    resp = client.get("/api/health")
    assert resp.status_code == 401
    assert "Basic" in resp.headers.get("WWW-Authenticate", "")


def test_auth_env_allows_with_credentials(monkeypatch):
    client = _client(monkeypatch, "verilens:secret")
    token = base64.b64encode(b"verilens:secret").decode()
    resp = client.get("/api/health", headers={"Authorization": "Basic " + token})
    assert resp.status_code == 200


def test_auth_env_rejects_wrong_password(monkeypatch):
    client = _client(monkeypatch, "verilens:secret")
    token = base64.b64encode(b"verilens:wrong").decode()
    resp = client.get("/api/health", headers={"Authorization": "Basic " + token})
    assert resp.status_code == 401
