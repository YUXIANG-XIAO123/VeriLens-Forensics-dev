# -*- coding: utf-8 -*-
"""`/dashboard` 聚合服务（`app/services/dashboard.py`）单测。

守八件事：
1. **契约常量**：`MAX_AUDIT_LINES / MAX_AUDIT_BYTES / TREND_DAYS / RECENT_LIMIT / BLOCK_ERROR`、
   内核 6 桶与风险 5 档的顺序、事件 / 结果闭集；
2. **一次读取、派生多处**：`archive/risk/kernels` 同源快照；`trend/recent` 共用一次审计解析；
3. **口径**：五档固定顺序 + `unrated`、内核 7 键 → 6 桶、14 天本地日期窗口、报告三计数；
4. **逐块容错**：任一来源抛错 → 只有该块 `ok:false`（审计一档是 trend+recent 两块），
   失败块只留 `ok/error`，绝不整页抛；日志只打块名 + 异常类名（不打路径）；
5. **读入即裁 / 隐私**：响应 JSON 0 命中 `key_hash / prefix / vlk_ / actor / detail / original_name /
   provider 键 / 绝对路径`；归档名只留末 3 段；
6. **零态**：空 `uploads/` + 空报告目录 + 无密钥/批次/审计 → 十块 `ok:true` 且形状不变；
7. **只读**：前后目录快照（文件名 → 字节）完全相等（夹具预建 3 个 `.lock` 且各带 1 字节哨兵，
   避免 `file_lock` 首次写入 `\\0` 造成假红）；
8. **C1 / C2**：`ready` 只按 `available is True` 计数（不硬编码 7/7）；不调用 `selfcheck.build_status`。
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.services import (
    analysis,
    api_keys,
    audit_log,
    batch_jobs,
    dashboard,
    report_attest,
    review_store,
    storage,
)

NOW = datetime(2027, 1, 2, 18, 20, 5)
TODAY = "2027-01-02"
LOCK_NAMES = ("_api_keys.json.lock", "_review_queue.json.lock", "_batch_jobs.json.lock")
ALL_BLOCKS = ("archive", "risk", "kernels", "trend", "review", "reports",
              "api", "batch", "runtime", "recent")
TOP_KEYS = ["generated_at", "archive", "risk", "kernels", "trend", "review",
            "reports", "api", "batch", "runtime", "recent"]

KERNELS3 = [
    {"provider": "ui_unet", "label": "手机截图", "available": True, "note": "note-a"},
    {"provider": "doc_unet", "label": "文档与票据", "available": True, "note": "note-b"},
    {"provider": "dfst", "label": "自然照片（深度模型）", "available": False, "note": "note-c"},
]

# ---------------------------------------------------------------- 夹具数据
# 13 条可解析记录 + 3 行坏行；含 detail / actor 投毒，证明「读入即裁」。
AUDIT = [
    {"ts": "2026-12-19 10:00:00", "event": "analyze", "result": "ok", "case_id": "default",
     "filename": "old_20261219_100000_aaaaaaaa.png", "actor": "127.0.0.1",
     "detail": {"score": 10, "risk_level": "低", "kernel_used": "ui_unet"}},
    {"ts": "2026-12-31 10:00:00", "event": "analyze", "result": "ok", "case_id": "default",
     "filename": "shot_20261231_100000_bbbbbbbb.png", "actor": "127.0.0.1", "detail": {}},
    {"ts": "2026-12-31 11:00:00", "event": "analyze", "result": "failed", "case_id": "default",
     "filename": "shot_20261231_110000_cccccccc.png", "actor": "10.0.0.9", "detail": {}},
    {"ts": "2027-01-01 09:00:00", "event": "analyze", "result": "ok", "case_id": "default",
     "filename": "shot_20270101_090000_dddddddd.png", "actor": "本机",
     "detail": {"score": 88, "risk_level": "严重", "kernel_used": "ui_unet",
                "params_nondefault": False, "batch_job": "b_20270101_230021_c30e"}},
    {"ts": "2027-01-01 09:30:00", "event": "upload", "result": "ok", "case_id": "default",
     "filename": "up_20270101_093000_eeeeeeee.png", "actor": "本机", "detail": {}},
    {"ts": "2027-01-01 10:00:00", "event": "review_add", "result": "added", "case_id": "default",
     "filename": "ra_20270101_100000_ffffffff.png", "actor": "本机", "detail": {}},
    {"ts": "2027-01-01 10:10:00", "event": "review_record", "result": "updated",
     "case_id": "default", "filename": "rr_20270101_101000_11111111.png", "actor": "本机",
     "detail": {"reason": "复核意见"}},
    {"ts": "2027-01-01 10:20:00", "event": "review_remove", "result": "removed",
     "case_id": "default", "filename": "rm_20270101_102000_22222222.png", "actor": "本机",
     "detail": {}},
    {"ts": "2027-01-01 10:30:00", "event": "review_retire", "result": "retired",
     "case_id": "default", "filename": "rt_20270101_103000_33333333.png", "actor": "本机",
     "detail": {}},
    {"ts": "2027-01-01 10:40:00", "event": "report_generate", "result": "stale",
     "case_id": "default", "filename": "rgs_20270101_104000_44444444.png", "actor": "本机",
     "detail": {}},
    {"ts": "2027-01-01 10:50:00", "event": "report_generate", "result": "noop",
     "case_id": "default", "filename": "rgn_20270101_105000_55555555.png", "actor": "本机",
     "detail": {}},
    {"ts": "2027-01-01 11:00:00", "event": "mystery_event", "result": "mystery_result",
     "case_id": "", "filename": "my_20270101_110000_66666666.png", "actor": "本机",
     "detail": {}},
    {"ts": "2027-01-02 12:00:00", "event": "analyze", "result": "ok", "case_id": "default",
     "filename": "屏幕截图 2026-12-07 215955_20270102_120000_cccccccc.png", "actor": "本机",
     "detail": {"score": 91, "risk_level": "严重", "kernel_used": "ui_unet"}},
]
AUDIT_BAD_LINES = ["", "   ", "{not json", '{"ts": "2027-01-02 12:30:00", "event": "anal', "[1, 2]"]

REVIEW_ITEMS = [
    {"id": "r1", "case_id": "default", "filename": "a_20270101_100000_11111111.png",
     "risk_level": "严重", "score": 91, "original_name": "SECRET_ORIGINAL_1.png",
     "added_at": "2027-01-01 10:00:00", "updated_at": "2027-01-01 10:00:00",
     "review": {"decision": "维持", "note": "SECRET_NOTE"}},
    {"id": "r2", "case_id": "default", "filename": "b_20270101_100000_22222222.png",
     "risk_level": "严重", "score": 88, "original_name": "SECRET_ORIGINAL_2.png",
     "added_at": "2027-01-01 10:01:00", "updated_at": "2027-01-01 10:01:00"},
    {"id": "r3", "case_id": "default", "filename": "c_20270101_100000_33333333.png",
     "risk_level": "严重", "score": 85, "stale": True,
     "added_at": "2027-01-01 10:02:00", "updated_at": "2027-01-01 10:02:00"},
    {"id": "r4", "case_id": "default", "filename": "d_20270101_100000_44444444.png",
     "risk_level": "高", "score": 70,
     "added_at": "2027-01-01 10:03:00", "updated_at": "2027-01-01 10:03:00"},
    {"id": "r5", "case_id": "default", "filename": "e_20270101_100000_55555555.png",
     "risk_level": "高", "score": 66,
     "added_at": "2027-01-01 10:04:00", "updated_at": "2027-01-01 10:04:00"},
    {"id": "r6", "case_id": "default", "filename": "f_20270101_100000_66666666.png",
     "risk_level": "中", "score": 50,
     "added_at": "2027-01-01 10:05:00", "updated_at": "2027-01-01 10:05:00"},
    {"id": "r7", "case_id": "default", "filename": "g_20270101_100000_77777777.png",
     "risk_level": "中", "score": 45,
     "added_at": "2027-01-01 10:06:00", "updated_at": "2027-01-01 10:06:00"},
]

BATCH_JOBS = {
    "version": 1,
    "jobs": [
        {"job_id": "b_20270101_230021_c30e", "state": "done", "kernel": "auto",
         "case_id": "default", "created_at": "2027-01-01 23:00:21",
         "started_at": "2027-01-01 23:00:22", "finished_at": "2027-01-01 23:00:40",
         "items": [{"index": 1, "state": "done"}, {"index": 2, "state": "done"},
                   {"index": 3, "state": "done"}]},
        {"job_id": "b_20270101_220000_abcd", "state": "interrupted", "kernel": "auto",
         "case_id": "default", "created_at": "2027-01-01 22:00:00",
         "started_at": "2027-01-01 22:00:01", "finished_at": "2027-01-01 22:05:00",
         "items": [{"index": 1, "state": "failed", "score": None},
                   {"index": 2, "state": "done", "score": 60.0}]},
    ],
}

REPORT_FILES = [
    "VL-20270102-153012-3efd03b4.pdf",
    "VL-20270102-153013-3efd03b4.pdf",
    "VL-20270102-153014-3efd03b4.pdf",
    "VL-20270102-153012-3efd03b4.json",   # 同编号侧写 → attested 1
    "not-a-report.pdf",                   # 主干不过 ID_RE → 不算
    "VL-20260101-000000-deadbeef.txt",    # 非 pdf/json → 不算
    ".VL-20270102-153015-3efd03b4.json.tmp",  # 临时残留 → 不算
]


# ---------------------------------------------------------------- 夹具构造工具
def _lock_files(root) -> None:
    """预建 3 个跨进程锁文件（各带 1 字节哨兵）。

    `file_lock` 以 `"a+b"` 打开、空文件会补写 1 个 `\\0` 字节 —— 不预建或不带哨兵的话
    「前后字节完全相等」会假红。预建后看板读路径不再改动它们。
    """
    for name in LOCK_NAMES:
        (root / name).write_bytes(b"\0")


def _write_case(root, case_id, file_names, analyses=None, raw_meta=None) -> None:
    case_dir = root / case_id
    case_dir.mkdir(parents=True, exist_ok=True)
    for name in file_names:
        (case_dir / name).write_bytes(b"x")
    if raw_meta is not None:
        (case_dir / "case.json").write_text(raw_meta, encoding="utf-8")
        return
    meta = {"case_id": case_id, "created_at": "2027-01-01 10:00:00"}
    if analyses is not None:
        meta["analyses"] = analyses
    (case_dir / "case.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def _write_audit(root, records=None, extra_lines=()) -> None:
    lines = [json.dumps(rec, ensure_ascii=False) for rec in (records or [])]
    lines.extend(extra_lines)
    (root / "_audit.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _api_store() -> dict:
    period = api_keys.current_period()
    return {"version": 1, "keys": [
        {"id": "k_a", "name": "内测一号", "note": "SECRET_NOTE", "plan": "metered",
         "prefix": "abcd1234", "key_hash": "SECRETHASH" + "0" * 55, "state": "active",
         "created_at": "2027-01-01 09:00:00", "revoked_at": None,
         "last_used_at": None, "period": period, "period_used": 7},
        {"id": "k_b", "name": "内测二号", "note": "", "plan": "trial",
         "prefix": "ef567890", "key_hash": "SECRETHASH" + "1" * 55, "state": "revoked",
         "created_at": "2026-12-30 09:00:00", "revoked_at": "2026-12-31 09:00:00",
         "last_used_at": None, "period": period, "period_used": 0},
    ]}


def _default_analyses() -> dict:
    plan = [
        ("f1_20270101_100000_11111111.png", "低", "ui_unet"),
        ("f2_20270101_100001_22222222.png", "中", "daily_image"),
        ("f3_20270101_100002_33333333.png", "高", "dfst"),
        ("f4_20270101_100003_44444444.png", "严重", "traditional"),
        ("f5_20270101_100004_55555555.png", "未知档", "open_vmunet"),
    ]
    return {name: {"risk_level": level, "kernel_used": kernel, "score": 50.0,
                   "params_nondefault": False, "params_used": {"w_deep": 0.7}}
            for name, level, kernel in plan}


def _seed(iso) -> None:
    """铺一份「多数据」夹具（案例 / 审计 / 待复核 / 密钥 / 批次 / 报告）。"""
    root, out = iso.root, iso.out
    default_analyses = _default_analyses()
    # default：6 个文件（5 个已分析 + 1 个未分析）
    _write_case(root, "default", list(default_analyses) + ["f6_20270101_100005_66666666.png"],
                analyses=default_analyses)
    # emptycase：0 个文件
    _write_case(root, "emptycase", [])
    # alpha：2 个文件都分析过
    _write_case(root, "alpha", ["g1_20270101_110000_77777777.png",
                                "g2_20270101_110001_88888888.png"],
                analyses={"g1_20270101_110000_77777777.png":
                          {"risk_level": "严重", "kernel_used": "ui_unet", "score": 93.0},
                          "g2_20270101_110001_88888888.png":
                          {"risk_level": "中", "kernel_used": "ui_unet", "score": 52.0}})
    _write_audit(root, AUDIT, extra_lines=AUDIT_BAD_LINES)
    (root / review_store.QUEUE_NAME).write_text(
        json.dumps(REVIEW_ITEMS, ensure_ascii=False), encoding="utf-8")
    (root / api_keys.STORE_NAME).write_text(
        json.dumps(_api_store(), ensure_ascii=False), encoding="utf-8")
    (root / batch_jobs.JOBS_NAME).write_text(
        json.dumps(BATCH_JOBS, ensure_ascii=False), encoding="utf-8")
    for name in REPORT_FILES:
        (out / name).write_bytes(b"%PDF-1.4\n")
    (out / "subdir").mkdir(exist_ok=True)


@pytest.fixture
def iso(tmp_path, monkeypatch):
    """隔离数据目录：`uploads/` 与 `reports/` 各一份，预建 3 个锁文件。"""
    root = tmp_path / "uploads"
    root.mkdir()
    out = tmp_path / "reports"
    out.mkdir()
    _lock_files(root)
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", root)
    monkeypatch.setattr(report_attest, "DEFAULT_OUT_DIR", out)
    return SimpleNamespace(root=root, out=out, tmp=tmp_path)


@pytest.fixture
def seeded(iso, monkeypatch):
    """多数据夹具 + 固定 3 项内核清单（2 就绪 / 1 未就绪）。"""
    _seed(iso)
    monkeypatch.setattr(analysis, "kernels_status", lambda: [dict(x) for x in KERNELS3])
    return iso


@pytest.fixture
def empty(iso):
    """空夹具：`uploads/` 只有 3 个锁文件，报告目录为空，没有任何数据文件。"""
    return iso


def _snapshot(*dirs):
    """目录快照：{相对路径: sha256(bytes)}，同时记录目录名（空目录也要看得出来）。"""
    out = {}
    for base in dirs:
        for path in sorted(base.rglob("*")):
            key = str(path.relative_to(base.parent))
            if path.is_dir():
                out[key] = "dir"
            else:
                out[key] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


# ================================================================ 1. 常量契约
def test_audit_limits_constants():
    assert dashboard.MAX_AUDIT_LINES == 20000
    assert dashboard.MAX_AUDIT_BYTES == 4 * 1024 * 1024
    assert dashboard.TREND_DAYS == 14
    assert dashboard.RECENT_LIMIT == 8
    assert dashboard.BLOCK_ERROR == "该数据暂不可用"


def test_risk_buckets_order():
    assert dashboard.RISK_BUCKETS == ("低", "轻度", "中", "高", "严重")


def test_kernel_buckets_order():
    assert dashboard.KERNEL_BUCKETS == (
        "手机截图", "文档与票据", "自然照片", "自然照片（深度模型）", "拼接与合成", "其他")
    assert dashboard.OTHER_BUCKET == "其他"
    for value in dashboard._KERNEL_TO_BUCKET.values():
        assert value in dashboard.KERNEL_BUCKETS


def test_event_and_result_closed_sets():
    assert dashboard.EVENT_TEXT == {
        "upload": "上传存证", "analyze": "分析", "review_add": "加入待复核",
        "review_record": "人工复核", "review_remove": "移出待复核",
        "review_retire": "复核降档", "report_generate": "生成报告",
    }
    assert dashboard.EVENT_FALLBACK == "其他事件"
    assert dashboard.RESULT_TEXT == {
        "ok": "成功", "failed": "失败", "added": "新增", "updated": "更新",
        "removed": "移除", "retired": "移出", "stale": "标记失效", "noop": "无变化",
    }
    assert dashboard.RESULT_FALLBACK == "已记录"
    assert len(dashboard.EVENT_TEXT) == 7 and len(dashboard.RESULT_TEXT) == 8


def test_kernel_provider_map_has_five_public_entries():
    assert dashboard._KERNEL_TO_BUCKET == {
        "ui_unet": "手机截图", "doc_unet": "文档与票据", "daily_image": "自然照片",
        "dfst": "自然照片（深度模型）", "traditional": "拼接与合成",
    }
    # 内部 / 未知 provider 不在映射里（一律落「其他」）
    for hidden in ("open_vmunet", "ai_generated", "auto", "", None):
        assert hidden not in dashboard._KERNEL_TO_BUCKET


# ================================================================ 2. 顶层形状
def test_build_overview_key_order(seeded):
    data = dashboard.build_overview(now=NOW)
    assert list(data) == TOP_KEYS


def test_every_block_has_ok_and_error(seeded):
    data = dashboard.build_overview(now=NOW)
    for name in ALL_BLOCKS:
        block = data[name]
        assert isinstance(block, dict), name
        assert block.get("ok") is True, name
        assert block.get("error") == "", name


def test_generated_at_uses_injected_clock(seeded):
    data = dashboard.build_overview(now=NOW)
    assert data["generated_at"] == "2027-01-02 18:20:05"


def test_counts_are_ints_and_cost_is_float(seeded):
    data = dashboard.build_overview(now=NOW)
    for name, keys in (("archive", ("cases", "files", "analyzed")),
                       ("risk", ("total", "unrated")),
                       ("kernels", ("total",)),
                       ("trend", ("window_days", "total")),
                       ("review", ("total", "severe", "high", "medium", "reviewed", "stale")),
                       ("reports", ("pdfs", "attested", "legacy")),
                       ("api", ("active", "revoked", "used")),
                       ("batch", ("jobs", "active", "done", "interrupted", "failed_items")),
                       ("runtime", ("ready", "total"))):
        for key in keys:
            value = data[name][key]
            assert isinstance(value, int) and not isinstance(value, bool), (name, key, value)
    assert isinstance(data["api"]["est_cost"], float)
    assert isinstance(data["trend"]["buckets"][0]["count"], int)


def test_overview_is_json_serializable(seeded):
    data = dashboard.build_overview(now=NOW)
    text = json.dumps(data, ensure_ascii=False)
    assert json.loads(text)["generated_at"] == "2027-01-02 18:20:05"


def test_generated_at_defaults_to_now(seeded):
    data = dashboard.build_overview()
    assert len(data["generated_at"]) == 19
    datetime.strptime(data["generated_at"], "%Y-%m-%d %H:%M:%S")


# ================================================================ 3. 归档
def test_archive_counts_on_seeded(seeded):
    data = dashboard.build_overview(now=NOW)
    assert data["archive"] == {"ok": True, "error": "", "cases": 3, "files": 8, "analyzed": 7}


def test_archive_matches_independent_recount(seeded):
    """独立复算（不写死数字）：直接扫 case.json 与目录，和聚合结果逐项相等。"""
    root = seeded.root
    cases = 0
    files = 0
    analyzed = 0
    for case_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        cases += 1
        meta = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
        analyses = meta.get("analyses") or {}
        for item in case_dir.iterdir():
            if item.name == "case.json":
                continue
            files += 1
            if isinstance(analyses.get(item.name), dict):
                analyzed += 1
    data = dashboard.build_overview(now=NOW)
    assert data["archive"]["cases"] == cases
    assert data["archive"]["files"] == files
    assert data["archive"]["analyzed"] == analyzed


def test_archive_empty_uploads_is_zero_not_error(iso):
    data = dashboard.build_overview(now=NOW)
    assert data["archive"] == {"ok": True, "error": "", "cases": 0, "files": 0, "analyzed": 0}


def test_archive_analysis_for_deleted_file_not_counted(iso):
    """`analyses` 里指向已不存在文件的条目不计入 `analyzed`（以 `files[].analysis` 为准）。"""
    _write_case(iso.root, "default", ["a_20270101_100000_11111111.png"],
                analyses={"a_20270101_100000_11111111.png":
                          {"risk_level": "高", "kernel_used": "ui_unet"},
                          "gone_20270101_100000_22222222.png":
                          {"risk_level": "严重", "kernel_used": "ui_unet"}})
    data = dashboard.build_overview(now=NOW)
    assert data["archive"]["files"] == 1
    assert data["archive"]["analyzed"] == 1
    assert data["risk"]["buckets"] == [{"level": "低", "count": 0}, {"level": "轻度", "count": 0},
                                       {"level": "中", "count": 0}, {"level": "高", "count": 1},
                                       {"level": "严重", "count": 0}]


@pytest.mark.parametrize("raw", ["{", "", "[]", "null", '"text"', "123"])
def test_corrupt_case_meta_degrades_three_blocks(iso, raw):
    _write_case(iso.root, "broken", ["a_20270101_100000_11111111.png"], raw_meta=raw)
    data = dashboard.build_overview(now=NOW)
    for name in ("archive", "risk", "kernels"):
        assert data[name] == {"ok": False, "error": dashboard.BLOCK_ERROR}
    for name in ("trend", "review", "reports", "api", "batch", "runtime", "recent"):
        assert data[name]["ok"] is True, name


def test_bad_case_dir_name_degrades_three_blocks(iso):
    """目录名过不了 `sanitize_case_id` 往返 → `get_case` 无法寻址 → 整组如实降级。"""
    _write_case(iso.root, "Bad Dir", ["a_20270101_100000_11111111.png"])
    data = dashboard.build_overview(now=NOW)
    for name in ("archive", "risk", "kernels"):
        assert data[name] == {"ok": False, "error": dashboard.BLOCK_ERROR}


def test_list_cases_exception_degrades_archive_group(seeded, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("C:/secret/uploads/path")
    monkeypatch.setattr(storage, "list_cases", boom)
    data = dashboard.build_overview(now=NOW)
    for name in ("archive", "risk", "kernels"):
        assert data[name] == {"ok": False, "error": dashboard.BLOCK_ERROR}
    assert data["review"]["ok"] is True


def test_list_cases_success_false_degrades_archive_group(seeded, monkeypatch):
    monkeypatch.setattr(storage, "list_cases", lambda *a, **k: {"success": False, "message": "x"})
    data = dashboard.build_overview(now=NOW)
    for name in ("archive", "risk", "kernels"):
        assert data[name]["ok"] is False


def test_get_case_success_false_degrades_archive_group(seeded, monkeypatch):
    monkeypatch.setattr(storage, "get_case", lambda *a, **k: {"success": False, "message": "x"})
    data = dashboard.build_overview(now=NOW)
    for name in ("archive", "risk", "kernels"):
        assert data[name]["ok"] is False


# ================================================================ 4. 风险
def test_risk_buckets_on_seeded(seeded):
    """低1 / 轻度0 / 中2 / 高1 / 严重2，另有 1 条未落档（total + unrated == analyzed）。"""
    data = dashboard.build_overview(now=NOW)
    risk = data["risk"]
    assert risk["buckets"] == [
        {"level": "低", "count": 1}, {"level": "轻度", "count": 0},
        {"level": "中", "count": 2}, {"level": "高", "count": 1},
        {"level": "严重", "count": 2},
    ]
    assert risk["unrated"] == 1
    assert risk["total"] == sum(item["count"] for item in risk["buckets"]) == 6
    assert risk["total"] + risk["unrated"] == data["archive"]["analyzed"]


def test_risk_missing_tiers_filled_with_zero(iso):
    _write_case(iso.root, "default", ["a_20270101_100000_11111111.png"],
                analyses={"a_20270101_100000_11111111.png":
                          {"risk_level": "高", "kernel_used": "ui_unet"}})
    risk = dashboard.build_overview(now=NOW)["risk"]
    assert [item["level"] for item in risk["buckets"]] == ["低", "轻度", "中", "高", "严重"]
    assert [item["count"] for item in risk["buckets"]] == [0, 0, 0, 1, 0]
    assert risk["total"] == 1 and risk["unrated"] == 0


@pytest.mark.parametrize("level", ["未知", "unknown", "", None, 3, ["高"]])
def test_risk_unknown_level_goes_to_unrated(iso, level):
    _write_case(iso.root, "default", ["a_20270101_100000_11111111.png"],
                analyses={"a_20270101_100000_11111111.png":
                          {"risk_level": level, "kernel_used": "ui_unet"}})
    risk = dashboard.build_overview(now=NOW)["risk"]
    assert risk["total"] == 0
    assert risk["unrated"] == 1
    assert sum(item["count"] for item in risk["buckets"]) == 0


def test_all_unrated_keeps_total_zero(iso):
    _write_case(iso.root, "default", ["a_20270101_100000_11111111.png"],
                analyses={"a_20270101_100000_11111111.png":
                          {"risk_level": "外星档", "kernel_used": "ui_unet"}})
    data = dashboard.build_overview(now=NOW)
    assert data["risk"]["total"] == 0
    assert data["risk"]["unrated"] == data["archive"]["analyzed"] == 1


# ================================================================ 5. 内核
@pytest.mark.parametrize("provider,bucket", [
    ("ui_unet", "手机截图"),
    ("doc_unet", "文档与票据"),
    ("daily_image", "自然照片"),
    ("dfst", "自然照片（深度模型）"),
    ("traditional", "拼接与合成"),
    ("open_vmunet", "其他"),
    ("ai_generated", "其他"),
    ("auto", "其他"),
    ("", "其他"),
    (None, "其他"),
    (123, "其他"),
])
def test_kernel_provider_maps_to_six_buckets(iso, provider, bucket):
    _write_case(iso.root, "default", ["a_20270101_100000_11111111.png"],
                analyses={"a_20270101_100000_11111111.png":
                          {"risk_level": "高", "kernel_used": provider}})
    kernels = dashboard.build_overview(now=NOW)["kernels"]
    assert [item["label"] for item in kernels["buckets"]] == list(dashboard.KERNEL_BUCKETS)
    counts = {item["label"]: item["count"] for item in kernels["buckets"]}
    assert counts[bucket] == 1
    assert sum(counts.values()) == kernels["total"] == 1


def test_kernels_on_seeded(seeded):
    kernels = dashboard.build_overview(now=NOW)["kernels"]
    assert [(item["label"], item["count"]) for item in kernels["buckets"]] == [
        ("手机截图", 3), ("文档与票据", 0), ("自然照片", 1),
        ("自然照片（深度模型）", 1), ("拼接与合成", 1), ("其他", 1),
    ]
    assert kernels["total"] == 7


def test_kernels_total_equals_analyzed(seeded):
    data = dashboard.build_overview(now=NOW)
    assert data["kernels"]["total"] == data["archive"]["analyzed"]


def test_no_provider_keys_in_kernels_block(seeded):
    text = json.dumps(dashboard.build_overview(now=NOW)["kernels"], ensure_ascii=False)
    for provider in ("ui_unet", "doc_unet", "daily_image", "dfst", "open_vmunet",
                     "ai_generated", "traditional", "provider"):
        assert provider not in text


# ================================================================ 6. 趋势
def test_trend_window_shape(seeded):
    trend = dashboard.build_overview(now=NOW)["trend"]
    assert trend["window_days"] == 14
    assert trend["start"] == "2026-12-20"
    assert trend["end"] == TODAY
    dates = [item["date"] for item in trend["buckets"]]
    assert len(dates) == 14
    assert dates == sorted(dates)
    assert dates[0] == "2026-12-20" and dates[-1] == TODAY
    # 连续 14 天
    parsed = [datetime.strptime(d, "%Y-%m-%d").date() for d in dates]
    assert all((parsed[i + 1] - parsed[i]).days == 1 for i in range(13))


def test_trend_counts_on_seeded(seeded):
    """12-31 两条（ok + failed）、01-01 一条、01-02 一条；12-19 在窗口外不计。"""
    trend = dashboard.build_overview(now=NOW)["trend"]
    counts = {item["date"]: item["count"] for item in trend["buckets"]}
    assert counts["2026-12-31"] == 2
    assert counts["2027-01-01"] == 1
    assert counts[TODAY] == 1
    assert counts["2026-12-20"] == 0
    assert sum(counts.values()) == trend["total"] == 4


def test_trend_ignores_out_of_window_and_future_days(iso):
    records = [
        {"ts": "2026-12-19 23:59:59", "event": "analyze", "result": "ok"},
        {"ts": "2026-12-20 00:00:00", "event": "analyze", "result": "ok"},
        {"ts": "2027-01-03 00:00:00", "event": "analyze", "result": "ok"},
    ]
    _write_audit(iso.root, records)
    trend = dashboard.build_overview(now=NOW)["trend"]
    assert trend["total"] == 1
    assert trend["buckets"][0] == {"date": "2026-12-20", "count": 1}


def test_trend_counts_only_analyze_events(iso):
    records = [
        {"ts": "2027-01-01 10:00:00", "event": "upload", "result": "ok"},
        {"ts": "2027-01-01 10:01:00", "event": "review_add", "result": "added"},
        {"ts": "2027-01-01 10:02:00", "event": "report_generate", "result": "ok"},
        {"ts": "2027-01-01 10:03:00", "event": "analyze", "result": "failed"},
        {"ts": "2027-01-01 10:04:00", "event": "analyze", "result": "ok"},
    ]
    _write_audit(iso.root, records)
    trend = dashboard.build_overview(now=NOW)["trend"]
    assert trend["total"] == 2
    assert {item["date"]: item["count"] for item in trend["buckets"]}["2027-01-01"] == 2


def test_trend_failed_analyze_counts(iso):
    _write_audit(iso.root, [{"ts": "2027-01-02 09:00:00", "event": "analyze",
                             "result": "failed"}])
    assert dashboard.build_overview(now=NOW)["trend"]["total"] == 1


def test_trend_missing_log_is_zero_ok(iso):
    trend = dashboard.build_overview(now=NOW)["trend"]
    assert trend["ok"] is True and trend["total"] == 0
    assert len(trend["buckets"]) == 14
    assert all(item["count"] == 0 for item in trend["buckets"])
    assert dashboard.build_overview(now=NOW)["recent"] == {"ok": True, "error": "", "items": []}


@pytest.mark.parametrize("records", [None, []])
def test_trend_bad_lines_skipped_without_failing(iso, records):
    _write_audit(iso.root, records or [], extra_lines=AUDIT_BAD_LINES)
    trend = dashboard.build_overview(now=NOW)["trend"]
    assert trend["ok"] is True and trend["total"] == 0


def test_trend_truncates_to_max_audit_lines(iso, monkeypatch):
    """只保留最后 `MAX_AUDIT_LINES` 行（用 60 行缩放验证同一段切片逻辑；常量已单独锁 20000）。"""
    monkeypatch.setattr(dashboard, "MAX_AUDIT_LINES", 60)
    records = [{"ts": "2027-01-01 10:00:00", "event": "analyze", "result": "ok"}
               for _ in range(20)]
    records += [{"ts": "2027-01-02 10:00:00", "event": "analyze", "result": "ok"}
                for _ in range(60)]
    _write_audit(iso.root, records)
    trend = dashboard.build_overview(now=NOW)["trend"]
    counts = {item["date"]: item["count"] for item in trend["buckets"]}
    assert counts[TODAY] == 60        # 最后 60 行都是今日
    assert counts["2027-01-01"] == 0  # 更早的 20 行被丢
    assert trend["total"] == 60


def test_audit_tail_drops_partial_first_line(iso, monkeypatch):
    records = [
        {"ts": "2027-01-01 10:00:00", "event": "analyze", "result": "ok"},
        {"ts": "2027-01-01 11:00:00", "event": "analyze", "result": "ok"},
        {"ts": "2027-01-02 11:00:00", "event": "analyze", "result": "ok"},
    ]
    _write_audit(iso.root, records)
    last = json.dumps(records[-1], ensure_ascii=False).encode("utf-8")
    # 尾巴只够装最后一条 + 1 个换行 + 上一条的几个字节 → 首行是半截 JSON，必须整行丢掉
    monkeypatch.setattr(dashboard, "MAX_AUDIT_BYTES", len(last) + 6)
    trend = dashboard.build_overview(now=NOW)["trend"]
    assert trend["total"] == 1
    assert {item["date"]: item["count"] for item in trend["buckets"]}[TODAY] == 1


def test_trend_total_equals_sum_of_buckets(seeded):
    trend = dashboard.build_overview(now=NOW)["trend"]
    assert trend["total"] == sum(item["count"] for item in trend["buckets"])


def test_trend_is_local_date_of_ts_prefix(seeded):
    """日期取 `ts[:10]`（服务器本地时间的日期部分），不做时区换算。"""
    trend = dashboard.build_overview(now=NOW)["trend"]
    counts = {item["date"]: item["count"] for item in trend["buckets"]}
    assert counts["2026-12-31"] == 2  # "2026-12-31 10:00:00" / "2026-12-31 11:00:00"


def test_trend_ignores_records_with_bad_ts(iso):
    records = [{"ts": "", "event": "analyze"}, {"ts": 12345, "event": "analyze"},
               {"event": "analyze"}, {"ts": "2027-01-02", "event": "analyze"},
               {"ts": "2027-01-02 08:00:00", "event": "analyze", "result": "ok"}]
    _write_audit(iso.root, records)
    trend = dashboard.build_overview(now=NOW)["trend"]
    assert trend["total"] == 2   # "2027-01-02"（长度 10）与完整时间戳都算在今日


# ================================================================ 7. 待复核
def test_review_counts_on_seeded(seeded):
    data = dashboard.build_overview(now=NOW)
    assert data["review"] == {"ok": True, "error": "", "total": 7, "severe": 3, "high": 2,
                              "medium": 2, "reviewed": 1, "stale": 1}


def test_review_missing_queue_is_zero_ok(iso):
    assert dashboard.build_overview(now=NOW)["review"] == {
        "ok": True, "error": "", "total": 0, "severe": 0, "high": 0,
        "medium": 0, "reviewed": 0, "stale": 0}


@pytest.mark.parametrize("raw", ["{oops", "{}", '"text"', "123", "null"])
def test_review_corrupt_queue_degrades_block(iso, raw):
    (iso.root / review_store.QUEUE_NAME).write_text(raw, encoding="utf-8")
    block = dashboard.build_overview(now=NOW)["review"]
    assert block == {"ok": False, "error": dashboard.BLOCK_ERROR}


def test_review_list_items_success_false_degrades(seeded, monkeypatch):
    monkeypatch.setattr(review_store, "list_items", lambda *a, **k: {"success": False})
    assert dashboard.build_overview(now=NOW)["review"]["ok"] is False


def test_review_block_only_exposes_counts(seeded):
    block = dashboard.build_overview(now=NOW)["review"]
    assert set(block) == {"ok", "error", "total", "severe", "high", "medium", "reviewed", "stale"}
    text = json.dumps(block, ensure_ascii=False)
    for banned in ("original_name", "filename", "items", "score", "SECRET"):
        assert banned not in text


# ================================================================ 8. 报告
def test_reports_counts_on_seeded(seeded):
    assert dashboard.build_overview(now=NOW)["reports"] == {
        "ok": True, "error": "", "pdfs": 3, "attested": 1, "legacy": 2}


def test_reports_missing_dir_is_zero_ok(iso):
    import shutil
    shutil.rmtree(iso.out)
    assert dashboard.build_overview(now=NOW)["reports"] == {
        "ok": True, "error": "", "pdfs": 0, "attested": 0, "legacy": 0}


def test_reports_out_dir_keyword_injection(iso, tmp_path):
    custom = tmp_path / "custom_reports"
    custom.mkdir()
    (custom / "VL-20270102-153012-3efd03b4.pdf").write_bytes(b"%PDF-1.4\n")
    block = dashboard.build_overview(out_dir=custom, now=NOW)["reports"]
    assert block == {"ok": True, "error": "", "pdfs": 1, "attested": 0, "legacy": 1}


def test_reports_uses_monkeypatched_default_out_dir(iso, tmp_path, monkeypatch):
    alt = tmp_path / "alt_reports"
    alt.mkdir()
    for name in ("VL-20270102-153012-3efd03b4.pdf", "VL-20270102-153012-3efd03b4.json"):
        (alt / name).write_bytes(b"x")
    monkeypatch.setattr(report_attest, "DEFAULT_OUT_DIR", alt)
    block = dashboard.build_overview(now=NOW)["reports"]
    assert block == {"ok": True, "error": "", "pdfs": 1, "attested": 1, "legacy": 0}


def test_reports_ignores_stray_and_temp_files(iso):
    out = iso.out
    (out / "VL-20270102-153012-3efd03b4.pdf").write_bytes(b"%PDF-1.4\n")
    (out / "not-a-report.pdf").write_bytes(b"x")
    (out / "VL-20270102-153012-3efd03b4.txt").write_bytes(b"x")
    (out / ".VL-20270102-153012-3efd03b4.json.tmp").write_bytes(b"x")
    (out / "VL-20270102-153012-3efd03b4.json.tmp").write_bytes(b"x")
    (out / "subdir").mkdir()
    (out / "subdir" / "VL-20270102-153099-3efd03b4.pdf").write_bytes(b"%PDF-1.4\n")
    block = dashboard.build_overview(now=NOW)["reports"]
    assert block == {"ok": True, "error": "", "pdfs": 1, "attested": 0, "legacy": 1}


def test_reports_noimg_id_counted(iso):
    (iso.out / "VL-20270102-153012-noimg.pdf").write_bytes(b"%PDF-1.4\n")
    block = dashboard.build_overview(now=NOW)["reports"]
    assert block["pdfs"] == 1 and block["legacy"] == 1


def test_reports_path_is_file_degrades(iso, tmp_path):
    blocker = tmp_path / "is_a_file"
    blocker.write_bytes(b"x")
    block = dashboard.build_overview(out_dir=blocker, now=NOW)["reports"]
    assert block == {"ok": False, "error": dashboard.BLOCK_ERROR}


def test_reports_iterdir_error_degrades(seeded, monkeypatch):
    from pathlib import Path

    def boom(self):
        raise PermissionError("C:/secret/reports")

    monkeypatch.setattr(Path, "iterdir", boom)
    block = dashboard.build_overview(now=NOW)["reports"]
    assert block == {"ok": False, "error": dashboard.BLOCK_ERROR}


def test_reports_block_only_three_counts(seeded):
    block = dashboard.build_overview(now=NOW)["reports"]
    assert set(block) == {"ok", "error", "pdfs", "attested", "legacy"}


# ================================================================ 9. API 密钥
def test_api_summary_on_seeded(seeded):
    block = dashboard.build_overview(now=NOW)["api"]
    assert block["ok"] is True and block["error"] == ""
    assert block["period"] == api_keys.current_period()
    assert block["active"] == 1
    assert block["revoked"] == 1
    assert block["used"] == 7
    assert block["est_cost"] == api_keys.est_cost("metered", 7)
    assert isinstance(block["est_cost"], float)


def test_api_missing_store_is_zero_ok(iso):
    block = dashboard.build_overview(now=NOW)["api"]
    assert block["ok"] is True
    assert (block["active"], block["revoked"], block["used"], block["est_cost"]) == (0, 0, 0, 0.0)
    assert block["period"] == api_keys.current_period()


@pytest.mark.parametrize("raw", ["{oops", '{"keys": "x"}', "[]", '{"version":1}'])
def test_api_corrupt_store_degrades_block(iso, raw):
    (iso.root / api_keys.STORE_NAME).write_text(raw, encoding="utf-8")
    block = dashboard.build_overview(now=NOW)["api"]
    assert block == {"ok": False, "error": dashboard.BLOCK_ERROR}


def test_api_block_does_not_pass_through_store_message(iso):
    (iso.root / api_keys.STORE_NAME).write_text("{oops", encoding="utf-8")
    text = json.dumps(dashboard.build_overview(now=NOW)["api"], ensure_ascii=False)
    assert api_keys.MSG_STORE_UNAVAILABLE not in text
    assert "密钥" not in text


def test_api_block_has_no_secret_fields(seeded):
    block = dashboard.build_overview(now=NOW)["api"]
    assert set(block) == {"ok", "error", "period", "active", "revoked", "used", "est_cost"}
    text = json.dumps(block, ensure_ascii=False)
    for banned in ("key_hash", "prefix", "vlk_", "SECRETHASH", "abcd1234", "id"):
        assert banned not in text, banned


def test_api_list_keys_success_false_degrades(seeded, monkeypatch):
    monkeypatch.setattr(api_keys, "list_keys", lambda *a, **k: {"success": False, "message": "x"})
    assert dashboard.build_overview(now=NOW)["api"] == {
        "ok": False, "error": dashboard.BLOCK_ERROR}


def test_api_list_keys_exception_degrades(seeded, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("C:/secret/keys.json")
    monkeypatch.setattr(api_keys, "list_keys", boom)
    assert dashboard.build_overview(now=NOW)["api"]["ok"] is False


# ================================================================ 10. 批次
def test_batch_counts_on_seeded(seeded):
    assert dashboard.build_overview(now=NOW)["batch"] == {
        "ok": True, "error": "", "jobs": 2, "active": 0, "done": 1,
        "interrupted": 1, "failed_items": 1}


def test_batch_missing_store_is_zero_ok(iso):
    assert dashboard.build_overview(now=NOW)["batch"] == {
        "ok": True, "error": "", "jobs": 0, "active": 0, "done": 0,
        "interrupted": 0, "failed_items": 0}


@pytest.mark.parametrize("raw", ["{oops", "[]", '{"jobs": "x"}', '{"version":1,"jobs":[1]}'])
def test_batch_corrupt_store_degrades_block(iso, raw):
    (iso.root / batch_jobs.JOBS_NAME).write_text(raw, encoding="utf-8")
    assert dashboard.build_overview(now=NOW)["batch"] == {
        "ok": False, "error": dashboard.BLOCK_ERROR}


def test_batch_active_counts_queued_and_running(iso, monkeypatch):
    """`queued` / `running` 计入 active（把它们放进本进程 `_ACTIVE` 以免被中断校正改写）。"""
    jobs = [
        {"job_id": "b_20270101_100000_aaaa", "state": "queued", "kernel": "auto",
         "case_id": "default", "created_at": "2027-01-01 10:00:00", "items": []},
        {"job_id": "b_20270101_100001_bbbb", "state": "running", "kernel": "auto",
         "case_id": "default", "created_at": "2027-01-01 10:00:01",
         "items": [{"index": 1, "state": "running"}, {"index": 2, "state": "failed"}]},
    ]
    (iso.root / batch_jobs.JOBS_NAME).write_text(
        json.dumps({"version": 1, "jobs": jobs}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(batch_jobs, "_ACTIVE", {"b_20270101_100000_aaaa",
                                                "b_20270101_100001_bbbb"})
    block = dashboard.build_overview(now=NOW)["batch"]
    assert block == {"ok": True, "error": "", "jobs": 2, "active": 2, "done": 0,
                     "interrupted": 0, "failed_items": 1}


def test_batch_list_jobs_success_false_degrades(seeded, monkeypatch):
    monkeypatch.setattr(batch_jobs, "list_jobs", lambda *a, **k: {"success": False})
    assert dashboard.build_overview(now=NOW)["batch"]["ok"] is False


def test_batch_block_only_counts(seeded):
    block = dashboard.build_overview(now=NOW)["batch"]
    assert set(block) == {"ok", "error", "jobs", "active", "done", "interrupted",
                          "failed_items"}


# ================================================================ 11. 内核就绪
def test_runtime_counts_available_only(seeded):
    block = dashboard.build_overview(now=NOW)["runtime"]
    assert block == {"ok": True, "error": "", "ready": 2, "total": 3}


def test_runtime_empty_list_is_zero_ok(iso, monkeypatch):
    monkeypatch.setattr(analysis, "kernels_status", lambda: [])
    assert dashboard.build_overview(now=NOW)["runtime"] == {
        "ok": True, "error": "", "ready": 0, "total": 0}


def test_runtime_exception_degrades_block(seeded, monkeypatch):
    def boom():
        raise RuntimeError("C:/secret/kernels")
    monkeypatch.setattr(analysis, "kernels_status", boom)
    assert dashboard.build_overview(now=NOW)["runtime"] == {
        "ok": False, "error": dashboard.BLOCK_ERROR}


def test_runtime_block_does_not_leak_note_or_provider(seeded):
    block = dashboard.build_overview(now=NOW)["runtime"]
    assert set(block) == {"ok", "error", "ready", "total"}
    text = json.dumps(block, ensure_ascii=False)
    for banned in ("note", "scope_note", "provider", "ui_unet", "label"):
        assert banned not in text


def test_runtime_ignores_non_true_available_values(iso, monkeypatch):
    monkeypatch.setattr(analysis, "kernels_status", lambda: [
        {"provider": "a", "available": True}, {"provider": "b", "available": 1},
        {"provider": "c", "available": "yes"}, {"provider": "d"}, "not-a-dict",
    ])
    block = dashboard.build_overview(now=NOW)["runtime"]
    assert block["ready"] == 1 and block["total"] == 5


def test_runtime_real_kernels_status_is_mapped_not_hardcoded(iso):
    """C1：不写死 7/7 —— 断言 `ready == sum(available is True)`、`total == len(...)`。"""
    items = analysis.kernels_status()
    assert isinstance(items, list) and items, "本机应能读到内核清单"
    expected_ready = sum(1 for it in items if isinstance(it, dict) and it.get("available") is True)
    block = dashboard.build_overview(now=NOW)["runtime"]
    assert block["ok"] is True
    assert block["total"] == len(items)
    assert block["ready"] == expected_ready
    assert 0 <= block["ready"] <= block["total"]


def test_runtime_does_not_call_selfcheck(seeded, monkeypatch):
    """C2：不调 `selfcheck.build_status()`（避免把整份环境自检拖进首请求）。"""
    from app.services import selfcheck

    def boom(*args, **kwargs):
        raise AssertionError("看板不得调用 selfcheck.build_status")

    monkeypatch.setattr(selfcheck, "build_status", boom)
    block = dashboard.build_overview(now=NOW)["runtime"]
    assert block["ok"] is True


# ================================================================ 12. 最近操作
def test_recent_items_on_seeded(seeded):
    items = dashboard.build_overview(now=NOW)["recent"]["items"]
    assert len(items) == 8
    assert [it["event"] for it in items] == [
        "分析", "其他事件", "生成报告", "生成报告", "复核降档",
        "移出待复核", "人工复核", "加入待复核"]
    assert items[0]["result"] == "成功"
    assert items[1]["event"] == "其他事件" and items[1]["result"] == "已记录"
    assert [it["result"] for it in items[2:]] == ["无变化", "标记失效", "移出",
                                                  "移除", "更新", "新增"]


def test_recent_items_are_newest_first(seeded):
    items = dashboard.build_overview(now=NOW)["recent"]["items"]
    assert items[0]["ts"] == "2027-01-02 12:00:00"
    assert [it["ts"] for it in items] == sorted([it["ts"] for it in items], reverse=True)


def test_recent_item_shape_is_exactly_five_keys(seeded):
    items = dashboard.build_overview(now=NOW)["recent"]["items"]
    for it in items:
        assert set(it) == {"ts", "event", "result", "target", "case"}


def test_recent_empty_case_id_stays_empty(seeded):
    items = dashboard.build_overview(now=NOW)["recent"]["items"]
    mystery = [it for it in items if it["event"] == "其他事件"][0]
    assert mystery["case"] == ""


def test_recent_target_is_masked_tail(seeded):
    import re
    items = dashboard.build_overview(now=NOW)["recent"]["items"]
    pattern = re.compile(r"^…_[0-9]{8}_[0-9]{6}_[0-9a-f]{8}\.[a-z]+$")
    assert items[0]["target"] == "…_20270102_120000_cccccccc.png"
    assert pattern.match(items[0]["target"])
    for it in items:
        assert pattern.match(it["target"]) or it["target"] == "—"


def test_recent_hides_original_filename_stem(seeded):
    text = json.dumps(dashboard.build_overview(now=NOW)["recent"], ensure_ascii=False)
    assert "屏幕截图" not in text
    assert "215955" not in text


def test_recent_limit_is_eight(iso):
    records = [{"ts": "2027-01-02 10:%02d:%02d" % (i // 60, i % 60), "event": "upload",
                "result": "ok", "filename": "f_20270102_100000_%08d.png" % i}
               for i in range(30)]
    _write_audit(iso.root, records)
    items = dashboard.build_overview(now=NOW)["recent"]["items"]
    assert len(items) == 8
    assert items[0]["ts"] == "2027-01-02 10:00:29"
    assert items[-1]["ts"] == "2027-01-02 10:00:22"


def test_recent_skips_lines_without_ts(iso):
    records = [{"event": "upload", "result": "ok"}, {"ts": "", "event": "upload"},
               {"ts": "2027-01-02 10:00:00", "event": "upload", "result": "ok"}]
    _write_audit(iso.root, records)
    items = dashboard.build_overview(now=NOW)["recent"]["items"]
    assert len(items) == 1 and items[0]["ts"] == "2027-01-02 10:00:00"


def test_recent_sanitizes_case_id(iso):
    _write_audit(iso.root, [{"ts": "2027-01-02 10:00:00", "event": "upload", "result": "ok",
                             "case_id": "../evil case<script>", "filename": ""}])
    items = dashboard.build_overview(now=NOW)["recent"]["items"]
    assert items[0]["case"] == "evilcasescript"
    assert items[0]["target"] == "—"


def test_recent_unknown_event_and_result_do_not_echo(iso):
    _write_audit(iso.root, [{"ts": "2027-01-02 10:00:00", "event": "SECRET_EVENT",
                             "result": "SECRET_RESULT"}])
    text = json.dumps(dashboard.build_overview(now=NOW)["recent"], ensure_ascii=False)
    assert "SECRET" not in text
    items = dashboard.build_overview(now=NOW)["recent"]["items"]
    assert items[0]["event"] == "其他事件" and items[0]["result"] == "已记录"


@pytest.mark.parametrize("event,text", sorted(dashboard.EVENT_TEXT.items()))
def test_event_text_mapping(iso, event, text):
    _write_audit(iso.root, [{"ts": "2027-01-02 10:00:00", "event": event, "result": "ok"}])
    assert dashboard.build_overview(now=NOW)["recent"]["items"][0]["event"] == text


@pytest.mark.parametrize("result,text", sorted(dashboard.RESULT_TEXT.items()))
def test_result_text_mapping(iso, result, text):
    _write_audit(iso.root, [{"ts": "2027-01-02 10:00:00", "event": "upload", "result": result}])
    assert dashboard.build_overview(now=NOW)["recent"]["items"][0]["result"] == text


# ================================================================ 13. 归档名脱敏
@pytest.mark.parametrize("raw,expected", [
    ("a_20270101_230021_cc3fc7de.png", "…_20270101_230021_cc3fc7de.png"),
    ("屏幕截图2026-12-07215544_20270101_230021_cc3fc7de.png",
     "…_20270101_230021_cc3fc7de.png"),
    ("…_20270101_230021_cc3fc7de.png", "…_20270101_230021_cc3fc7de.png"),  # 幂等
    ("x_y.png", "—"),
    ("", "—"),
    (None, "—"),
    ("abc", "—"),
    ("a__b_c", "—"),
    ("   ", "—"),
    ("屏幕截图 2026-12-07 215955_20270102_101010_ab12cd34.png",
     "…_20270102_101010_ab12cd34.png"),
])
def test_mask_archive_name(raw, expected):
    assert dashboard.mask_archive_name(raw) == expected


def test_mask_archive_name_is_idempotent_and_hides_stem():
    masked = dashboard.mask_archive_name("屏幕截图 2026-12-07 215955_20270102_101010_ab12cd34.png")
    assert dashboard.mask_archive_name(masked) == masked
    assert "屏幕截图" not in masked and "215955" not in masked


# ================================================================ 14. 逐块容错
def _break(monkeypatch, kind):
    """按 kind 打断某一个来源（覆盖「抛异常」与「返回 success:false」两类）。"""
    def raise_runtime(*args, **kwargs):
        raise RuntimeError("C:/secret/boom")

    if kind == "storage.list_cases.raises":
        monkeypatch.setattr(storage, "list_cases", raise_runtime)
    elif kind == "storage.list_cases.success_false":
        monkeypatch.setattr(storage, "list_cases", lambda *a, **k: {"success": False})
    elif kind == "review.list_items.raises":
        monkeypatch.setattr(review_store, "list_items", raise_runtime)
    elif kind == "review.list_items.success_false":
        monkeypatch.setattr(review_store, "list_items", lambda *a, **k: {"success": False})
    elif kind == "api_keys.list_keys.raises":
        monkeypatch.setattr(api_keys, "list_keys", raise_runtime)
    elif kind == "api_keys.list_keys.success_false":
        monkeypatch.setattr(api_keys, "list_keys", lambda *a, **k: {"success": False})
    elif kind == "batch_jobs.list_jobs.raises":
        monkeypatch.setattr(batch_jobs, "list_jobs", raise_runtime)
    elif kind == "batch_jobs.list_jobs.success_false":
        monkeypatch.setattr(batch_jobs, "list_jobs", lambda *a, **k: {"success": False})
    elif kind == "report_attest._dir.raises":
        monkeypatch.setattr(report_attest, "_dir", raise_runtime)
    elif kind == "analysis.kernels_status.raises":
        monkeypatch.setattr(analysis, "kernels_status", raise_runtime)
    elif kind == "audit_log.log_path.raises":
        def boom(*args, **kwargs):
            raise PermissionError("C:/secret/_audit.log")
        monkeypatch.setattr(audit_log, "log_path", boom)
    else:  # pragma: no cover —— 参数表写错时立刻报出来
        raise AssertionError(kind)


@pytest.mark.parametrize("kind,bad_blocks", [
    ("storage.list_cases.raises", ("archive", "risk", "kernels")),
    ("storage.list_cases.success_false", ("archive", "risk", "kernels")),
    ("review.list_items.raises", ("review",)),
    ("review.list_items.success_false", ("review",)),
    ("api_keys.list_keys.raises", ("api",)),
    ("api_keys.list_keys.success_false", ("api",)),
    ("batch_jobs.list_jobs.raises", ("batch",)),
    ("batch_jobs.list_jobs.success_false", ("batch",)),
    ("report_attest._dir.raises", ("reports",)),
    ("analysis.kernels_status.raises", ("runtime",)),
    ("audit_log.log_path.raises", ("trend", "recent")),
])
def test_single_source_failure_only_degrades_its_blocks(seeded, monkeypatch, kind, bad_blocks):
    baseline = dashboard.build_overview(now=NOW)
    _break(monkeypatch, kind)
    result = dashboard.build_overview(now=NOW)
    for name in bad_blocks:
        assert result[name] == {"ok": False, "error": dashboard.BLOCK_ERROR}, name
    for name in ALL_BLOCKS:
        if name in bad_blocks:
            continue
        assert result[name] == baseline[name], name
        assert result[name]["ok"] is True, name
    assert result["generated_at"] == baseline["generated_at"]


def test_block_helper_returns_only_ok_and_error_on_failure():
    def boom():
        raise PermissionError("C:/secret/x")

    out = dashboard._block("demo", boom)
    assert out == {"ok": False, "error": dashboard.BLOCK_ERROR}


def test_block_helper_merges_data_on_success():
    assert dashboard._block("demo", lambda: {"a": 1}) == {"ok": True, "error": "", "a": 1}


def test_block_helper_logs_only_name_and_exception_class(caplog):
    def boom():
        raise PermissionError("C:/secret/uploads/leak")

    with caplog.at_level(logging.WARNING, logger=dashboard.log.name):
        dashboard._block("demo-block", boom)
    text = caplog.text
    assert "demo-block" in text
    assert "PermissionError" in text
    assert "C:/secret" not in text and "uploads" not in text


def test_shared_helper_swallows_and_reports(caplog):
    def boom():
        raise OSError("C:/secret/shared")

    with caplog.at_level(logging.WARNING, logger=dashboard.log.name):
        ok, value = dashboard._shared(boom)
    assert ok is False and value is None
    assert "OSError" in caplog.text
    assert "C:/secret" not in caplog.text


# ================================================================ 15. 零态
def test_empty_fixture_shape_is_all_ok_and_zero(empty):
    data = dashboard.build_overview(now=NOW)
    assert list(data) == TOP_KEYS
    for name in ALL_BLOCKS:
        assert data[name]["ok"] is True, name
        assert data[name]["error"] == "", name
    assert (data["archive"]["cases"], data["archive"]["files"], data["archive"]["analyzed"]) == (0, 0, 0)
    assert data["risk"]["total"] == 0 and data["risk"]["unrated"] == 0
    assert len(data["risk"]["buckets"]) == 5
    assert [item["count"] for item in data["risk"]["buckets"]] == [0, 0, 0, 0, 0]
    assert data["kernels"]["total"] == 0 and len(data["kernels"]["buckets"]) == 6
    assert [item["count"] for item in data["kernels"]["buckets"]] == [0] * 6
    assert data["trend"]["total"] == 0 and len(data["trend"]["buckets"]) == 14
    assert data["trend"]["start"] == "2026-12-20" and data["trend"]["end"] == TODAY
    assert (data["review"]["total"], data["review"]["severe"]) == (0, 0)
    assert (data["reports"]["pdfs"], data["reports"]["attested"], data["reports"]["legacy"]) == (0, 0, 0)
    assert (data["api"]["active"], data["api"]["revoked"], data["api"]["used"]) == (0, 0, 0)
    assert data["api"]["est_cost"] == 0.0
    assert (data["batch"]["jobs"], data["batch"]["done"]) == (0, 0)
    assert data["recent"]["items"] == []


def test_empty_fixture_runtime_zero_shape(empty, monkeypatch):
    monkeypatch.setattr(analysis, "kernels_status", lambda: [])
    runtime = dashboard.build_overview(now=NOW)["runtime"]
    assert runtime == {"ok": True, "error": "", "ready": 0, "total": 0}


# ================================================================ 16. 隐私
BANNED_IN_OUTPUT = (
    "key_hash", "prefix", "vlk_", "actor", "127.0.0.1", "localhost", "uploads/",
    "outputs/", "reports/", "C:\\", "F:\\", "saved_path", "original_name",
    "params_nondefault", "params_used", "batch_job", "detail", "kernel_used",
    "ui_unet", "doc_unet", "daily_image", "dfst", "open_vmunet", "ai_generated",
    "traditional", "SECRET", "屏幕截图", "SCORE", "conclusion", "reviewer",
)


def test_response_text_has_no_private_tokens(seeded):
    text = json.dumps(dashboard.build_overview(now=NOW), ensure_ascii=False)
    hits = [token for token in BANNED_IN_OUTPUT if token in text]
    assert not hits, hits


def test_response_text_has_no_absolute_paths(seeded):
    text = json.dumps(dashboard.build_overview(now=NOW), ensure_ascii=False)
    assert str(seeded.tmp) not in text
    assert str(seeded.root) not in text
    assert str(seeded.out) not in text


def test_failure_paths_do_not_echo_exception_text(seeded, monkeypatch):
    def boom(*args, **kwargs):
        raise PermissionError("C:/secret/uploads/leak")

    monkeypatch.setattr(api_keys, "list_keys", boom)
    text = json.dumps(dashboard.build_overview(now=NOW), ensure_ascii=False)
    assert "secret" not in text and "PermissionError" not in text


def test_broken_store_failure_response_has_no_path(iso):
    (iso.root / api_keys.STORE_NAME).write_text("{oops", encoding="utf-8")
    data = dashboard.build_overview(now=NOW)
    text = json.dumps(data, ensure_ascii=False)
    assert str(iso.root) not in text
    assert "密钥" not in text


# ================================================================ 17. 无副作用
def test_build_overview_does_not_touch_any_file(seeded):
    before = _snapshot(seeded.root, seeded.out)
    audit_lines_before = (seeded.root / "_audit.log").read_text(encoding="utf-8").count("\n")
    dashboard.build_overview(now=NOW)
    dashboard.build_overview(now=NOW)
    after = _snapshot(seeded.root, seeded.out)
    assert after == before
    assert (seeded.root / "_audit.log").read_text(encoding="utf-8").count("\n") == audit_lines_before


def test_build_overview_is_idempotent(seeded):
    first = dashboard.build_overview(now=NOW)
    second = dashboard.build_overview(now=NOW)
    assert first == second


def test_locks_and_lists_unchanged_on_empty_fixture(empty):
    """空夹具：预建 3 个锁文件后，读一次不得新增任何文件（锁不再被改写）。"""
    before = _snapshot(empty.root, empty.out)
    dashboard.build_overview(now=NOW)
    assert _snapshot(empty.root, empty.out) == before


def test_audit_record_never_called(seeded, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("看板不得写审计")

    monkeypatch.setattr(audit_log, "record", boom)
    monkeypatch.setattr(audit_log, "record_http", boom)
    assert dashboard.build_overview(now=NOW)["trend"]["ok"] is True


# ================================================================ 18. 只读入口
def test_service_module_does_not_import_flask():
    import ast
    from pathlib import Path

    src = Path(dashboard.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("flask"), alias.name
        elif isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("flask"), node.module


def test_service_uses_public_read_entries(monkeypatch, seeded):
    """只走公开读入口：写函数一律不得被调用。"""
    def boom(*args, **kwargs):
        raise AssertionError("看板不得调用写入口")

    for module, names in (
        (storage, ("record_analysis", "handle_upload", "create_case")),
        (review_store, ("add_item", "remove_item", "record_review", "retire_item", "sync_item")),
        (api_keys, ("create_key", "revoke_key", "delete_key", "charge", "authenticate")),
        (batch_jobs, ("submit_job", "process_pending", "export_csv")),
        (report_attest, ("write_record", "verify_report")),
        (audit_log, ("record", "record_http", "tail")),
    ):
        for name in names:
            assert hasattr(module, name), (module.__name__, name)
            monkeypatch.setattr(module, name, boom)
    data = dashboard.build_overview(now=NOW)
    for name in ALL_BLOCKS:
        assert data[name]["ok"] is True, name
