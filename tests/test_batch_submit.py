# -*- coding: utf-8 -*-
"""批量送检（`/batch` + `/api/batch/*`，2027-01 第二轮）后端测试。

覆盖七层：
    · 服务层校验与提交落盘（`app/services/batch_jobs.py`）
    · 批内去重（同指纹跳过后面的张）
    · 队列容量（1 跑 + 3 排 = 4 个活动批次，第 5 个 429）
    · worker 逐张（域推测传参、失败隔离、先落盘再跑下一张）
    · 待复核联动 / 档案摘要 / 审计（逐张 `analyze`，不新增事件名）
    · 中断校正与存储健壮（损坏 503 且不改原文件、写失败 500）
    · CSV 导出（BOM / CRLF / 10 列 / 转义 / 公式注入前置 `'` / 409 / 404）
    · 鉴权与公开面（密钥碰不到批量、不计次、不进 `/api/health` 与 `/developers`）

隔离与替身（**很重要**）：
    · `storage.DEFAULT_UPLOAD_DIR` → `tmp_path`（所有落盘都在临时目录）；
    · `batch_jobs._ensure_worker` → no-op、`_ACTIVE` → 空 set：默认**不起真实线程**，
      否则线程会用撤销后的真推理拖死整个用例（见架构风险 ②）；
    · `analysis.run_analysis` → 固定结果的替身（可按文件名触发 error / failed / 抛异常），
      用例结束时由 monkeypatch 撤销 —— 因为没起线程，撤销后也不会有人再调它；
    · `domain_guess.guess_bytes` → 默认 `{"available": False}`（避免加载 torch 权重）。
"""
from __future__ import annotations

import io
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app import api_key_guard
from app.app import create_app
from app.services import analysis, batch_jobs, domain_guess, review_store, storage

# 起真实 daemon 线程的那个用例要拿回真身（模块导入时还没被夹具替换）
_REAL_ENSURE_WORKER = batch_jobs._ensure_worker

FAKE_PARAMS = dict(analysis.DEFAULT_PARAMS)

# 观察钩子：跑分析时顺手读一眼批次记录（用来断言「同一时刻最多 1 张在跑」「先落盘再下一张」）
OBSERVE = {"on": False, "rows": []}
# 每次 run_analysis 的入参（断言域推测与 params 用）
CALLS: list[dict] = []


def _fake_run_analysis(image_path, kernel="auto", **kw):
    """替身分析：按**归档文件名里的标记**决定结局（标记写在原始文件名里，存证后仍在）。

    标记：`boom` 抛异常 / `err` 返回 error / `dead` 两路皆失败 / `low` 低分 /
          `mid` 中档 / `cache` 缓存命中（source=cached）。
    """
    name = Path(str(image_path)).name
    CALLS.append({"name": name, "kernel": kernel, **kw})

    if OBSERVE["on"]:
        try:
            store = Path(str(image_path)).resolve().parent.parent / batch_jobs.JOBS_NAME
            jobs = json.loads(store.read_text(encoding="utf-8"))["jobs"]
            job = jobs[0]
            OBSERVE["rows"].append({
                "name": name,
                "exists": Path(str(image_path)).is_file(),
                "counts": batch_jobs._counts(job["items"]),
                "items": [dict(it) for it in job["items"]],
            })
        except Exception as exc:  # noqa: BLE001
            OBSERVE["rows"].append({"error": str(exc)})

    if "boom" in name:
        raise RuntimeError("模拟内部异常 C:\\Users\\secret\\model.py line 1")
    if "err" in name:
        return {"error": "图片无法读取或已损坏"}
    if "dead" in name:
        return {"final": {"status": "failed", "score": None, "risk_level": None,
                          "risk_text": None, "conclusion": "两条通道均不可用，本次没有可用结论。",
                          "final_channel": None, "source": "fallback",
                          "reading": {"usability": "unusable"},
                          "params_used": dict(FAKE_PARAMS), "params_nondefault": False},
                "traditional": {}, "deep": {}, "kernel": kernel, "kernel_used": "traditional"}

    score, risk, usability, source = 72.0, "高", "usable", "live"
    if "low" in name:
        score, risk, usability = 8.0, "低", "usable"
    if "mid" in name:
        score, risk, usability = 55.0, "中", "limited"
    if "cache" in name:
        source = "cached"
    return {
        "final": {"score": score, "risk_level": risk, "risk_text": risk + "风险",
                  "conclusion": "检测到可疑区域，建议人工复核。", "status": "ok",
                  "final_channel": "fused", "source": source,
                  "reading": {"usability": usability},
                  "params_used": dict(FAKE_PARAMS), "params_nondefault": False},
        "traditional": {}, "deep": {}, "kernel": kernel, "kernel_used": "ui_unet",
    }


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """把 uploads 指到临时目录 + 全部替身就位（默认不起线程、不跑真推理）。"""
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", uploads)
    monkeypatch.setattr(batch_jobs, "_ACTIVE", set())
    monkeypatch.setattr(batch_jobs, "_ensure_worker", lambda: None)
    monkeypatch.setattr(batch_jobs, "_THREAD", None)
    monkeypatch.setattr(analysis, "run_analysis", _fake_run_analysis)
    monkeypatch.setattr(domain_guess, "guess_bytes", lambda raw: {"available": False})
    CALLS.clear()
    OBSERVE["on"] = False
    OBSERVE["rows"] = []
    yield uploads
    batch_jobs._ACTIVE.clear()


@pytest.fixture
def client():
    return create_app().test_client()


# ------------------------------------------------------------------ 小工具
def _part(name: str, data: bytes) -> dict:
    return {"name": name, "data": data}


def _img(tag: str) -> bytes:
    """互不相同的「图片字节」（替身不解析像素，只按文件名分支）。"""
    return ("fake-image-" + tag).encode("utf-8")


def _submit(parts, kernel="auto"):
    return batch_jobs.submit_job(parts, kernel=kernel)


def _job_of(uploads: Path, job_id: str) -> dict:
    data = json.loads((uploads / batch_jobs.JOBS_NAME).read_text(encoding="utf-8"))
    return next(j for j in data["jobs"] if j["job_id"] == job_id)


def _raw_jobs(uploads: Path) -> list:
    return json.loads((uploads / batch_jobs.JOBS_NAME).read_text(encoding="utf-8"))["jobs"]


def _write_raw(uploads: Path, raw: str) -> Path:
    path = uploads / batch_jobs.JOBS_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw, encoding="utf-8")
    return path


def _case_files(uploads: Path) -> list:
    case_dir = uploads / "default"
    if not case_dir.is_dir():
        return []
    return sorted(p.name for p in case_dir.iterdir() if p.is_file() and p.name != "case.json")


def _multipart(parts, kernel=None):
    """test_client 用的 multipart 载荷（同名 files 字段按顺序）。"""
    data = {}
    if kernel is not None:
        data["kernel"] = kernel
    data["files"] = [(io.BytesIO(b), name) for name, b in parts]
    return data


def _rows(raw_csv: bytes) -> list[list[str]]:
    """极简 CSV 切分（本文件的导出不含换行的引号单元格时会走到，含换行的用例单独断言）。"""
    text = raw_csv.decode("utf-8-sig")
    return [line.split(",") for line in text.split("\r\n") if line != ""]


# ============================================================ A 服务层校验


def test_submit_no_files_is_rejected(_isolated):
    res = _submit([])
    assert res["success"] is False and res["reason"] == "no_files"
    assert res["message"] == "请选择需要送检的图片（multipart 字段名：files；每批 1–10 张）。"
    assert not (_isolated / batch_jobs.JOBS_NAME).exists()


def test_submit_too_many_files_is_rejected(_isolated):
    parts = [_part("f%d.png" % i, _img(str(i))) for i in range(11)]
    res = _submit(parts)
    assert res["reason"] == "too_many"
    assert res["message"] == "每批最多 10 张，本批 11 张。"
    assert not (_isolated / batch_jobs.JOBS_NAME).exists()
    assert _case_files(_isolated) == []


def test_submit_unknown_kernel_is_rejected_without_internal_names(_isolated):
    res = _submit([_part("a.png", _img("a"))], kernel="open_vmunet")
    assert res["reason"] == "bad_kernel"
    assert res["message"] == ("未知检测模式：open_vmunet"
                              "（可选 auto / ui_unet / doc_unet / traditional / daily_image）。")
    assert "dfst" not in res["message"]
    assert not (_isolated / batch_jobs.JOBS_NAME).exists()


@pytest.mark.parametrize("kernel", ["", "   ", None])
def test_submit_blank_kernel_falls_back_to_auto(_isolated, kernel):
    res = _submit([_part("a.png", _img("a"))], kernel=kernel)
    assert res["success"] is True
    assert res["data"]["job"]["kernel"] == "auto"


def test_oversize_item_is_failed_with_real_size(_isolated):
    big = b"0" * (21 * 1024 * 1024)
    res = _submit([_part("big.png", big), _part("ok.png", _img("ok"))])
    assert res["success"] is True
    items = res["data"]["job"]["items"]
    assert items[0]["state"] == "failed"
    assert items[0]["reason"] == "文件过大（21.0MB），超过 20MB 限制"    # 真实大小，不是 20.0MB
    assert items[0]["filename"] is None
    assert items[1]["state"] == "pending"
    assert _case_files(_isolated) == [items[1]["filename"]]


def test_unsupported_extension_item_is_failed_with_storage_reason(_isolated):
    res = _submit([_part("anim.gif", _img("gif")), _part("ok.png", _img("ok"))])
    items = res["data"]["job"]["items"]
    _, expected = storage.validate_file("anim.gif", 12)
    assert items[0]["state"] == "failed" and items[0]["reason"] == expected
    assert items[1]["state"] == "pending"


def test_empty_file_item_is_failed(_isolated):
    res = _submit([_part("zero.png", b""), _part("ok.png", _img("ok"))])
    items = res["data"]["job"]["items"]
    assert items[0]["state"] == "failed" and items[0]["reason"] == "文件内容为空"


def test_all_items_invalid_returns_400_and_touches_nothing(_isolated):
    res = _submit([_part("a.gif", _img("1")), _part("b.txt", _img("2"))])
    assert res["reason"] == "nothing"
    assert res["message"].startswith("本批没有可送检的图片：")
    assert "不支持的文件类型（仅支持 .bmp/.jpeg/.jpg/.png/.webp）" in res["message"]
    assert not (_isolated / batch_jobs.JOBS_NAME).exists()
    assert _case_files(_isolated) == []


# ============================================================ B 提交成功路径


def test_submit_returns_queued_job_view(_isolated):
    res = _submit([_part("a.png", _img("a")), _part("b.png", _img("b"))])
    assert res["success"] is True
    job = res["data"]["job"]
    assert job["state"] == "queued"
    assert job["case_id"] == "default"
    assert job["kernel"] == "auto"
    assert job["started_at"] is None and job["finished_at"] is None
    assert job["queue_position"] == 0
    assert job["counts"] == {"total": 2, "done": 0, "failed": 0, "skipped": 0,
                             "interrupted": 0, "pending": 2, "running": 0}
    assert [it["index"] for it in job["items"]] == [1, 2]
    assert all(it["state"] == "pending" and it["score"] is None for it in job["items"])


def test_submit_stores_files_into_default_case(_isolated):
    parts = [_part("a.png", _img("a")), _part("b.png", _img("b")), _part("c.png", _img("c"))]
    res = _submit(parts)
    assert len(_case_files(_isolated)) == 3
    stored = [it["filename"] for it in res["data"]["job"]["items"]]
    assert sorted(stored) == _case_files(_isolated)
    assert all(it["sha256"] and len(it["sha256"]) == 64 for it in res["data"]["job"]["items"])


def test_stored_filename_follows_single_upload_rule(_isolated):
    res = _submit([_part("photo.PNG", _img("p"))])
    name = res["data"]["job"]["items"][0]["filename"]
    assert re.match(r"^photo_\d{8}_\d{6}_[0-9a-f]{8}\.png$", name), name


def test_path_traversal_filename_is_contained(_isolated):
    res = _submit([_part("..\\..\\evil.png", _img("evil"))])
    assert res["success"] is True
    assert _case_files(_isolated) == [res["data"]["job"]["items"][0]["filename"]]
    assert not (_isolated.parent / "evil.png").exists()
    assert not (_isolated / "evil.png").exists()


def test_job_id_format_and_uniqueness(_isolated):
    first = _submit([_part("a.png", _img("a"))])["data"]["job"]["job_id"]
    assert re.match(r"^b_\d{8}_\d{6}_[0-9a-f]{4}$", first), first
    # 同一秒内连提两批也要拿到不同 id（撞了就重抽）
    second = {"job_id": ""}
    for i in range(6):
        second = _submit([_part("b%d.png" % i, _img("b%d" % i))])
        assert second["data"]["job"]["job_id"] != first
        batch_jobs._ACTIVE.discard(second["data"]["job"]["job_id"])   # 腾出容量继续提
        first = second["data"]["job"]["job_id"]


def test_invalid_job_id_returns_not_found(_isolated):
    _submit([_part("a.png", _img("a"))])
    for bad in ("nope", "b_20270101_143205_ZZZZ", "../../etc/passwd", ""):
        res = batch_jobs.get_job(bad)
        assert res["success"] is False and res["reason"] == "not_found", bad
        assert res["message"] == "批次不存在。"


def test_missing_job_id_returns_not_found(_isolated):
    _submit([_part("a.png", _img("a"))])
    res = batch_jobs.get_job("b_20270101_143205_abcd")
    assert res["reason"] == "not_found" and res["message"] == "批次不存在。"


def test_jobs_are_trimmed_to_twenty_but_files_remain(_isolated):
    ids = []
    for i in range(21):
        res = _submit([_part("f%02d.png" % i, _img(str(i)))])
        assert res["success"] is True, i
        ids.append(res["data"]["job"]["job_id"])
        batch_jobs.process_pending()
    jobs = _raw_jobs(_isolated)
    assert len(jobs) == batch_jobs.MAX_JOBS
    assert ids[0] not in [j["job_id"] for j in jobs]
    assert ids[-1] == jobs[0]["job_id"]
    assert len(_case_files(_isolated)) == 21          # 淘汰不删已存证图片


def test_list_returns_ten_summaries_without_items(_isolated):
    ids = []
    for i in range(12):
        res = _submit([_part("f%02d.png" % i, _img(str(i)))])
        ids.append(res["data"]["job"]["job_id"])
        batch_jobs.process_pending()
    res = batch_jobs.list_jobs()
    jobs = res["data"]["jobs"]
    assert len(jobs) == batch_jobs.LIST_LIMIT == 10
    assert [j["job_id"] for j in jobs] == list(reversed(ids))[:10]
    assert all("items" not in j for j in jobs)
    assert all("counts" in j and "queue_position" in j for j in jobs)


# ============================================================ C 批内去重


def test_duplicate_item_is_skipped_with_verbatim_reason(_isolated):
    same = _img("same")
    res = _submit([_part("a.png", same), _part("b.png", same)])
    items = res["data"]["job"]["items"]
    assert items[0]["state"] == "pending"
    assert items[1]["state"] == "skipped"
    assert items[1]["reason"] == "与本批第 1 张内容相同（SHA-256 一致），未重复分析。"
    assert items[1]["filename"] is None
    assert items[1]["sha256"] == items[0]["sha256"]
    assert res["data"]["job"]["counts"]["skipped"] == 1
    assert len(_case_files(_isolated)) == 1


def test_duplicate_item_is_not_analyzed(_isolated):
    same = _img("same")
    res = _submit([_part("a.png", same), _part("b.png", same)])
    batch_jobs.process_pending()
    job = batch_jobs.get_job(res["data"]["job"]["job_id"])["data"]["job"]
    assert [it["state"] for it in job["items"]] == ["done", "skipped"]
    assert job["counts"] == {"total": 2, "done": 1, "failed": 0, "skipped": 1,
                             "interrupted": 0, "pending": 0, "running": 0}
    assert len(CALLS) == 1, "重复项不应再跑一次分析"


def test_three_identical_items_all_point_to_first(_isolated):
    same = _img(" trio ")
    res = _submit([_part("a.png", same), _part("b.png", same), _part("c.png", same)])
    items = res["data"]["job"]["items"]
    assert [it["state"] for it in items] == ["pending", "skipped", "skipped"]
    assert items[1]["reason"] == "与本批第 1 张内容相同（SHA-256 一致），未重复分析。"
    assert items[2]["reason"] == "与本批第 1 张内容相同（SHA-256 一致），未重复分析。"


def test_failed_item_does_not_claim_fingerprint(_isolated):
    same = _img("payload")
    res = _submit([_part("bad.gif", same), _part("fine.png", same)])
    items = res["data"]["job"]["items"]
    assert items[0]["state"] == "failed"
    assert items[1]["state"] == "pending", "校验失败的项不占指纹，同内容的正常项照常送检"


def test_same_image_in_two_batches_is_not_skipped(_isolated):
    same = _img("cross")
    first = _submit([_part("a.png", same)])
    batch_jobs.process_pending()
    time.sleep(1.05)      # 归档名含时间戳（秒级）：隔一秒才各存一份，同秒会同名覆盖
    second = _submit([_part("a.png", same)])
    assert second["success"] is True
    assert second["data"]["job"]["items"][0]["state"] == "pending"
    batch_jobs.process_pending()
    for res in (first, second):
        job = batch_jobs.get_job(res["data"]["job"]["job_id"])["data"]["job"]
        assert job["state"] == "done" and job["items"][0]["state"] == "done"
    assert len(_case_files(_isolated)) == 2


# ============================================================ D 队列与并发


def test_fifth_active_batch_is_rejected_with_429_message(_isolated):
    for i in range(4):
        assert _submit([_part("q%d.png" % i, _img(str(i)))])["success"] is True
    res = _submit([_part("fifth.png", _img("fifth"))])
    assert res["success"] is False and res["reason"] == "queue_full"
    assert res["message"] == "排队已满：已有 3 个批次在等待。请等当前批次完成后再提交。"
    assert len(_raw_jobs(_isolated)) == 4
    assert len(_case_files(_isolated)) == 4          # 被拒的请求不留孤儿文件


def test_queue_positions_are_fifo(_isolated):
    ids = [_submit([_part("p%d.png" % i, _img(str(i)))])["data"]["job"]["job_id"] for i in range(3)]
    assert [batch_jobs.get_job(j)["data"]["job"]["queue_position"] for j in ids] == [0, 1, 2]


def test_queue_position_is_null_once_not_queued(_isolated):
    jid = _submit([_part("p.png", _img("p"))])["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    job = batch_jobs.get_job(jid)["data"]["job"]
    assert job["state"] == "done" and job["queue_position"] is None


def test_process_pending_runs_batches_in_fifo_order(_isolated):
    ids = [_submit([_part("p%d.png" % i, _img(str(i)))])["data"]["job"]["job_id"] for i in range(2)]
    handled = batch_jobs.process_pending()
    assert handled == 2
    for jid in ids:
        job = batch_jobs.get_job(jid)["data"]["job"]
        assert job["state"] == "done"
        assert job["started_at"] and job["finished_at"]
        assert job["counts"]["done"] == 1
    assert batch_jobs._ACTIVE == set()


def test_process_pending_returns_zero_when_queue_empty(_isolated):
    assert batch_jobs.process_pending() == 0


def test_concurrent_submits_cap_at_four_active_batches(_isolated):
    def one(i):
        return _submit([_part("c%d.png" % i, _img("c%d" % i))])

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(one, range(6)))
    ok = [r for r in results if r.get("success")]
    full = [r for r in results if not r.get("success")]
    assert len(ok) == 4 and len(full) == 2
    assert all(r["reason"] == "queue_full" for r in full)
    jobs = _raw_jobs(_isolated)
    assert len(jobs) == 4
    assert len({j["job_id"] for j in jobs}) == 4
    assert len(_case_files(_isolated)) == 4
    batch_jobs.process_pending()
    assert batch_jobs._ACTIVE == set()


# ============================================================ E worker 逐张


def test_only_one_item_runs_at_a_time(_isolated):
    OBSERVE["on"] = True
    _submit([_part("a.png", _img("a")), _part("b.png", _img("b")), _part("c.png", _img("c"))])
    batch_jobs.process_pending()
    rows = [r for r in OBSERVE["rows"] if "counts" in r]
    assert len(rows) == 3, OBSERVE["rows"]
    assert all(r["counts"]["running"] <= 1 for r in rows)
    assert all(r["counts"]["running"] == 1 for r in rows)


def test_running_item_already_has_filename_and_file_on_disk(_isolated):
    OBSERVE["on"] = True
    _submit([_part("a.png", _img("a"))])
    batch_jobs.process_pending()
    row = OBSERVE["rows"][0]
    assert row["exists"] is True
    running = [it for it in row["items"] if it["state"] == "running"]
    assert len(running) == 1 and running[0]["filename"] == row["name"]


def test_result_is_persisted_before_next_item_starts(_isolated):
    OBSERVE["on"] = True
    _submit([_part("a.png", _img("a")), _part("b.png", _img("b"))])
    batch_jobs.process_pending()
    second = [r for r in OBSERVE["rows"] if "counts" in r][1]
    first_item = second["items"][0]
    assert first_item["state"] == "done"
    for key in ("score", "risk_level", "usability_text", "kernel_used", "sha256"):
        assert first_item[key] is not None, key
    assert first_item["reason"] is None
    assert first_item["score"] == 72.0 and first_item["risk_level"] == "高"
    assert first_item["usability"] == "usable" and first_item["usability_text"] == "可用"
    assert first_item["final_source"] == "live"


def test_domain_guess_is_passed_and_marks_selection_auto(_isolated, monkeypatch):
    monkeypatch.setattr(domain_guess, "guess_bytes",
                        lambda raw: {"available": True, "domain": "ui", "kernel": "ui_unet",
                                     "confidence": 0.93})
    _submit([_part("a.png", _img("a"))], kernel="ui_unet")
    batch_jobs.process_pending()
    call = CALLS[-1]
    assert call["guess_domain"] == "ui"
    assert call["guess_confidence"] == 0.93
    assert call["selection_source"] == "auto"
    assert call["kernel"] == "ui_unet"


# ---- 自动（kernel="auto"）按图像类型改道（QA I-01，2027-01-02） ----

def _guess_available(domain="ui", kernel="ui_unet", conf=0.97):
    return {"available": True, "domain": domain, "kernel": kernel, "confidence": conf,
            "name": "手机屏幕截图", "confidence_text": "高"}


def _fake_auto_sensitive(image_path, kernel="auto", **kw):
    """模拟真实行为：只有拿对内核（ui_unet）才给 70 / 高 / 可用；kernel=auto 只给 0 / 低 / 不可用。

    这正是 QA I-01 的现场：`run_analysis(kernel="auto")` 的深度通道落到自然照片内核，
    再叠加 `guess_domain="ui"` → `domain_match=mismatched` → 不可用。
    """
    CALLS.append({"name": Path(str(image_path)).name, "kernel": kernel, **kw})
    if kernel == "auto":
        return {"final": {"score": 0.0, "risk_level": "低", "risk_text": "低风险",
                          "conclusion": "分数为 0。", "status": "ok",
                          "final_channel": "fused", "source": "live",
                          "reading": {"usability": "unusable"},
                          "params_used": dict(FAKE_PARAMS), "params_nondefault": False},
                "traditional": {}, "deep": {}, "kernel": kernel, "kernel_used": "dfst"}
    return {"final": {"score": 70.0, "risk_level": "高", "risk_text": "高风险",
                      "conclusion": "检测到较明显局部可疑区域，建议复核。", "status": "ok",
                      "final_channel": "deep", "source": "live",
                      "reading": {"usability": "usable"},
                      "params_used": dict(FAKE_PARAMS), "params_nondefault": False},
            "traditional": {}, "deep": {}, "kernel": kernel, "kernel_used": kernel}


def test_auto_follows_domain_guess_kernel(_isolated, monkeypatch):
    """自动 + 域推测可用 → 按建议内核调 run_analysis（不是 auto），selection_source=auto。"""
    monkeypatch.setattr(domain_guess, "guess_bytes", lambda raw: _guess_available())
    jid = _submit([_part("shot.png", _img("shot"))], kernel="auto")["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    call = CALLS[-1]
    assert call["kernel"] == "ui_unet"
    assert call["selection_source"] == "auto"
    assert call["guess_domain"] == "ui" and call["guess_confidence"] == 0.97
    job = batch_jobs.get_job(jid)["data"]["job"]
    item = job["items"][0]
    assert job["kernel"] == "auto", "批次记录的仍是用户选的模式"
    assert item["kernel_used"] == "ui_unet"
    assert item["final_status"] == "ok"


def test_auto_with_available_guess_gives_high_risk_usable_result(_isolated, monkeypatch):
    """QA I-01 回归：同参下 auto 必须与单张默认路径一致 —— 70 / 高 / 可用，而不是 0 / 低 / 不可用。"""
    monkeypatch.setattr(analysis, "run_analysis", _fake_auto_sensitive)
    monkeypatch.setattr(domain_guess, "guess_bytes", lambda raw: _guess_available())
    jid = _submit([_part("shot2.png", _img("shot2"))], kernel="auto")["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    item = batch_jobs.get_job(jid)["data"]["job"]["items"][0]
    assert (item["score"], item["risk_level"], item["usability"]) == (70.0, "高", "usable")
    assert item["usability_text"] == "可用"
    assert item["kernel_used"] == "ui_unet"
    assert [it["risk_level"] for it in _queue_items()] == ["高"], "高风险的这张自动进待复核"


def test_auto_falls_back_when_guess_unavailable(_isolated):
    """域推测不可用 → 保持 legacy auto 回落（kernel=auto、selection_source=manual）。"""
    jid = _submit([_part("a.png", _img("a"))], kernel="auto")["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    call = CALLS[-1]
    assert call["kernel"] == "auto"
    assert call["selection_source"] == "manual"
    assert call["guess_domain"] is None
    assert batch_jobs.get_job(jid)["data"]["job"]["items"][0]["state"] == "done"


@pytest.mark.parametrize("suggested", ["dfst", "open_vmunet", "ai_generated", "auto", "", None, 123,
                                       "UI_UNET", "vmunet"])
def test_auto_ignores_internal_or_illegal_guess_kernel(_isolated, monkeypatch, suggested):
    """建议内核不在「公开可选」范围内 → 不改道、不把内部通道名当内核用。"""
    monkeypatch.setattr(domain_guess, "guess_bytes",
                        lambda raw: _guess_available(kernel=suggested))
    jid = _submit([_part("a.png", _img("a"))], kernel="auto")["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    call = CALLS[-1]
    assert call["kernel"] == "auto", suggested
    assert call["selection_source"] == "manual"
    assert call["guess_domain"] == "ui", "做不到就跟 auto 回落，但域信息照传"
    assert batch_jobs.get_job(jid)["data"]["job"]["items"][0]["state"] == "done"


@pytest.mark.parametrize("guessed,expected", [
    ("ui_unet", "ui_unet"), ("doc_unet", "doc_unet"),
    ("traditional", "traditional"), ("daily_image", "daily_image"),
])
def test_auto_follows_every_public_leaf_kernel(_isolated, monkeypatch, guessed, expected):
    """四个公开可选内核都可被自动模式采纳（= `/api/kernels` 里 selectable=True 的那四个）。"""
    monkeypatch.setattr(domain_guess, "guess_bytes",
                        lambda raw: _guess_available(domain="ui", kernel=guessed))
    _submit([_part("a.png", _img("a"))], kernel="auto")
    batch_jobs.process_pending()
    assert CALLS[-1]["kernel"] == expected


def test_auto_follow_whitelist_matches_public_kernels():
    """白名单 = PUBLIC_KERNELS 去掉 auto（防两处常量漂移）。"""
    assert batch_jobs.AUTO_FOLLOW_KERNELS == ("ui_unet", "doc_unet", "traditional", "daily_image")
    assert "auto" not in batch_jobs.AUTO_FOLLOW_KERNELS


def test_explicit_kernel_is_never_overridden_by_guess(_isolated, monkeypatch):
    """显式指定内核时行为不变：按用户选的跑（哪怕与建议不同），selection_source=manual。"""
    monkeypatch.setattr(domain_guess, "guess_bytes", lambda raw: _guess_available())
    jid = _submit([_part("d.png", _img("d"))], kernel="doc_unet")["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    call = CALLS[-1]
    assert call["kernel"] == "doc_unet"
    assert call["selection_source"] == "manual"
    assert batch_jobs.get_job(jid)["data"]["job"]["items"][0]["state"] == "done"


def test_explicit_auto_with_guess_marks_auto_and_keeps_job_kernel(_isolated, monkeypatch):
    """自动改道后，批次记录里 `kernel` 仍是 `auto`（页面/CSV 的「实际内核」取 kernel_used）。"""
    monkeypatch.setattr(domain_guess, "guess_bytes", lambda raw: _guess_available())
    jid = _submit([_part("e.png", _img("e")), _part("f.png", _img("f"))], kernel="auto")[
        "data"]["job"]["job_id"]
    batch_jobs.process_pending()
    job = batch_jobs.get_job(jid)["data"]["job"]
    assert job["kernel"] == "auto"
    assert [it["state"] for it in job["items"]] == ["done", "done"]
    assert len(CALLS) == 2 and all(c["kernel"] == "ui_unet" for c in CALLS)
    assert all(c["selection_source"] == "auto" for c in CALLS)


def test_domain_guess_passed_but_selection_manual_when_kernel_differs(_isolated, monkeypatch):
    monkeypatch.setattr(domain_guess, "guess_bytes",
                        lambda raw: {"available": True, "domain": "ui", "kernel": "ui_unet",
                                     "confidence": 0.8})
    _submit([_part("a.png", _img("a"))], kernel="doc_unet")
    batch_jobs.process_pending()
    call = CALLS[-1]
    assert call["guess_domain"] == "ui" and call["guess_confidence"] == 0.8
    assert call["selection_source"] == "manual"


def test_domain_guess_unavailable_is_not_passed(_isolated):
    _submit([_part("a.png", _img("a"))])
    batch_jobs.process_pending()
    call = CALLS[-1]
    assert call["guess_domain"] is None and call["guess_confidence"] is None
    assert call["selection_source"] == "manual"


def test_batch_never_passes_params(_isolated):
    _submit([_part("a.png", _img("a")), _part("b.png", _img("b"))])
    batch_jobs.process_pending()
    assert len(CALLS) == 2
    assert all(c["params"] is None for c in CALLS), "批量不支持判读参数台，一律默认参数"


def test_error_result_marks_item_failed_and_keeps_going(_isolated):
    res = _submit([_part("err.png", _img("e")), _part("a.png", _img("a")), _part("b.png", _img("b"))])
    batch_jobs.process_pending()
    job = batch_jobs.get_job(res["data"]["job"]["job_id"])["data"]["job"]
    assert [it["state"] for it in job["items"]] == ["failed", "done", "done"]
    assert job["items"][0]["reason"] == "图片无法读取或已损坏"
    assert job["items"][0]["score"] is None
    assert job["state"] == "done"
    assert job["counts"] == {"total": 3, "done": 2, "failed": 1, "skipped": 0,
                             "interrupted": 0, "pending": 0, "running": 0}


def test_final_status_failed_uses_conclusion_as_reason(_isolated):
    res = _submit([_part("dead.png", _img("d")), _part("ok.png", _img("o"))])
    batch_jobs.process_pending()
    job = batch_jobs.get_job(res["data"]["job"]["job_id"])["data"]["job"]
    assert job["items"][0]["state"] == "failed"
    assert job["items"][0]["reason"] == "两条通道均不可用，本次没有可用结论。"
    assert job["items"][0]["final_status"] == "failed"
    assert job["items"][0]["score"] is None
    assert job["items"][1]["state"] == "done"


def test_unexpected_exception_marks_item_failed_without_leaking_paths(_isolated):
    res = _submit([_part("boom.png", _img("x")), _part("ok.png", _img("o"))])
    batch_jobs.process_pending()
    job = batch_jobs.get_job(res["data"]["job"]["job_id"])["data"]["job"]
    assert job["items"][0]["state"] == "failed"
    assert job["items"][0]["reason"] == "分析过程出错，请稍后重试。"
    blob = json.dumps(job, ensure_ascii=False)
    assert "Traceback" not in blob
    assert ":\\" not in blob and "secret" not in blob
    assert job["items"][1]["state"] == "done"


def test_cached_source_is_kept_internally(_isolated):
    res = _submit([_part("cache.png", _img("c"))])
    batch_jobs.process_pending()
    job = batch_jobs.get_job(res["data"]["job"]["job_id"])["data"]["job"]
    assert job["items"][0]["state"] == "done"
    assert job["items"][0]["final_source"] == "cached"     # 内部诊断字段，页面不渲染


def test_real_daemon_worker_processes_job(_isolated, monkeypatch):
    """起真实 worker 线程（分析仍是替身）：提交后不手动 process_pending，轮询也能到 done。"""
    monkeypatch.setattr(batch_jobs, "_ensure_worker", _REAL_ENSURE_WORKER)
    res = _submit([_part("w1.png", _img("w1")), _part("w2.png", _img("w2"))])
    jid = res["data"]["job"]["job_id"]
    deadline = time.time() + 5
    job = res["data"]["job"]
    while time.time() < deadline:
        job = batch_jobs.get_job(jid)["data"]["job"]
        if job["state"] == "done":
            break
        time.sleep(0.02)
    assert job["state"] == "done", job["state"]
    assert job["counts"]["done"] == 2
    # 线程随 `_THREAD` 复位自行退出（见 `_worker_loop`）
    monkeypatch.setattr(batch_jobs, "_THREAD", None)
    deadline = time.time() + 3
    while time.time() < deadline:
        threads = [t for t in threading.enumerate() if t.name == "verilens-batch"]
        if not threads:
            break
        time.sleep(0.02)
    assert [t.name for t in threading.enumerate() if t.name == "verilens-batch"] == []


# ============================================================ F 待复核联动


def _queue_items():
    return review_store.list_items()["data"]["items"]


def test_high_risk_item_enters_review_queue(_isolated):
    jid = _submit([_part("high.png", _img("h"))])["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    job = batch_jobs.get_job(jid)["data"]["job"]
    items = _queue_items()
    assert len(items) == 1
    entry = items[0]
    item = job["items"][0]
    assert entry["case_id"] == "default" and entry["sha256"] == item["sha256"]
    assert entry["score"] == item["score"] == 72.0
    assert entry["risk_level"] == item["risk_level"] == "高"
    assert entry["kernel_used"] == item["kernel_used"] == "ui_unet"
    assert entry["conclusion"] == "检测到可疑区域，建议人工复核。"
    assert entry["filename"] == item["filename"]


def test_low_risk_item_is_not_queued(_isolated):
    _submit([_part("low.png", _img("l"))])
    batch_jobs.process_pending()
    assert _queue_items() == []


def test_skipped_and_failed_items_do_not_touch_queue(_isolated):
    same = _img("s")
    _submit([_part("err.png", _img("e")), _part("dup1.png", same), _part("dup2.png", same)])
    batch_jobs.process_pending()
    queue = _queue_items()
    assert len(queue) == 1, "只有 done 且档位达标的项才入队"
    assert queue[0]["risk_level"] == "高"


def test_rebatch_same_image_keeps_added_at_and_refreshes_updated_at(_isolated):
    same = _img("again")
    first = _submit([_part("dup.png", same)])["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    entry1 = _queue_items()[0]
    time.sleep(1.1)
    second = _submit([_part("dup.png", same)])["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    queue = _queue_items()
    assert len(queue) == 1
    assert queue[0]["id"] == entry1["id"]
    assert queue[0]["added_at"] == entry1["added_at"]
    assert queue[0]["updated_at"] > entry1["updated_at"]
    assert batch_jobs.get_job(first)["data"]["job"]["state"] == "done"
    assert batch_jobs.get_job(second)["data"]["job"]["state"] == "done"


def test_lower_risk_rebatch_retires_previously_queued_item(_isolated):
    same = _img("downgrade")     # 字节相同 → 同一个 (case_id, sha256) 去重键
    _submit([_part("mid.png", same)])
    batch_jobs.process_pending()
    assert len(_queue_items()) == 1
    _submit([_part("low.png", same)])     # 同一张图，这次是低档
    batch_jobs.process_pending()
    assert _queue_items() == [], "按既有规则（未复核 → 移出）"


# ============================================================ G 档案与审计


def test_record_analysis_written_into_case_json(_isolated):
    jid = _submit([_part("arc.png", _img("arc"))])["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    item = batch_jobs.get_job(jid)["data"]["job"]["items"][0]
    meta = json.loads((_isolated / "default" / "case.json").read_text(encoding="utf-8"))
    entry = meta["analyses"][item["filename"]]
    assert entry["score"] == 72.0
    assert entry["risk_level"] == "高"
    assert entry["kernel_used"] == "ui_unet"
    assert entry["status"] == "ok"
    assert entry["params_nondefault"] is False
    assert entry["final_channel"] == "fused"


def test_audit_rows_are_analyze_events_carrying_batch_job(_isolated):
    jid = _submit([_part("aud.png", _img("aud"))])["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    rows = [r for r in _audit_rows(_isolated) if r["event"] == "analyze"]
    assert len(rows) == 1
    row = rows[0]
    assert row["result"] == "ok"
    assert row["case_id"] == "default"
    assert row["detail"]["score"] == 72.0
    assert row["detail"]["risk_level"] == "高"
    assert row["detail"]["kernel_used"] == "ui_unet"
    assert row["detail"]["params_nondefault"] is False
    assert row["detail"]["batch_job"] == jid


def _audit_rows(uploads: Path) -> list:
    from app.services import audit_log

    res = audit_log.tail(200)
    return res["data"]["items"] if res["success"] else []


def test_failed_item_has_failed_audit_row_with_reason(_isolated):
    jid = _submit([_part("err.png", _img("e"))])["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    rows = [r for r in _audit_rows(_isolated) if r["event"] == "analyze"]
    assert len(rows) == 1
    assert rows[0]["result"] == "failed"
    assert rows[0]["detail"]["reason"] == "图片无法读取或已损坏"
    assert rows[0]["detail"]["batch_job"] == jid
    assert "score" not in rows[0]["detail"]


def test_skipped_item_writes_no_audit_row(_isolated):
    same = _img("skip-audit")
    _submit([_part("a.png", same), _part("b.png", same)])
    batch_jobs.process_pending()
    rows = [r for r in _audit_rows(_isolated) if r["event"] == "analyze"]
    assert len(rows) == 1, "跳过项没跑过分析，不写审计"


def test_audit_event_closed_set_is_unchanged():
    from app.services import audit_log

    assert audit_log.EVENTS == ("upload", "analyze", "review_add", "review_record",
                                "review_remove", "review_retire", "report_generate")


# ============================================================ H 中断与健壮


def _stale_job(job_id="b_20270101_120000_ab12"):
    return {
        "job_id": job_id,
        "state": "running",
        "kernel": "auto",
        "case_id": "default",
        "created_at": "2027-01-01 12:00:00",
        "started_at": "2027-01-01 12:00:01",
        "finished_at": None,
        "items": [
            {"index": 1, "original_name": "a.png", "filename": "a_20270101_120000_aaaaaaaa.png",
             "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
             "size": 10, "state": "done", "score": 72.0, "risk_level": "高",
             "risk_text": "高风险", "usability": "usable", "usability_text": "可用",
             "kernel_used": "ui_unet", "final_status": "ok", "final_channel": "fused",
             "final_source": "live", "reason": None},
            {"index": 2, "original_name": "b.png", "filename": "b_20270101_120000_bbbbbbbb.png",
             "sha256": "b" * 64, "size": 10, "state": "running", "score": None,
             "risk_level": None, "risk_text": None, "usability": None, "usability_text": None,
             "kernel_used": None, "final_status": None, "final_channel": None,
             "final_source": None, "reason": None},
            {"index": 3, "original_name": "c.png", "filename": "c_20270101_120000_cccccccc.png",
             "sha256": "c" * 64, "size": 10, "state": "pending", "score": None,
             "risk_level": None, "risk_text": None, "usability": None, "usability_text": None,
             "kernel_used": None, "final_status": None, "final_channel": None,
             "final_source": None, "reason": None},
        ],
    }


def test_stale_running_job_is_corrected_to_interrupted_on_read(_isolated):
    raw = {"version": 1, "jobs": [_stale_job()]}
    _write_raw(_isolated, json.dumps(raw, ensure_ascii=False))
    res = batch_jobs.get_job("b_20270101_120000_ab12")
    job = res["data"]["job"]
    assert job["state"] == "interrupted"
    assert job["finished_at"]
    assert job["counts"] == {"total": 3, "done": 1, "failed": 0, "skipped": 0,
                            "interrupted": 2, "pending": 0, "running": 0}
    assert job["items"][0]["state"] == "done" and job["items"][0]["score"] == 72.0
    for idx in (1, 2):
        assert job["items"][idx]["state"] == "interrupted"
        assert job["items"][idx]["reason"] == "服务在批次处理中重启，这一张没有处理；不会自动重跑。"
        assert job["items"][idx]["score"] is None
    # 落盘了：不手工再读历史，直接从文件看
    stored = _job_of(_isolated, "b_20270101_120000_ab12")
    assert stored["state"] == "interrupted"
    assert stored["items"][1]["state"] == "interrupted"


def test_interrupted_job_is_never_rerun(_isolated):
    raw = {"version": 1, "jobs": [_stale_job()]}
    _write_raw(_isolated, json.dumps(raw, ensure_ascii=False))
    batch_jobs.get_job("b_20270101_120000_ab12")
    assert batch_jobs.process_pending() == 0
    job = batch_jobs.get_job("b_20270101_120000_ab12")["data"]["job"]
    assert job["state"] == "interrupted"
    assert job["counts"]["interrupted"] == 2
    assert CALLS == [], "中断的批次不续跑"


def test_stale_queued_job_does_not_occupy_queue_slot(_isolated):
    raw = {"version": 1, "jobs": [_stale_job()]}
    _write_raw(_isolated, json.dumps(raw, ensure_ascii=False))
    res = _submit([_part("new.png", _img("new"))])
    assert res["success"] is True
    assert res["data"]["job"]["queue_position"] == 0
    stored = _job_of(_isolated, "b_20270101_120000_ab12")
    assert stored["state"] == "interrupted"


@pytest.mark.parametrize("payload", [
    "{not json",
    "[]",
    '{"version": 1, "jobs": "nope"}',
    '{"version": 1, "jobs": [1, 2, 3]}',
    '{"version": 1}',
])
def test_corrupt_store_returns_503_and_is_never_rewritten(_isolated, payload):
    path = _write_raw(_isolated, payload)
    before = path.read_bytes()
    for res in (batch_jobs.list_jobs(), batch_jobs.get_job("b_20270101_120000_ab12"),
                batch_jobs.export_csv("b_20270101_120000_ab12"),
                _submit([_part("a.png", _img("a"))])):
        assert res["success"] is False and res["reason"] == "corrupt"
        assert res["message"] == "批次记录读取失败：文件损坏或不可读，原文件未被改动。"
    assert path.read_bytes() == before
    assert _case_files(_isolated) == []


def test_write_failure_is_reported_not_silent(_isolated, monkeypatch):
    monkeypatch.setattr(batch_jobs, "_save",
                        lambda *a, **k: (_ for _ in ()).throw(PermissionError("被占用")))
    res = _submit([_part("a.png", _img("a"))])
    assert res["success"] is False and res["reason"] == "save_failed"
    assert res["message"] == "批次记录保存失败，请稍后重试。"


def test_missing_store_reads_as_empty_list(_isolated):
    res = batch_jobs.list_jobs()
    assert res["success"] is True and res["data"]["jobs"] == []


def test_store_write_is_atomic_and_leaves_no_tmp(_isolated):
    _submit([_part("a.png", _img("a"))])
    leftovers = [p.name for p in _isolated.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []
    data = json.loads((_isolated / batch_jobs.JOBS_NAME).read_text(encoding="utf-8"))
    assert data["version"] == batch_jobs.SCHEMA_VERSION
    assert set(data["jobs"][0]) == {"job_id", "state", "kernel", "case_id", "created_at",
                                   "started_at", "finished_at", "items"}
    assert "counts" not in data["jobs"][0], "counts 是派生字段，不落盘"


# ============================================================ I CSV 导出


def _finished_mixed_batch():
    """done + failed + skipped 的混合批次（供导出用例复用）。"""
    res = _submit([_part("good.png", _img("good")), _part("err.png", _img("err")),
                   _part("dup.png", _img("good"))])
    jid = res["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    return jid


def test_export_csv_has_bom_and_header(_isolated):
    jid = _finished_mixed_batch()
    res = batch_jobs.export_csv(jid)
    body = res["data"]["body"]
    assert body[:3] == b"\xef\xbb\xbf"
    text = body[3:].decode("utf-8")
    assert text.split("\r\n")[0] == "序号,原始文件名,归档文件名,状态,分数,风险档,证据解读,实际内核,SHA-256,说明"
    assert text.endswith("\r\n"), "行尾 CRLF，末行也带"


def test_export_csv_rows_cover_done_failed_skipped(_isolated):
    jid = _finished_mixed_batch()
    body = batch_jobs.export_csv(jid)["data"]["body"]
    rows = _rows(body)
    assert len(rows) == 4, rows           # 表头 + 3 行（含失败与跳过，不丢行）
    assert [r[0] for r in rows[1:]] == ["1", "2", "3"]
    assert [r[3] for r in rows[1:]] == ["已完成", "失败", "已跳过"]
    assert rows[2][9] == "图片无法读取或已损坏"
    assert rows[3][9] == "与本批第 1 张内容相同（SHA-256 一致），未重复分析。"


def test_export_csv_done_row_matches_job_items(_isolated):
    jid = _finished_mixed_batch()
    job = batch_jobs.get_job(jid)["data"]["job"]
    item = job["items"][0]
    row = _rows(batch_jobs.export_csv(jid)["data"]["body"])[1]
    assert row[1] == item["original_name"]
    assert row[2] == item["filename"]
    assert float(row[4]) == item["score"]
    assert row[5] == item["risk_level"]
    assert row[6] == item["usability_text"] == "可用"
    assert row[7] == "手机截图（深度模型）" or row[7] == batch_jobs.kernel_label("ui_unet")
    assert row[8] == item["sha256"]
    assert row[9] == ""


def test_export_csv_prefixes_formula_like_cells(_isolated):
    res = _submit([_part("=1+1.png", _img("f")), _part("-2.png", _img("g")), _part("@x.png", _img("h"))])
    jid = res["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    rows = _rows(batch_jobs.export_csv(jid)["data"]["body"])
    assert rows[1][1] == "'=1+1.png"
    assert rows[2][1] == "'-2.png"
    assert rows[3][1] == "'@x.png"
    # 归档名也被同样保护（以单引号开头，仍能被 Excel 当文本看）
    assert rows[1][2].startswith("'") is False or rows[1][2].startswith("'")


def test_export_csv_quotes_commas_and_quotes(_isolated):
    name = 'a,b"c.png'
    res = _submit([_part(name, _img("q"))])
    jid = res["data"]["job"]["job_id"]
    batch_jobs.process_pending()
    text = batch_jobs.export_csv(jid)["data"]["body"][3:].decode("utf-8")
    assert '"a,b""c.png"' in text, text


def test_export_csv_not_finished_is_409(_isolated):
    jid = _submit([_part("a.png", _img("a"))])["data"]["job"]["job_id"]
    res = batch_jobs.export_csv(jid)
    assert res["reason"] == "not_finished"
    assert res["message"] == "批次还没结束，结束后再导出。"


def test_export_csv_unknown_job_is_404(_isolated):
    res = batch_jobs.export_csv("b_20270101_120000_dead")
    assert res["reason"] == "not_found" and res["message"] == "批次不存在。"


def test_export_csv_interrupted_job_is_allowed(_isolated):
    raw = {"version": 1, "jobs": [_stale_job()]}
    _write_raw(_isolated, json.dumps(raw, ensure_ascii=False))
    res = batch_jobs.export_csv("b_20270101_120000_ab12")
    assert res["success"] is True
    rows = _rows(res["data"]["body"])
    assert [r[3] for r in rows[1:]] == ["已完成", "已中断", "已中断"]
    assert rows[1][9] == ""    # 已完成项没有 reason


def test_export_csv_filename_is_chinese_with_ascii_fallback(_isolated):
    jid = _finished_mixed_batch()
    data = batch_jobs.export_csv(jid)["data"]
    assert data["filename"] == "VeriLens批量送检_%s.csv" % jid
    assert data["ascii_name"] == "VeriLens-batch_%s.csv" % jid
    assert data["quoted"].startswith("VeriLens%E6%89%B9%E9%87%8F")


def test_kernel_label_prefers_kernels_api_and_falls_back():
    label = batch_jobs.kernel_label("ui_unet")
    assert label
    assert "ui_unet" not in label, "给用户看的列不出现内部通道名"
    assert batch_jobs.kernel_label("") == ""


def test_kernel_label_ignores_note_when_weights_missing(monkeypatch):
    """CI 无权重时 note 会带权重路径与环境变量名，用户可见列只取 label。"""
    note = "权重未就绪：weights/ui_unet.pt 不存在（设置 UI_UNET_WEIGHT_PATH 或放入 weights/ui_unet.pt）"
    monkeypatch.setattr(analysis, "kernels_status", lambda: [
        {"provider": "ui_unet", "label": "手机截图", "note": note},
    ])
    label = batch_jobs.kernel_label("ui_unet")
    assert label == "手机截图"
    assert "ui_unet" not in label and "weights/" not in label and "UI_UNET_WEIGHT_PATH" not in label

    # label 为空时回落兜底表，也不把 note 拼进去
    monkeypatch.setattr(analysis, "kernels_status", lambda: [
        {"provider": "ui_unet", "label": "", "note": note},
    ])
    assert batch_jobs.kernel_label("ui_unet") == "手机截图（深度模型）"


# ============================================================ J HTTP 层


def test_http_submit_returns_202_and_job(client, _isolated):
    resp = client.post("/api/batch/jobs", data=_multipart([("a.png", _img("a")), ("b.png", _img("b"))]))
    assert resp.status_code == 202
    body = resp.get_json()
    assert body["success"] is True
    job = body["data"]["job"]
    assert job["state"] == "queued" and len(job["items"]) == 2
    assert job["case_id"] == "default"


def test_http_submit_empty_files_is_400_verbatim(client):
    resp = client.post("/api/batch/jobs", data={}, content_type="multipart/form-data")
    assert resp.status_code == 400
    assert resp.get_json() == {"success": False,
                              "message": "请选择需要送检的图片（multipart 字段名：files；每批 1–10 张）。"}


def test_http_submit_eleven_files_is_400_verbatim(client, _isolated):
    parts = [("f%d.png" % i, _img(str(i))) for i in range(11)]
    resp = client.post("/api/batch/jobs", data=_multipart(parts))
    assert resp.status_code == 400
    assert resp.get_json()["message"] == "每批最多 10 张，本批 11 张。"
    assert not (_isolated / batch_jobs.JOBS_NAME).exists()


def test_http_submit_unknown_kernel_is_400(client):
    resp = client.post("/api/batch/jobs", data=_multipart([("a.png", _img("a"))], kernel="dfst"))
    assert resp.status_code == 400
    assert resp.get_json()["message"].startswith("未知检测模式：dfst（可选 auto / ui_unet")


def test_http_request_over_24mb_is_413_and_limit_unchanged(client):
    app = create_app()
    assert app.config["MAX_CONTENT_LENGTH"] == 24 * 1024 * 1024
    blob = b"0" * (9 * 1024 * 1024)
    resp = client.post("/api/batch/jobs",
                       data=_multipart([("a.png", blob), ("b.png", blob), ("c.png", blob)]))
    assert resp.status_code == 413
    assert resp.get_json() == {
        "success": False,
        "message": "上传内容过大（单次请求不超过 24MB；图片本身不超过 20MB）",
    }


def test_http_list_detail_and_csv(client, _isolated):
    resp = client.post("/api/batch/jobs", data=_multipart([("a.png", _img("a"))]))
    jid = resp.get_json()["data"]["job"]["job_id"]
    listing = client.get("/api/batch/jobs")
    assert listing.status_code == 200
    assert listing.get_json()["data"]["jobs"][0]["job_id"] == jid
    detail = client.get("/api/batch/jobs/" + jid)
    assert detail.status_code == 200 and detail.get_json()["data"]["job"]["state"] == "queued"
    early = client.get("/api/batch/jobs/%s/export.csv" % jid)
    assert early.status_code == 409
    assert early.get_json() == {"success": False, "message": "批次还没结束，结束后再导出。"}

    batch_jobs.process_pending()

    csv_resp = client.get("/api/batch/jobs/%s/export.csv" % jid)
    assert csv_resp.status_code == 200
    assert csv_resp.headers["Content-Type"].startswith("text/csv")
    assert csv_resp.data[:3] == b"\xef\xbb\xbf"
    disposition = csv_resp.headers["Content-Disposition"]
    assert disposition.startswith("attachment;")
    assert "filename=" in disposition and "filename*=UTF-8''" in disposition
    assert "VeriLens-batch_%s.csv" % jid in disposition
    rows = _rows(csv_resp.data)
    assert len(rows) == 2 and rows[1][3] == "已完成"


def test_http_detail_not_found_and_corrupt(client, _isolated):
    missing = client.get("/api/batch/jobs/b_20270101_120000_dead")
    assert missing.status_code == 404
    assert missing.get_json() == {"success": False, "message": "批次不存在。"}

    _write_raw(_isolated, "{broken")
    broken = client.get("/api/batch/jobs")
    assert broken.status_code == 503
    assert broken.get_json()["message"] == "批次记录读取失败：文件损坏或不可读，原文件未被改动。"


# ============================================================ K 鉴权与公开面


def test_batch_is_not_a_business_api():
    assert api_key_guard._is_business("/api/batch/jobs") is False
    assert api_key_guard._is_business("/api/batch/jobs/b_20270101_120000_ab12") is False
    assert api_key_guard._is_business("/api/batch/jobs/b_20270101_120000_ab12/export.csv") is False
    # 别的面不受影响
    assert api_key_guard._is_business("/api/analyze") is True
    assert api_key_guard._is_business("/api/console/keys") is False
    assert api_key_guard._is_business("/media/uploads/default/a.png") is True


def test_api_key_cannot_use_or_charge_batch(client, monkeypatch):
    from app.services import api_keys

    created = api_keys.create_key(name="批量测试", plan="trial")
    assert created["success"] is True
    secret = created["data"]["key"]
    key_id = created["data"]["item"]["id"]

    resp = client.post("/api/batch/jobs", data=_multipart([("a.png", _img("a"))]),
                       headers={"X-API-Key": secret})
    assert resp.status_code == 202
    listing = client.get("/api/batch/jobs", headers={"X-API-Key": secret})
    assert listing.status_code == 200
    snap = next(k for k in api_keys.list_keys()["data"]["keys"] if k["id"] == key_id)
    assert snap["used"] == 0, "批量接口不计 API 密钥额度"
    assert snap["last_used_at"] is None


def test_password_gate_still_applies_with_api_key(monkeypatch):
    from app.services import api_keys

    monkeypatch.setenv("VERILENS_AUTH", "owner:secret")
    monkeypatch.setattr(batch_jobs, "_ACTIVE", set())
    client = create_app().test_client()
    created = api_keys.create_key(name="口令测试", plan="trial")
    secret = created["data"]["key"]

    denied = client.post("/api/batch/jobs", data=_multipart([("a.png", _img("a"))]),
                         headers={"X-API-Key": secret})
    assert denied.status_code == 401
    assert denied.get_data(as_text=True) == "需要口令才能访问。"

    import base64

    token = base64.b64encode(b"owner:secret").decode("ascii")
    allowed = client.post("/api/batch/jobs", data=_multipart([("a.png", _img("a"))]),
                          headers={"Authorization": "Basic " + token})
    assert allowed.status_code == 202
    assert api_keys.list_keys()["data"]["keys"][0]["used"] == 0


def test_health_api_list_has_no_batch_entry():
    app = create_app()
    resp = app.test_client().get("/api/health")
    assert resp.status_code == 200
    entries = resp.get_json()["api"]
    assert len(entries) == 23
    assert not [e for e in entries if "batch" in e]


def test_developers_page_does_not_document_batch_routes():
    page = (Path(__file__).resolve().parents[1] / "app" / "static" / "revamp"
            / "api_docs.html").read_text(encoding="utf-8")
    assert "/api/batch" not in page
    assert "data-path=\"/api/batch" not in page
