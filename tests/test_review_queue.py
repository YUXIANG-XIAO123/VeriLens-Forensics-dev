"""待复核队列（Issue #140 遗留项）——服务层与路由层测试。

覆盖：
    服务层：收录口径（仅 中/高/严重）、去重更新、排序、移除、损坏文件容错
    路由层：GET / POST / DELETE /api/review/queue 的状态码与返回结构

存储隔离：沿用项目惯例，monkeypatch `storage.DEFAULT_UPLOAD_DIR` 到 tmp_path。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.app import create_app
from app.services import review_store, storage

ROOT = Path(__file__).resolve().parents[1]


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


# ============================================================ 去重键 (case_id, sha256)（F05）
SHA_A = "a" * 64
SHA_B = "b" * 64


def test_item_id_without_sha_matches_legacy_formula():
    """无指纹分支的 id 公式必须与旧实现逐字一致 —— 否则既有条目 id 会变。"""
    import hashlib

    legacy = hashlib.sha1("default\x00a.jpg".encode("utf-8")).hexdigest()[:12]
    assert review_store._item_id("default", "a.jpg") == legacy
    assert review_store._item_id("default", "a.jpg", None) == legacy
    assert review_store._item_id("default", "a.jpg", "") == legacy


def test_item_id_with_sha_ignores_filename_but_not_case():
    import hashlib

    expected = hashlib.sha1(f"default\x00{SHA_A}".encode("utf-8")).hexdigest()[:12]
    assert review_store._item_id("default", "a.jpg", SHA_A) == expected
    # 同一张图换了归档名 → 仍然同一条
    assert review_store._item_id("default", "renamed.jpg", SHA_A) == expected
    # 但不同案例仍是两条
    assert review_store._item_id("case02", "a.jpg", SHA_A) != expected


def test_same_sha_different_filename_merges_into_one_row(_isolate_uploads):
    first = review_store.add_item(_entry(filename="a_20261231.jpg", sha256=SHA_A))
    assert first["data"]["action"] == "added"

    second = review_store.add_item(_entry(filename="renamed.jpg", sha256=SHA_A, score=80.0))
    assert second["data"]["action"] == "updated"
    assert second["data"]["deduped"] == 0

    items = review_store.list_items()["data"]["items"]
    assert len(items) == 1, "同一张图（同指纹）换了归档名不应多出一条"
    assert items[0]["filename"] == "renamed.jpg"
    assert items[0]["score"] == 80.0
    assert items[0]["added_at"] == first["data"]["item"]["added_at"]


def test_resubmit_same_sha_keeps_single_row(_isolate_uploads):
    for _ in range(3):
        review_store.add_item(_entry(sha256=SHA_A))
    assert review_store.count() == 1


def test_same_sha_different_case_is_new_item(_isolate_uploads):
    review_store.add_item(_entry(case_id="default", sha256=SHA_A))
    review_store.add_item(_entry(case_id="case02", sha256=SHA_A))
    assert review_store.count() == 2, "去重键含 case_id，不能只按指纹全局合并"


def test_same_filename_different_sha_is_new_item(_isolate_uploads):
    """不同图片（指纹不同）即使归档名相同也不算同一条。"""
    review_store.add_item(_entry(filename="a.jpg", sha256=SHA_A))
    review_store.add_item(_entry(filename="a.jpg", sha256=SHA_B))
    assert review_store.count() == 2


def test_legacy_item_without_sha_is_matched_by_sha(_isolate_uploads):
    """历史条目（JSON 里没有 sha256）带上指纹后仍命中，不会多出一条，id 规范化。"""
    uploads = _isolate_uploads
    uploads.mkdir(parents=True, exist_ok=True)
    rows = [{
        "id": review_store._item_id("default", "a.jpg"), "case_id": "default", "filename": "a.jpg",
        "risk_level": "中", "score": 50.0,
        "added_at": "2026-12-01 10:00:00", "updated_at": "2026-12-01 10:00:00",
    }]
    _queue_file(uploads).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")

    r = review_store.add_item(_entry(sha256=SHA_A, score=88.0))
    assert r["data"]["action"] == "updated"

    items = review_store.list_items()["data"]["items"]
    assert len(items) == 1
    assert items[0]["id"] == review_store._item_id("default", "a.jpg", SHA_A)
    assert items[0]["sha256"] == SHA_A
    assert items[0]["added_at"] == "2026-12-01 10:00:00", "首次入库时间应沿用"
    assert items[0]["score"] == 88.0


def test_duplicate_rows_are_merged_and_deduped_is_counted(_isolate_uploads):
    """历史遗留的重复条目（同指纹 / 老条目）在下次入队时合并，deduped 给出合并条数。"""
    uploads = _isolate_uploads
    uploads.mkdir(parents=True, exist_ok=True)
    rows = [
        {"id": review_store._item_id("default", "a.jpg"), "case_id": "default", "filename": "a.jpg",
         "risk_level": "中", "added_at": "2026-12-01 10:00:00", "updated_at": "2026-12-01 10:00:00"},
        {"id": review_store._item_id("default", "a.jpg", SHA_A), "case_id": "default", "filename": "a.jpg",
         "sha256": SHA_A, "risk_level": "高",
         "added_at": "2026-12-02 10:00:00", "updated_at": "2026-12-02 10:00:00"},
        {"id": review_store._item_id("default", "a.jpg", SHA_A), "case_id": "default", "filename": "b.jpg",
         "sha256": SHA_A, "risk_level": "中",
         "added_at": "2026-12-03 10:00:00", "updated_at": "2026-12-03 10:00:00"},
    ]
    _queue_file(uploads).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")

    r = review_store.add_item(_entry(sha256=SHA_A, score=91.0))
    assert r["data"]["action"] == "updated"
    assert r["data"]["deduped"] == 2, "3 条命中保留 1 条 → 合并掉 2 条"

    items = review_store.list_items()["data"]["items"]
    assert len(items) == 1
    assert items[0]["score"] == 91.0
    assert items[0]["added_at"] == "2026-12-01 10:00:00"


def test_review_record_survives_reanalysis(_isolate_uploads):
    """同一张图再分析（原地更新）不得把人工复核记录冲掉（留痕优先）。"""
    item = review_store.add_item(_entry(sha256=SHA_A))["data"]["item"]
    review_store.record_review(item["id"], "推翻", note="边缘是压缩噪声", reviewer="张三")

    again = review_store.add_item(_entry(sha256=SHA_A, score=95.0))
    assert again["data"]["action"] == "updated"

    items = review_store.list_items()["data"]["items"]
    assert len(items) == 1
    assert items[0]["review"]["decision"] == "推翻"
    assert items[0]["score"] == 95.0
    assert "stale" not in items[0], "新条目不应带失效标记"


# ============================================================ 降档处理（retire_item / sync_item）


def test_retire_removes_unreviewed_item(_isolate_uploads):
    item = review_store.add_item(_entry(sha256=SHA_A))["data"]["item"]
    r = review_store.retire_item("default", item["filename"], SHA_A, risk_level="低", score=8.0)
    assert r["success"] is True
    assert r["data"]["action"] == "retired"
    assert r["data"]["removed"] == item["id"]
    assert r["data"]["prev_risk_level"] == "高"
    assert review_store.count() == 0


def test_retire_marks_stale_when_reviewed(_isolate_uploads):
    item = review_store.add_item(_entry(sha256=SHA_A))["data"]["item"]
    review_store.record_review(item["id"], "维持", note="确实被改过", reviewer="复核员")

    r = review_store.retire_item("default", item["filename"], SHA_A, risk_level="低", score=8.0)
    assert r["data"]["action"] == "stale"
    assert r["data"]["removed"] is None

    items = review_store.list_items()["data"]["items"]
    assert len(items) == 1, "已人工复核的条目不得被删（留痕优先）"
    row = items[0]
    assert row["stale"] is True
    assert row["stale_risk_level"] == "低"
    assert row["stale_score"] == 8.0
    assert row["stale_at"]
    assert row["review"]["decision"] == "维持", "人工复核记录必须保留"
    assert row["risk_level"] == "高", "原档位保留，供与最新结论对照"


def test_retire_unknown_item_is_noop(_isolate_uploads):
    r = review_store.retire_item("default", "never-seen.jpg", SHA_B, risk_level="低", score=1.0)
    assert r["success"] is True
    assert r["data"]["action"] == "noop"
    assert review_store.count() == 0


def test_retire_requires_filename(_isolate_uploads):
    r = review_store.retire_item("default", "   ", SHA_A, risk_level="低")
    assert r["success"] is False
    assert "filename" in r["message"]


def test_retire_without_sha_falls_back_to_filename(_isolate_uploads):
    """无指纹的老条目也能被降档移除（退回 (case_id, filename)）。"""
    review_store.add_item(_entry())
    r = review_store.retire_item("default", "a.jpg", None, risk_level="低", score=5.0)
    assert r["data"]["action"] == "retired"
    assert review_store.count() == 0


def test_sync_adds_when_level_in_scope(_isolate_uploads):
    r = review_store.sync_item(_entry(sha256=SHA_A, risk_level="严重"))
    assert r["success"] is True
    assert r["data"]["action"] == "added"


def test_sync_updates_same_image(_isolate_uploads):
    review_store.sync_item(_entry(sha256=SHA_A, risk_level="中", score=50.0))
    r = review_store.sync_item(_entry(sha256=SHA_A, risk_level="高", score=72.0, filename="renamed.jpg"))
    assert r["data"]["action"] == "updated"
    assert review_store.count() == 1
    assert review_store.list_items()["data"]["items"][0]["score"] == 72.0


def test_sync_downgrade_retires_unreviewed(_isolate_uploads):
    review_store.sync_item(_entry(sha256=SHA_A, risk_level="高", score=70.0))
    r = review_store.sync_item(_entry(sha256=SHA_A, risk_level="低", score=9.0))
    assert r["data"]["action"] == "retired"
    assert review_store.count() == 0


def test_sync_downgrade_keeps_reviewed_item_as_stale(_isolate_uploads):
    item = review_store.sync_item(_entry(sha256=SHA_A, risk_level="高"))["data"]["item"]
    review_store.record_review(item["id"], "维持")
    r = review_store.sync_item(_entry(sha256=SHA_A, risk_level="低", score=11.0))
    assert r["data"]["action"] == "stale"
    assert review_store.count() == 1


def test_sync_downgrade_of_unknown_image_is_noop(_isolate_uploads):
    r = review_store.sync_item(_entry(sha256=SHA_B, risk_level="低", score=2.0))
    assert r["success"] is True
    assert r["data"]["action"] == "noop"


def test_sync_rejects_non_object():
    r = review_store.sync_item("not a dict")
    assert r["success"] is False


def test_sync_with_downgrade_requires_filename(_isolate_uploads):
    r = review_store.sync_item({"case_id": "default", "risk_level": "低"})
    assert r["success"] is False
    assert "filename" in r["message"]


# ============================================================ 路由层：/sync


def test_api_sync_added_then_updated(client):
    r1 = client.post("/api/review/queue/sync", json=_entry(risk_level="高", sha256=SHA_A))
    assert r1.status_code == 200
    assert r1.get_json()["data"]["action"] == "added"

    r2 = client.post("/api/review/queue/sync",
                     json=_entry(risk_level="严重", sha256=SHA_A, score=90.0))
    assert r2.status_code == 200
    assert r2.get_json()["data"]["action"] == "updated"

    items = client.get("/api/review/queue").get_json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["risk_level"] == "严重"


def test_api_sync_retired_then_stale(client):
    client.post("/api/review/queue/sync", json=_entry(risk_level="高", sha256=SHA_A))
    r = client.post("/api/review/queue/sync", json=_entry(risk_level="低", sha256=SHA_A, score=6.0))
    assert r.status_code == 200
    assert r.get_json()["data"]["action"] == "retired"
    assert client.get("/api/review/queue").get_json()["data"]["count"] == 0

    item = client.post("/api/review/queue",
                       json=_entry(risk_level="高", sha256=SHA_B)).get_json()["data"]["item"]
    client.post(f"/api/review/queue/{item['id']}/review",
                json={"decision": "维持", "note": "复核确认"})
    r2 = client.post("/api/review/queue/sync", json=_entry(risk_level="低", sha256=SHA_B, score=7.0))
    assert r2.status_code == 200
    assert r2.get_json()["data"]["action"] == "stale"
    assert client.get("/api/review/queue").get_json()["data"]["count"] == 1


def test_api_sync_rejects_non_json_object(client):
    r = client.post("/api/review/queue/sync", data="not json",
                    content_type="application/json")
    assert r.status_code == 400
    assert r.get_json()["success"] is False


def test_api_sync_missing_filename_is_400(client):
    r = client.post("/api/review/queue/sync", json={"case_id": "default", "risk_level": "低"})
    assert r.status_code == 400
    assert "filename" in r.get_json()["message"]


def test_health_lists_sync_endpoint(client):
    api = client.get("/api/health").get_json()["api"]
    assert any("/api/review/queue/sync" in line for line in api)


# ============================================================ 并发写（2026-12-31）
# 队列是一个 JSON 文件的「读-改-写」：并发写必须串行（进程内 RLock）+ 遇到外部占用要短暂重试
# （Windows os.replace 的 PermissionError / WinError 32）。此前实测：并发 DELETE 一条 200 一条 500。


def test_concurrent_adds_all_land_without_loss(_isolate_uploads):
    """多线程并发入队 → 一条不丢、id 不重复、文件仍是合法 JSON。"""
    import threading

    n = 24
    errors = []

    def worker(i):
        try:
            r = review_store.add_item(_entry(filename=f"c{i}.jpg", sha256=f"{i:064x}"))
            assert r["success"] is True, r
        except Exception as exc:  # noqa: BLE001 —— 收集起来由断言判定
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"并发入队不应抛异常：{errors}"
    assert review_store.count() == n, "并发入队不能丢条目（丢更新）"
    items = review_store.list_items()["data"]["items"]
    assert len({x["id"] for x in items}) == n


def test_concurrent_add_and_remove_keeps_queue_consistent(_isolate_uploads):
    """并发 add / remove 混跑 → 无异常、无残留、条数自洽。"""
    import threading

    ids = []
    for i in range(12):
        ids.append(review_store.add_item(
            _entry(filename=f"b{i}.jpg", sha256=f"{i + 100:064x}"))["data"]["item"]["id"])

    errors = []

    def remover(item_id):
        try:
            r = review_store.remove_item(item_id)
            assert r["success"] is True, r
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def adder(i):
        try:
            r = review_store.add_item(_entry(filename=f"k{i}.jpg", sha256=f"{i + 200:064x}"))
            assert r["success"] is True, r
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=remover, args=(x,)) for x in ids]
    threads += [threading.Thread(target=adder, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"并发读写不应抛异常：{errors}"
    items = review_store.list_items()["data"]["items"]
    assert len(items) == 12, "12 删 + 12 增 → 净剩 12 条"
    assert all(x["filename"].startswith("k") for x in items), "被删的 b* 不应残留，新增的 k* 都该在"


def test_concurrent_http_writes_never_500(_isolate_uploads):
    """并发 HTTP 写（POST 与 DELETE 并行）不再出现 500 —— 这是 Windows 上撞 os.replace 的老问题。"""
    import threading

    app = create_app()
    ids = []
    for i in range(6):
        r = app.test_client().post("/api/review/queue",
                                   json=_entry(filename=f"h{i}.jpg", sha256=f"{i + 300:064x}"))
        assert r.status_code == 201
        ids.append(r.get_json()["data"]["item"]["id"])

    codes = []
    guard = threading.Lock()

    def post_add(i):
        client = create_app().test_client()
        r = client.post("/api/review/queue",
                        json=_entry(filename=f"p{i}.jpg", sha256=f"{i + 400:064x}"))
        with guard:
            codes.append(r.status_code)

    def delete_one(item_id):
        client = create_app().test_client()
        r = client.delete(f"/api/review/queue/{item_id}")
        with guard:
            codes.append(r.status_code)

    threads = [threading.Thread(target=post_add, args=(i,)) for i in range(6)]
    threads += [threading.Thread(target=delete_one, args=(x,)) for x in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert 500 not in codes, f"并发写下不应有 500：{codes}"
    assert all(c in (200, 201) for c in codes), codes
    assert review_store.count() == 6, "6 删 + 6 增 → 净剩 6 条"


def test_write_queue_retries_after_permission_error(_isolate_uploads, monkeypatch):
    """os.replace 撞 PermissionError（WinError 32）→ 短暂退避重试；前两次失败、第三次成功。"""
    from pathlib import Path

    calls = {"n": 0}
    real_replace = Path.replace

    def flaky_replace(self, target):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(13, "另一个程序正在使用此文件，进程无法访问")
        return real_replace(self, target)

    # 用 context() 只撤自己这段补丁：monkeypatch.undo() 会把隔离夹具的
    # storage.DEFAULT_UPLOAD_DIR 补丁一并撤掉，于是读到了真实 uploads/（不是本测试要验的东西）
    with monkeypatch.context() as m:
        m.setattr(Path, "replace", flaky_replace)
        r = review_store.add_item(_entry(filename="retry.jpg", sha256="f" * 64))
    assert r["success"] is True
    assert calls["n"] == 3, "应重试到第三次才成功"
    assert review_store.count() == 1, "重试成功后条目要真的落盘"


def test_write_queue_gives_up_after_retries(_isolate_uploads, monkeypatch):
    """重试仍失败 → 把异常抛出去（写失败绝不能装作成功）。"""
    from pathlib import Path

    def always_fail(self, target):
        raise PermissionError(13, "文件一直被占用")

    with monkeypatch.context() as m:
        m.setattr(Path, "replace", always_fail)
        with pytest.raises(PermissionError):
            review_store.add_item(_entry(filename="nope.jpg", sha256="9" * 64))
    assert review_store.count() == 0


def test_read_queue_retries_after_permission_error(_isolate_uploads, monkeypatch):
    """读时撞 PermissionError 要退避重读 —— 不能把「读不到」当成「空队列」把原内容覆盖掉。"""
    from pathlib import Path

    review_store.add_item(_entry(filename="keep.jpg", sha256="d" * 64))
    calls = {"n": 0}
    real_read = Path.read_text

    def flaky_read(self, *args, **kwargs):
        if self.name == review_store.QUEUE_NAME:
            calls["n"] += 1
            if calls["n"] <= 2:
                raise PermissionError(13, "另一个程序正在使用此文件")
        return real_read(self, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", flaky_read)
        r = review_store.add_item(_entry(filename="second.jpg", sha256="e" * 64))
    assert r["success"] is True
    assert review_store.count() == 2, "读重试成功后应在新旧两条之上追加，而不是把旧的覆盖掉"


# ============================================================ 跨进程文件锁（2026-12-31）
# 线上是 gunicorn 多 worker（多个独立进程）：threading.RLock 只管单进程，跨进程仍会
# 「A 读旧 → B 读旧 → A 写 → B 覆盖」。这层靠 <队列文件>.lock 上的 flock / msvcrt 锁。
# 多进程测试用子进程（subprocess）而不是 multiprocessing：Windows 上 multiprocessing 的
# spawn 语义要求被测函数可被重新 import，测试模块不在包里时很容易踩坑。

_CHILD_ADD = """
import sys
from app.services import review_store

up, tag, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
for i in range(n):
    entry = {"case_id": "conc", "filename": "%s-%02d.jpg" % (tag, i), "risk_level": "高",
             "score": 60.0, "sha256": ("%s%03d" % (tag, i)).ljust(64, "0")}
    r = review_store.add_item(entry, upload_dir=up)
    if not r.get("success"):
        raise SystemExit("add failed: %r" % (r,))
sys.stdout.write("ok")
"""

_CHILD_HOLD = """
import sys, time
from app.services import review_store

with review_store._file_lock(review_store._lock_path(sys.argv[1])):
    sys.stdout.write("locked\\n")
    sys.stdout.flush()
    time.sleep(1.5)
"""

_CHILD_WAIT = """
import sys, time
from app.services import review_store

t0 = time.time()
with review_store._file_lock(review_store._lock_path(sys.argv[1])):
    sys.stdout.write("%.3f" % (time.time() - t0))
"""


def test_lock_file_sits_next_to_queue(_isolate_uploads):
    review_store.add_item(_entry(filename="lockfile.jpg", sha256="8" * 64))
    lock = _isolate_uploads / (review_store.QUEUE_NAME + ".lock")
    assert lock.is_file(), "跨进程锁文件应建在队列同目录（uploads/ 已在 .gitignore 内）"


def test_two_processes_adding_concurrently_do_not_lose_rows(tmp_path):
    """两个独立进程各入 20 条 → 合计 40 条、id 全不同（丢更新就凑不齐 40）。"""
    up = str(tmp_path / "uploads")
    procs = [subprocess.Popen([sys.executable, "-c", _CHILD_ADD, up, tag, "20"], cwd=str(ROOT),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for tag in ("a", "b")]
    outs = [p.communicate(timeout=180) for p in procs]
    for p, (out, err) in zip(procs, outs):
        assert p.returncode == 0, f"子进程失败：{err[-800:]}"
        assert out.strip() == "ok", out

    data = review_store.list_items(up)["data"]
    assert data["count"] == 40, "两个进程各 20 条 → 40 条，不能互相覆盖"
    ids = {x["id"] for x in data["items"]}
    assert len(ids) == 40
    names = sorted(x["filename"] for x in data["items"])
    assert names[0] == "a-00.jpg" and names[-1] == "b-19.jpg"


def test_file_lock_serializes_two_processes(tmp_path):
    """A 进程握着锁时，B 进程要等它放行（等不到就说明文件锁没生效）。"""
    up = str(tmp_path / "uploads")
    holder = subprocess.Popen([sys.executable, "-c", _CHILD_HOLD, up], cwd=str(ROOT),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "locked", "持锁子进程没起来"
        t0 = time.time()
        waiter = subprocess.run([sys.executable, "-c", _CHILD_WAIT, up], cwd=str(ROOT),
                                capture_output=True, text=True, timeout=120)
        total = time.time() - t0
    finally:
        holder.wait(timeout=60)

    assert waiter.returncode == 0, waiter.stderr[-800:]
    waited = float(waiter.stdout.strip())
    assert waited >= 0.4, f"第二个进程应被锁挡住（实测只等了 {waited:.3f}s，总耗时 {total:.3f}s）"


def test_queue_ops_are_reentrant_within_one_thread(tmp_path):
    """sync_item → add_item 会嵌套：同一线程不能自己把自己锁死（文件锁按 fd 算，重入必须短路）。"""
    up = tmp_path / "uploads"
    r = review_store.sync_item(_entry(filename="reentrant.jpg", sha256="7" * 64,
                                      risk_level="高"), upload_dir=up)
    assert r["success"] is True and r["data"]["action"] == "added"
    r2 = review_store.sync_item(_entry(filename="reentrant.jpg", sha256="7" * 64,
                                       risk_level="低", score=3.0), upload_dir=up)
    assert r2["success"] is True and r2["data"]["action"] == "retired"
    assert review_store.count(up) == 0


def test_file_lock_open_retries_on_transient_permission_error(tmp_path, monkeypatch):
    """Windows 并发创建同名锁文件会瞬时 PermissionError（实测 200 次撞 1 次）。

    那时如果直接「降级成只有进程内锁」，恰好是「两个进程都在第一批写」的窗口 ——
    就是丢更新的现场。所以打开锁文件本身要退避重试，不能一次失败就降级。
    """
    import builtins

    up = tmp_path / "uploads"
    up.mkdir(parents=True, exist_ok=True)
    lock = review_store._lock_path(str(up))
    real_open = builtins.open
    calls = {"n": 0}

    def flaky_open(file, *args, **kwargs):
        if str(file).endswith(".lock"):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise PermissionError(13, "另一个程序正在使用此文件")
        return real_open(file, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(builtins, "open", flaky_open)
        with review_store._file_lock(lock):
            pass

    assert calls["n"] == 3, "前两次打开失败应重试到第三次才成功"
    assert lock.is_file()
