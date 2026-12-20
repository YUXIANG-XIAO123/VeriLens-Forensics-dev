"""/api/status 运行状态自检（2026-12-20）——服务层与路由层测试。

锁三件事：
1. 接口结构稳定：version / checked_at / kernels / checks，且 kernels 与 /api/kernels 同源；
2. 目录检查随实际状态变化（不存在 → warn，存在可写 → ok）；
3. 运行状态面板确实接在 revamp 前端（分区、容器、接口路径都在）。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.app import create_app
from app.services import selfcheck, storage

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client():
    return create_app().test_client()


def test_status_endpoint_shape(client):
    r = client.get("/api/status")
    assert r.status_code == 200
    body = r.get_json()
    assert body["success"] is True
    data = body["data"]
    assert {"version", "checked_at", "kernels", "checks"} <= set(data)
    # 内核清单与 /api/kernels 同源同文（不另拼一份）
    assert data["kernels"] == client.get("/api/kernels").get_json()["data"]["kernels"]
    keys = [c["key"] for c in data["checks"]]
    for need in ("uploads", "outputs", "weights", "torch", "cache"):
        assert need in keys, f"自检项缺少 {need}"
    for c in data["checks"]:
        assert c["state"] in ("ok", "warn", "fail")
        assert c["label"] and c["detail"]


def test_status_upload_dir_check_follows_actual_state(tmp_path, monkeypatch):
    up = tmp_path / "uploads"
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", up)
    checks = {c["key"]: c for c in selfcheck.build_status()["checks"]}
    assert checks["uploads"]["state"] == "warn"  # 不存在 → 警告（首次上传会创建）
    up.mkdir()
    checks = {c["key"]: c for c in selfcheck.build_status()["checks"]}
    assert checks["uploads"]["state"] == "ok"


def test_status_panel_wired_in_revamp_frontend():
    idx = (ROOT / "app" / "static" / "revamp" / "index.html").read_text(encoding="utf-8")
    assert 'data-section="status"' in idx, "顶栏/侧栏缺少运行状态入口"
    assert 'data-panel="status"' in idx, "缺少运行状态分区容器"
    assert 'id="statusBody"' in idx
    assert "/api/status" in idx, "前端未请求 /api/status"
    css = (ROOT / "app" / "static" / "revamp" / "revamp.css").read_text(encoding="utf-8")
    assert ".rv-status__chip" in css
