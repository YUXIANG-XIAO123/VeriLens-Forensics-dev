"""操作审计日志（B1）——服务层 + 路由层 + 业务打点覆盖。

锁五件事：
1. 行格式：每行 JSON 恰好 7 个键（ts / event / actor / case_id / filename / result / detail）；
2. 事件闭集：非法 event 丢弃且不写文件；detail 只留标量；
3. 读取：倒序 + limit 夹取 + 坏行跳过 + 文件不存在 → 空列表；
4. 可靠性：目录不可写时 record() 吞异常（审计不得拖垮业务）；
5. 打点覆盖：upload / analyze / review_add / review_record / review_retire / review_remove /
   report_generate 各留一行。

存储隔离：沿用项目惯例，monkeypatch `storage.DEFAULT_UPLOAD_DIR` 到 tmp_path。
"""
from __future__ import annotations

import io
import json

import pytest
from PIL import Image

from app.app import create_app
from app.services import analysis, audit_log, storage

KEYS = {"ts", "event", "actor", "case_id", "filename", "result", "detail"}
SHA = "c" * 64


@pytest.fixture(autouse=True)
def _isolate_uploads(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", uploads)
    return uploads


@pytest.fixture
def client():
    return create_app().test_client()


def _log(uploads):
    return uploads / audit_log.LOG_NAME


def _lines(uploads) -> list[dict]:
    return [json.loads(x) for x in _log(uploads).read_text(encoding="utf-8").splitlines() if x]


def _png_bytes(size=(32, 32)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (30, 160, 90)).save(buf, format="PNG")
    return buf.getvalue()


def _entry(**kw):
    base = {"case_id": "default", "filename": "a.jpg", "risk_level": "高",
            "score": 70.0, "sha256": SHA, "conclusion": "检测到较明显局部可疑区域，建议复核。"}
    base.update(kw)
    return base


# ============================================================ 服务层

def test_record_writes_exactly_seven_keys(_isolate_uploads):
    r = audit_log.record("upload", actor="本机", case_id="default", filename="a.jpg",
                         result="ok", detail={"sha256": "abcdef012345", "size": 123})
    assert r["success"] is True

    rows = _lines(_isolate_uploads)
    assert len(rows) == 1
    assert set(rows[0]) == KEYS, "每行必须恰好 7 个键"
    assert rows[0]["event"] == "upload"
    assert rows[0]["result"] == "ok"
    assert rows[0]["detail"] == {"sha256": "abcdef012345", "size": 123}
    assert rows[0]["ts"].count(":") == 2 and rows[0]["ts"].count("-") == 2


def test_record_rejects_unknown_event(_isolate_uploads):
    r = audit_log.record("drop_database")
    assert r["success"] is False
    assert "未知审计事件" in r["message"]
    assert not _log(_isolate_uploads).exists(), "非法事件不应写文件"


def test_record_detail_keeps_only_scalars(_isolate_uploads):
    audit_log.record("analyze", detail={"score": 70.0, "ok": True, "nested": {"a": 1},
                                        "items": [1, 2]})
    row = _lines(_isolate_uploads)[0]
    assert row["detail"]["score"] == 70.0
    assert row["detail"]["ok"] is True
    assert isinstance(row["detail"]["nested"], str)
    assert isinstance(row["detail"]["items"], str)


def test_actor_from_local_and_remote():
    assert audit_log.actor_from("127.0.0.1") == "本机"
    assert audit_log.actor_from("::1") == "本机"
    assert audit_log.actor_from("") == "本机"
    assert audit_log.actor_from(None) == "本机"
    assert audit_log.actor_from("192.168.1.9") == "192.168.1.9"
    # 反向代理：取 X-Forwarded-For 首段
    assert audit_log.actor_from("10.0.0.1", "203.0.113.7, 10.0.0.1") == "203.0.113.7"
    assert audit_log.actor_from("10.0.0.1", "127.0.0.1") == "本机"


def test_actor_coarse_mode_hides_ip(monkeypatch):
    monkeypatch.setenv("VERILENS_AUDIT_ACTOR", "local")
    assert audit_log.actor_from("203.0.113.7") == "远端"
    assert audit_log.actor_from("127.0.0.1") == "本机"


def test_record_swallows_unwritable_dir(tmp_path, monkeypatch):
    """审计是旁路：目录不可写时只返回 success=False，绝不抛异常。"""
    blocked = tmp_path / "blocked"
    blocked.write_text("占位：让 mkdir 失败", encoding="utf-8")
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", blocked)
    r = audit_log.record("upload", filename="a.jpg", result="ok")
    assert r["success"] is False
    assert r["message"]


def test_record_swallows_oserror(monkeypatch):
    def boom(*a, **kw):
        raise OSError("磁盘满了")

    monkeypatch.setattr(audit_log, "_rotate", boom)
    r = audit_log.record("upload", filename="a.jpg", result="ok")
    assert r["success"] is False


def test_tail_is_newest_first_and_clamps_limit(_isolate_uploads):
    for i in range(5):
        audit_log.record("analyze", case_id="default", filename=f"f{i}.jpg", result="ok",
                         detail={"score": float(i)})
    r = audit_log.tail(limit=3)
    assert r["success"] is True
    assert r["data"]["count"] == 3
    assert [x["detail"]["score"] for x in r["data"]["items"]] == [4.0, 3.0, 2.0]

    assert audit_log.tail(limit=0)["data"]["count"] == 1, "limit 下限夹到 1"
    assert audit_log.tail(limit=-99)["data"]["count"] == 1
    assert audit_log.tail(limit=999)["data"]["count"] == 5, "上限不超过已有条数"
    assert audit_log.tail(limit="oops")["data"]["count"] == 5, "非数字按默认值处理"


def test_tail_skips_broken_lines(_isolate_uploads):
    audit_log.record("upload", filename="a.jpg", result="ok")
    with _log(_isolate_uploads).open("a", encoding="utf-8") as fp:
        fp.write("{ this is not json\n\n")
    audit_log.record("upload", filename="b.jpg", result="ok")

    items = audit_log.tail(limit=10)["data"]["items"]
    assert [x["filename"] for x in items] == ["b.jpg", "a.jpg"]


def test_tail_on_missing_file_returns_empty(_isolate_uploads):
    r = audit_log.tail()
    assert r["success"] is True
    assert r["data"]["items"] == []
    assert r["data"]["count"] == 0


def test_rotate_keeps_single_backup(_isolate_uploads):
    uploads = _isolate_uploads
    uploads.mkdir(parents=True, exist_ok=True)
    path = _log(uploads)
    path.write_text("x" * (audit_log.MAX_BYTES + 10) + "\n", encoding="utf-8")

    audit_log.record("upload", filename="after.jpg", result="ok")
    backup = uploads / audit_log.ROTATED_NAME
    assert backup.is_file(), "超 2MiB 应轮转出 _audit.log.1"
    assert path.stat().st_size < audit_log.MAX_BYTES
    assert _lines(uploads)[-1]["filename"] == "after.jpg"

    # 再超一次：仍只保留一份备份（最新那份溢出内容）
    path.write_text("y" * (audit_log.MAX_BYTES + 10) + "\n", encoding="utf-8")
    audit_log.record("upload", filename="again.jpg", result="ok")
    assert backup.is_file()
    assert backup.read_text(encoding="utf-8").startswith("y" * 10)


# ============================================================ 路由层

def test_api_audit_returns_latest_first(client, _isolate_uploads):
    for i in range(3):
        audit_log.record("upload", case_id="default", filename=f"f{i}.jpg", result="ok")
    r = client.get("/api/audit?limit=2")
    assert r.status_code == 200
    body = r.get_json()
    assert body["success"] is True
    assert body["data"]["count"] == 2
    assert [x["filename"] for x in body["data"]["items"]] == ["f2.jpg", "f1.jpg"]


def test_api_audit_default_and_garbage_limit(client, _isolate_uploads):
    for i in range(3):
        audit_log.record("upload", filename=f"f{i}.jpg", result="ok")
    assert client.get("/api/audit").get_json()["data"]["count"] == 3
    assert client.get("/api/audit?limit=abc").get_json()["data"]["count"] == 3


def test_api_audit_empty_log(client):
    body = client.get("/api/audit").get_json()
    assert body["success"] is True
    assert body["data"] == {"items": [], "count": 0}


def test_health_lists_audit_endpoint(client):
    api = client.get("/api/health").get_json()["api"]
    assert any("/api/audit" in line for line in api)


# ============================================================ 业务打点覆盖

def test_upload_request_leaves_one_row(client, _isolate_uploads):
    r = client.post("/api/upload",
                    data={"file": (io.BytesIO(_png_bytes()), "票据.png")},
                    content_type="multipart/form-data")
    assert r.status_code == 200

    rows = _lines(_isolate_uploads)
    assert len(rows) == 1
    row = rows[0]
    assert set(row) == KEYS
    assert row["event"] == "upload"
    assert row["result"] == "ok"
    assert row["actor"] == "本机"
    assert row["filename"].endswith(".png"), "filename 记的是归档名"
    assert len(row["detail"]["sha256"]) == 12, "只记指纹前 12 位"
    assert row["detail"]["size"] > 0


def test_analyze_request_leaves_one_row(client, _isolate_uploads, monkeypatch):
    def fake_run(image_path, kernel="auto", **kw):
        return {
            "kernel": kernel,
            "kernel_used": "traditional",
            "interpretation": {"status": "normal"},
            "final": {"score": 72.0, "risk_level": "高", "risk_text": "较可能被改动",
                      "status": "ok", "mode": "traditional_fallback", "source": "live",
                      "conclusion": "存在明显改动。", "advice": "建议人工复核。",
                      "params_nondefault": True, "params_used": {"w_deep": 0.9}},
            "traditional": {"provider": "traditional", "status": "ok", "score": 72.0},
            "deep": {},
        }

    monkeypatch.setattr(analysis, "run_analysis", fake_run)
    r = client.post("/api/analyze",
                    data={"file": (io.BytesIO(_png_bytes()), "a.png")},
                    content_type="multipart/form-data")
    assert r.status_code == 200

    row = _lines(_isolate_uploads)[-1]
    assert set(row) == KEYS
    assert row["event"] == "analyze"
    assert row["result"] == "ok"
    assert row["detail"]["score"] == 72.0
    assert row["detail"]["risk_level"] == "高"
    assert row["detail"]["kernel_used"] == "traditional"
    assert row["detail"]["params_nondefault"] is True


def test_review_flow_leaves_expected_rows(client, _isolate_uploads):
    added = client.post("/api/review/queue", json=_entry()).get_json()["data"]["item"]
    client.post(f"/api/review/queue/{added['id']}/review",
                json={"decision": "维持", "note": "复核确认", "reviewer": "张三"})
    # 已复核的条目降档 → stale（保留并标失效）
    client.post("/api/review/queue/sync", json=_entry(risk_level="低", score=5.0))
    client.delete(f"/api/review/queue/{added['id']}")

    rows = _lines(_isolate_uploads)
    assert all(set(r) == KEYS for r in rows)
    assert [r["event"] for r in rows] == ["review_add", "review_record",
                                          "review_retire", "review_remove"]
    assert rows[0]["result"] == "added"
    assert rows[0]["detail"]["risk_level"] == "高"
    assert rows[0]["detail"]["deduped"] == 0
    assert rows[1]["result"] == "维持"
    assert rows[1]["detail"]["reviewer"] == "张三"
    assert rows[2]["result"] == "stale"
    assert rows[2]["detail"]["prev_risk_level"] == "高"
    assert rows[2]["detail"]["score"] == 5.0
    assert rows[3]["result"] == "removed"
    assert rows[3]["detail"]["item_id"] == added["id"]
    assert rows[3]["detail"]["batch"] is False


def test_review_sync_added_is_audited_as_review_add(client, _isolate_uploads):
    client.post("/api/review/queue/sync", json=_entry(risk_level="严重"))
    row = _lines(_isolate_uploads)[-1]
    assert row["event"] == "review_add"
    assert row["result"] == "added"
    assert row["detail"]["risk_level"] == "严重"


def test_report_generate_is_audited(client, _isolate_uploads, monkeypatch):
    from app.services import report_generator as reports

    def fake_generate(payload, image=None):
        return {"success": True, "data": {
            "report_id": "VL-20261231-101010-abcdef12", "path": "outputs/reports/x.pdf",
            "filename": "x.pdf", "size": 1, "sha256": "deadbeef",
            "generated_at": "2026-12-31 10:10:10"}}

    monkeypatch.setattr(reports, "generate_report", fake_generate)
    r = client.post("/api/report/generate",
                    json={"image": {"case_id": "case09", "filename": "a.jpg"},
                          "final": {"score": 70.0}})
    assert r.status_code == 201

    row = _lines(_isolate_uploads)[-1]
    assert row["event"] == "report_generate"
    assert row["result"] == "ok"
    assert row["case_id"] == "case09"
    assert row["filename"] == "a.jpg"
    assert row["detail"]["report_id"] == "VL-20261231-101010-abcdef12"


def test_report_generate_failure_is_audited(client, _isolate_uploads, monkeypatch):
    from app.services import report_generator as reports

    def fake_generate(payload, image=None):
        return {"success": False, "message": "生成失败：占位"}

    monkeypatch.setattr(reports, "generate_report", fake_generate)
    r = client.post("/api/report/generate", json={"final": {"score": 70.0}})
    assert r.status_code == 500

    row = _lines(_isolate_uploads)[-1]
    assert row["event"] == "report_generate"
    assert row["result"] == "fail"
