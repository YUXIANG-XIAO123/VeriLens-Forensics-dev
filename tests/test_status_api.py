"""/api/status 运行状态自检（2026-12-20）——服务层与路由层测试。

锁四件事：
1. 接口结构稳定：version / checked_at / kernels / checks，且 kernels 与 /api/kernels 同源；
2. 目录检查随实际状态变化（不存在 → warn，存在可写 → ok）；
3. 运行状态面板确实接在 revamp 前端（分区、容器、接口路径都在）；
4. 分级与脱敏（B2 / F16）：checks[].level、顶层 summary 自洽，对外文本无绝对路径。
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


# ============================================================ 分级与汇总（B2）

def test_status_checks_carry_level_and_summary_is_consistent(client):
    data = client.get("/api/status").get_json()["data"]
    levels = {c["key"]: c["level"] for c in data["checks"]}
    assert levels["uploads"] == "required"
    assert levels["outputs"] == "required"
    assert levels["weights"] == "required"
    assert levels["torch"] == "required"
    assert levels["cache"] == "optional", "结果缓存只是加速与复用 → optional"
    assert all(c["level"] in ("required", "optional") for c in data["checks"])

    summary = data["summary"]
    assert set(summary) == {"passed", "warn", "fail", "overall"}
    checks = data["checks"]
    assert summary["passed"] == sum(1 for c in checks if c["state"] == "ok")
    assert summary["warn"] == sum(1 for c in checks if c["state"] == "warn")
    assert summary["fail"] == sum(1 for c in checks if c["state"] == "fail")
    assert summary["overall"] in ("ok", "warn", "fail")
    if summary["fail"]:
        assert summary["overall"] == "fail"
    elif summary["warn"]:
        assert summary["overall"] == "warn"
    else:
        assert summary["overall"] == "ok"


def test_summarize_overall_rules():
    def c(key, state, level):
        return {"key": key, "state": state, "level": level}

    assert selfcheck.summarize([c("uploads", "fail", "required")])["overall"] == "fail"
    assert selfcheck.summarize([c("uploads", "warn", "required"),
                                c("cache", "ok", "optional")])["overall"] == "warn"
    optional_fail = selfcheck.summarize([c("uploads", "ok", "required"),
                                          c("cache", "fail", "optional")])
    assert optional_fail["overall"] == "warn", "只有可选失败 → 注意，不是异常"
    assert optional_fail["fail"] == 1

    all_ok = selfcheck.summarize([c("uploads", "ok", "required"),
                                  c("cache", "ok", "optional")])
    assert all_ok == {"passed": 2, "warn": 0, "fail": 0, "overall": "ok"}

    mixed = selfcheck.summarize([c("weights", "fail", "required"),
                                 c("cache", "fail", "optional")])
    assert mixed["overall"] == "fail", "必需项失败优先"


# ============================================================ 路径脱敏（F16）

def test_status_payload_has_no_absolute_paths(client):
    import json
    import re

    data = client.get("/api/status").get_json()["data"]
    dump = json.dumps(data, ensure_ascii=False)
    assert str(ROOT) not in dump, "不得出现项目根绝对路径"
    assert str(ROOT).replace("\\", "\\\\") not in dump
    assert re.search(r"[A-Za-z]:[\\/]", dump) is None, "不得出现盘符绝对路径"
    assert re.search(r"(?<![\w.])/(?:[\w.\-]+/)+[\w.\-]+", dump) is None, "不得出现 POSIX 绝对路径"
    for c in data["checks"]:
        assert c["detail"], "脱敏后 detail 仍须非空（前端要显示）"
        assert "\\" not in c["detail"] and ":/" not in c["detail"]


def test_sanitize_redacts_absolute_paths():
    assert selfcheck._sanitize(f"目录不存在：{ROOT / 'weights'}") == "目录不存在：weights"
    assert selfcheck._sanitize("权重未就绪：D:\\tmp\\run\\vmunet_v2.pth 不存在") == \
        "权重未就绪：vmunet_v2.pth 不存在"
    assert selfcheck._sanitize("权重未就绪：/opt/models/ui_unet.pt 不存在") == \
        "权重未就绪：ui_unet.pt 不存在"
    # 中文标点与相对路径写法原样保留
    assert selfcheck._sanitize("不适用：UI 截图、手机拍摄的文档 / 票据") == \
        "不适用：UI 截图、手机拍摄的文档 / 票据"
    assert selfcheck._sanitize("") == ""


def test_status_kernels_note_is_sanitized_and_still_equals_kernels_api(client, monkeypatch):
    """kernels[].note 含绝对路径时也要脱敏，且 /api/status 与 /api/kernels 仍然等值。"""
    from forensics.kernels import base as KB

    leaked = str(ROOT / "weights" / "ui_unet.pt")
    monkeypatch.setattr(KB._REGISTRY["ui_unet"], "note",
                        lambda self: f"权重未就绪：{leaked} 不存在")

    data = client.get("/api/status").get_json()["data"]
    ui = {k["provider"]: k for k in data["kernels"]}["ui_unet"]
    assert "ui_unet.pt" in ui["note"], "末段名要保留，用户才知道缺哪个文件"
    assert str(ROOT) not in ui["note"]
    assert data["kernels"] == client.get("/api/kernels").get_json()["data"]["kernels"], \
        "两处同源（脱敏在 list_providers 里做），必须仍然等值"
