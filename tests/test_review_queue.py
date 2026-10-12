"""待复核队列（Issue #140 遗留项）——服务层与路由层测试。

覆盖：
    服务层：收录口径（仅 中/高/严重）、去重更新、排序、移除、损坏文件容错
    路由层：GET / POST / DELETE /api/review/queue 的状态码与返回结构

存储隔离：沿用项目惯例，monkeypatch `storage.DEFAULT_UPLOAD_DIR` 到 tmp_path。
"""
from __future__ import annotations

import json

import pytest

from app.app import create_app
from app.services import review_store, storage


@pytest.fixture(autouse=True)
def _isolate_uploads(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", uploads)
    return uploads


@pytest.fixture
def client():
    return create_app().test_client()


def _entry(**kw):
    base = {
        "case_id": "default",
        "filename": "a.jpg",
        "risk_level": "高",
        "score": 70.0,
        "conclusion": "检测到较明显局部可疑区域，建议复核。",
    }
    base.update(kw)
    return base


def _queue_file(uploads):
    return uploads / review_store.QUEUE_NAME


# ============================================================ 服务层

def test_add_accepts_only_review_levels(_isolate_uploads):
    for lv in review_store.REVIEW_LEVELS:
        r = review_store.add_item(_entry(filename=f"{lv}.jpg", risk_level=lv))
        assert r["success"] is True, lv
        assert r["data"]["item"]["risk_level"] == lv


def test_add_rejects_levels_outside_scope(_isolate_uploads):
    for lv in ("低", "轻度", "未知", ""):
        r = review_store.add_item(_entry(filename=f"{lv or 'x'}.jpg", risk_level=lv))
        assert r["success"] is False, lv
        assert "不收进待复核" in r["message"]
    assert review_store.count() == 0


def test_add_requires_filename(_isolate_uploads):
    r = review_store.add_item(_entry(filename="  "))
    assert r["success"] is False
    assert "filename" in r["message"]


def test_add_rejects_non_object(_isolate_uploads):
    assert review_store.add_item("not a dict")["success"] is False


def test_duplicate_updates_in_place_without_new_row(_isolate_uploads):
    first = review_store.add_item(_entry(score=60.0, risk_level="中"))
    assert first["data"]["action"] == "added"
    added_at = first["data"]["item"]["added_at"]

    second = review_store.add_item(_entry(score=88.0, risk_level="高"))
    assert second["data"]["action"] == "updated"

    items = review_store.list_items()["data"]["items"]
    assert len(items) == 1, "同一 (case_id, filename) 不应新增行"
    assert items[0]["score"] == 88.0
    assert items[0]["risk_level"] == "高"
    assert items[0]["added_at"] == added_at, "added_at 应保留首次入库时间"


def test_same_filename_different_case_is_new_item(_isolate_uploads):
    review_store.add_item(_entry(case_id="default", filename="a.jpg"))
    review_store.add_item(_entry(case_id="case02", filename="a.jpg"))
    assert review_store.count() == 2


def test_list_sorted_by_updated_at_desc(_isolate_uploads):
    uploads = _isolate_uploads
    uploads.mkdir(parents=True, exist_ok=True)
    rows = [
        {"id": "old", "filename": "old.jpg", "risk_level": "中", "updated_at": "2026-10-01 10:00:00"},
        {"id": "new", "filename": "new.jpg", "risk_level": "高", "updated_at": "2026-10-12 18:00:00"},
        {"id": "mid", "filename": "mid.jpg", "risk_level": "严重", "updated_at": "2026-10-05 12:00:00"},
    ]
    _queue_file(uploads).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")

    items = review_store.list_items()["data"]["items"]
    assert [x["id"] for x in items] == ["new", "mid", "old"]


def test_remove_item(_isolate_uploads):
    item = review_store.add_item(_entry())["data"]["item"]
    assert review_store.count() == 1

    r = review_store.remove_item(item["id"])
    assert r["success"] is True
    assert r["data"]["removed"] == item["id"]
    assert review_store.count() == 0

    missing = review_store.remove_item(item["id"])
    assert missing["success"] is False
    assert "不在待复核队列" in missing["message"]


def test_remove_requires_id(_isolate_uploads):
    assert review_store.remove_item("")["success"] is False


def test_corrupt_file_returns_empty_and_is_not_silently_cleared(_isolate_uploads):
    uploads = _isolate_uploads
    uploads.mkdir(parents=True, exist_ok=True)
    f = _queue_file(uploads)
    f.write_text("{ this is not json", encoding="utf-8")

    assert review_store.list_items()["data"]["items"] == []
    assert review_store.count() == 0
    assert f.is_file(), "损坏文件应保留，便于人工查看（不静默清空）"
    assert f.read_text(encoding="utf-8").startswith("{ this"), "内容也不应被改写"


def test_non_list_json_returns_empty(_isolate_uploads):
    uploads = _isolate_uploads
    uploads.mkdir(parents=True, exist_ok=True)
    _queue_file(uploads).write_text('{"a": 1}', encoding="utf-8")
    assert review_store.list_items()["data"]["items"] == []


def test_score_non_numeric_becomes_null(_isolate_uploads):
    r = review_store.add_item(_entry(score="not-a-number"))
    assert r["success"] is True
    assert r["data"]["item"]["score"] is None


# ============================================================ 路由层

def test_api_list_empty(client):
    r = client.get("/api/review/queue")
    assert r.status_code == 200
    body = r.get_json()
    assert body["success"] is True
    assert body["data"]["items"] == []
    assert body["data"]["count"] == 0


def test_api_post_returns_201_then_200_on_update(client):
    r1 = client.post("/api/review/queue", json=_entry(score=66.0))
    assert r1.status_code == 201
    assert r1.get_json()["data"]["action"] == "added"

    r2 = client.post("/api/review/queue", json=_entry(score=77.0))
    assert r2.status_code == 200
    assert r2.get_json()["data"]["action"] == "updated"

    items = client.get("/api/review/queue").get_json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["score"] == 77.0


def test_api_post_rejects_out_of_scope_level(client):
    r = client.post("/api/review/queue", json=_entry(risk_level="低"))
    assert r.status_code == 400
    body = r.get_json()
    assert body["success"] is False
    assert "不收进待复核" in body["message"]


def test_api_post_rejects_non_json_object(client):
    r = client.post("/api/review/queue", data="not json",
                    content_type="application/json")
    assert r.status_code == 400
    assert r.get_json()["success"] is False


def test_api_delete(client):
    item = client.post("/api/review/queue", json=_entry()).get_json()["data"]["item"]

    ok = client.delete(f"/api/review/queue/{item['id']}")
    assert ok.status_code == 200
    assert ok.get_json()["data"]["removed"] == item["id"]

    again = client.delete(f"/api/review/queue/{item['id']}")
    assert again.status_code == 404


def test_api_queue_is_persisted_on_server(client, _isolate_uploads):
    """核心诉求：不再依赖浏览器会话 —— 数据落在服务端文件里。"""
    client.post("/api/review/queue", json=_entry(filename="persist.jpg"))
    assert _queue_file(_isolate_uploads).is_file()
    saved = json.loads(_queue_file(_isolate_uploads).read_text(encoding="utf-8"))
    assert saved[0]["filename"] == "persist.jpg"


def test_health_lists_review_endpoints(client):
    api = client.get("/api/health").get_json()["api"]
    joined = "\n".join(api)
    assert "GET  /api/review/queue" in joined
    assert "POST /api/review/queue" in joined
    assert "DELETE /api/review/queue/<item_id>" in joined
