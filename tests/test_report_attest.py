# -*- coding: utf-8 -*-
"""存证记录与核验服务（`app/services/report_attest.py`）测试。

覆盖：编号规范化、文件名清洗、生成即落存证记录（sha256/size 与返回值同源、data 键不变）、
原子写与写失败容错、读取三态（ok / absent / corrupt）、判定矩阵（PRD §3.3 全组合）、
错误消息逐字、出口白名单与隐私扫描。
所有用例都把目录注入到 `tmp_path`，不碰仓库 `outputs/`。
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from app.services import report_attest as attest
from app.services import report_generator as rg

SHA_A = "3efd03b4" + "0" * 56
SHA_B = "ab12cd34" + "1" * 56

NO_PRIVATE = ("uploads/", "outputs/", "case_id", "saved_path", "/media/", "download_url", "reports/")


# ------------------------------------------------------------------ 夹具 / 工具
def _analysis(**final_overrides) -> dict:
    final = {
        "score": 87, "status": "ok", "risk_level": "高", "risk_text": "高风险",
        "conclusion": "检测到可疑区域，建议人工复核。", "evidence_conflict": False,
        "mode": "deep", "source": "live",
        "reading": {"usability": "usable", "headline": "检测到可疑区域，建议人工复核。",
                    "next_step": "请人工复核。", "limits": [], "basis": []},
    }
    final.update(final_overrides)
    return {
        "image": {
            "filename": "借款截图_20270102_153012_3efd03b4.png",
            "original_name": "借款截图.png",
            "sha256": SHA_A,
            "size": 23743,
            "case_id": "c001",
        },
        "final": final,
        "deep": {"provider": "open_vmunet", "status": "ok", "score": 90.0, "source": "live"},
        "traditional": {"provider": "traditional", "status": "ok", "score": 60.0, "source": "live"},
        "kernel_used": "ui_unet",
    }


@pytest.fixture
def out_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(attest, "DEFAULT_OUT_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def report(out_dir):
    res = rg.generate_report(_analysis(), out_dir=out_dir,
                             generated_at=datetime(2027, 1, 2, 15, 30, 12))
    assert res["success"], res
    return res["data"]


def _rec_path(out_dir: Path, rid: str) -> Path:
    return out_dir / ("%s.json" % rid)


def _pdf_path(report: dict) -> Path:
    return Path(report["path"])


# ------------------------------------------------------------------ 编号规范化
def test_normalize_accepts_hex_id():
    assert attest.normalize_report_id("VL-20270102-153012-3efd03b4") == "VL-20270102-153012-3efd03b4"


def test_normalize_accepts_noimg_id():
    assert attest.normalize_report_id("VL-20270102-153012-noimg") == "VL-20270102-153012-noimg"


def test_normalize_trims_whitespace():
    assert attest.normalize_report_id("  VL-20270102-153012-3efd03b4 \n") == "VL-20270102-153012-3efd03b4"


def test_normalize_uppercases_prefix_and_lowercases_suffix():
    got = attest.normalize_report_id("vl-20270102-153012-3EFD03B4")
    assert got == "VL-20270102-153012-3efd03b4"


def test_normalize_noimg_uppercase_suffix():
    assert attest.normalize_report_id("vl-20270102-153012-NOIMG") == "VL-20270102-153012-noimg"


def test_normalize_is_idempotent():
    once = attest.normalize_report_id("vl-20270102-153012-3EFD03B4")
    assert attest.normalize_report_id(once) == once


@pytest.mark.parametrize("bad", [
    "", "   ", "../x", "VL-2027-1", "VL-20270102-153012-zzzzzzzz",
    "VL-20270102-153012-3efd03b4a", "VL-20270102-153012-3efd03b4-extra",
    "VL-20270102-153012-3efd03 b4", "VL-2027O102-153012-3efd03b4",
    "VL-20270102-153012-noimgg", "20270102-153012-3efd03b4",
])
def test_normalize_rejects_invalid_ids(bad):
    assert attest.normalize_report_id(bad) is None


@pytest.mark.parametrize("bad", [None, 123, {"a": 1}, ["VL-20270102-153012-3efd03b4"]])
def test_normalize_rejects_non_strings(bad):
    assert attest.normalize_report_id(bad) is None


def test_normalize_rejects_overlong_input():
    assert attest.normalize_report_id("VL-" + "9" * 80) is None


# ------------------------------------------------------------------ 文件名清洗
def test_sanitize_takes_basename_posix():
    assert attest.sanitize_file_name("a/b/c/借款截图.png") == "借款截图.png"


def test_sanitize_takes_basename_windows():
    assert attest.sanitize_file_name(r"C:\Users\x\Desktop\借款截图.png") == "借款截图.png"


def test_sanitize_strips_control_chars():
    assert attest.sanitize_file_name("借款\x00截图\n.png") == "借款截图.png"


def test_sanitize_truncates_to_80_chars():
    got = attest.sanitize_file_name("长" * 200 + ".png")
    assert len(got) == 80
    assert got.endswith("…")


@pytest.mark.parametrize("bad", ["", "   ", "///", None, 123, "dir/"])
def test_sanitize_returns_none_for_empty_and_non_str(bad):
    assert attest.sanitize_file_name(bad) is None


# ------------------------------------------------------------------ 生成即落记录
def test_generate_report_writes_record_schema(out_dir, report):
    path = _rec_path(out_dir, report["report_id"])
    assert path.is_file()
    rec = json.loads(path.read_text(encoding="utf-8"))
    assert tuple(rec.keys()) == attest.RECORD_KEYS
    assert rec["v"] == 1
    assert rec["report_id"] == report["report_id"]
    assert rec["generated_at"] == "2027-01-02 15:30:12"
    assert rec["file_name"] == "借款截图_20270102_153012_3efd03b4.png"
    assert rec["image_sha256"] == SHA_A
    assert rec["score"] == 87
    assert rec["risk_level"] == "高"
    assert rec["risk_text"] == "高风险"
    assert rec["kernel_used"] == "ui_unet"
    assert rec["kernel_label"] == "手机截图"
    assert rec["reading_usability"] == "usable"
    assert rec["reading_headline"] == "检测到可疑区域，建议人工复核。"


def test_record_sha_and_size_match_generate_return(out_dir, report):
    rec = json.loads(_rec_path(out_dir, report["report_id"]).read_text(encoding="utf-8"))
    assert rec["sha256"] == report["sha256"]
    assert rec["size"] == report["size"]
    assert rec["size"] == len(_pdf_path(report).read_bytes())


def test_generate_report_data_keys_unchanged(report):
    assert set(report.keys()) == {
        "report_id", "path", "filename", "size", "sha256", "generated_at",
    }


def test_payload_record_excludes_hash_size_recorded_at():
    payload = rg.build_report_payload(_analysis(), generated_at=datetime(2027, 1, 2, 15, 30, 12))
    rec = payload["record"]
    for key in ("sha256", "size", "recorded_at"):
        assert key not in rec


def test_noimg_report_has_null_image_sha_and_noimg_id(out_dir):
    analysis = _analysis()
    analysis.pop("image")
    res = rg.generate_report(analysis, out_dir=out_dir,
                             generated_at=datetime(2027, 1, 2, 15, 30, 12))
    assert res["success"]
    rid = res["data"]["report_id"]
    assert rid.endswith("-noimg")
    rec = json.loads(_rec_path(out_dir, rid).read_text(encoding="utf-8"))
    assert rec["image_sha256"] is None
    assert rec["file_name"] is None
    assert attest.normalize_report_id(rid) == rid


def test_uppercase_image_sha_yields_lowercase_stem(out_dir):
    analysis = _analysis()
    analysis["image"] = dict(analysis["image"], sha256="AB12CD34" + "0" * 56)
    res = rg.generate_report(analysis, out_dir=out_dir,
                             generated_at=datetime(2027, 1, 2, 15, 30, 12))
    rid = res["data"]["report_id"]
    assert rid.endswith("-ab12cd34")
    assert attest.normalize_report_id(rid) == rid
    assert _rec_path(out_dir, rid).is_file()


def test_reading_without_headline_records_nulls(out_dir):
    analysis = _analysis()
    analysis["final"] = dict(analysis["final"], reading={})
    res = rg.generate_report(analysis, out_dir=out_dir,
                             generated_at=datetime(2027, 1, 2, 15, 30, 12))
    rec = json.loads(_rec_path(out_dir, res["data"]["report_id"]).read_text(encoding="utf-8"))
    assert rec["reading_usability"] is None
    assert rec["reading_headline"] is None


# ------------------------------------------------------------------ 原子写与容错
def test_write_record_leaves_no_tmp_file(out_dir):
    rid = "VL-20270102-153012-3efd03b4"
    ok = attest.write_record(rid, {"report_id": rid, "sha256": "a" * 64, "size": 10}, out_dir=out_dir)
    assert ok is True
    names = sorted(p.name for p in out_dir.iterdir())
    assert names == ["%s.json" % rid]


def test_write_record_overwrites_existing(out_dir):
    rid = "VL-20270102-153012-3efd03b4"
    assert attest.write_record(rid, {"sha256": "a" * 64, "size": 1}, out_dir=out_dir) is True
    assert attest.write_record(rid, {"sha256": "b" * 64, "size": 2}, out_dir=out_dir) is True
    rec = json.loads(_rec_path(out_dir, rid).read_text(encoding="utf-8"))
    assert rec["sha256"] == "b" * 64
    assert rec["size"] == 2


def test_write_record_never_raises_on_replace_failure(out_dir, monkeypatch):
    rid = "VL-20270102-153012-3efd03b4"

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(attest.os, "replace", boom)
    assert attest.write_record(rid, {"sha256": "a" * 64, "size": 1}, out_dir=out_dir) is False
    assert not any(p.name.endswith(".tmp") for p in out_dir.iterdir())
    assert not _rec_path(out_dir, rid).exists()


@pytest.mark.parametrize("bad_id", ["", "../x", "VL-2027-1", "VL-20270102-153012-3efd03b4/../x", None])
def test_write_record_rejects_invalid_id(out_dir, bad_id):
    assert attest.write_record(bad_id, {"sha256": "a" * 64}, out_dir=out_dir) is False


def test_write_record_whitelists_keys(out_dir):
    rid = "VL-20270102-153012-3efd03b4"
    rec = {
        "report_id": rid, "sha256": "a" * 64, "size": 12,
        "saved_path": "C:/secret/uploads/x.png", "case_id": "c001",
        "path": "/abs/outputs/reports/x.pdf", "kernel_used": "ui_unet",
        "extra": "drop me",
    }
    assert attest.write_record(rid, rec, out_dir=out_dir) is True
    raw = _rec_path(out_dir, rid).read_text(encoding="utf-8")
    stored = json.loads(raw)
    assert tuple(stored.keys()) == attest.RECORD_KEYS
    assert "saved_path" not in stored and "case_id" not in stored
    assert "path" not in stored and "extra" not in stored
    assert "secret" not in raw and "uploads/" not in raw


def test_generate_report_survives_os_replace_failure(out_dir, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("replace failed")

    monkeypatch.setattr(attest.os, "replace", boom)
    res = rg.generate_report(_analysis(), out_dir=out_dir,
                             generated_at=datetime(2027, 1, 2, 15, 30, 12))
    assert res["success"] is True
    pdf = Path(res["data"]["path"])
    assert pdf.is_file()
    assert res["data"]["sha256"] == hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert set(res["data"].keys()) == {
        "report_id", "path", "filename", "size", "sha256", "generated_at",
    }
    assert not any(p.name.endswith(".tmp") for p in out_dir.iterdir())


def test_generate_report_survives_write_record_raising(out_dir, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("write blew up")

    monkeypatch.setattr(attest, "write_record", boom)
    res = rg.generate_report(_analysis(), out_dir=out_dir,
                             generated_at=datetime(2027, 1, 2, 15, 30, 12))
    assert res["success"] is True
    assert Path(res["data"]["path"]).is_file()
    assert res["data"]["size"] > 0


# ------------------------------------------------------------------ 读取三态
def test_load_record_absent_when_no_file(out_dir):
    assert attest.load_record("VL-20270102-153012-3efd03b4", out_dir) == ("absent", None)


def test_load_record_ok(out_dir, report):
    state, rec = attest.load_record(report["report_id"], out_dir)
    assert state == "ok"
    assert rec["sha256"] == report["sha256"]


def test_load_record_corrupt_on_bad_json(out_dir):
    rid = "VL-20270102-153012-3efd03b4"
    (out_dir / ("%s.json" % rid)).write_text("{not json", encoding="utf-8")
    assert attest.load_record(rid, out_dir) == ("corrupt", None)


@pytest.mark.parametrize("payload", [
    "[]", '"just a string"', "123", "null",
    json.dumps({"sha256": "short"}), json.dumps({"sha256": "A" * 64}),
    json.dumps({"report_id": "VL-20270102-153012-3efd03b4"}),
])
def test_load_record_corrupt_on_bad_shape_or_sha(out_dir, payload):
    rid = "VL-20270102-153012-3efd03b4"
    (out_dir / ("%s.json" % rid)).write_text(payload, encoding="utf-8")
    assert attest.load_record(rid, out_dir) == ("corrupt", None)


def test_load_record_rejects_bad_id(out_dir):
    (out_dir / "evil.json").write_text(json.dumps({"sha256": "a" * 64}), encoding="utf-8")
    assert attest.load_record("../evil", out_dir) == ("absent", None)


# ------------------------------------------------------------------ 判定矩阵（PRD §3.3 全组合）
@pytest.mark.parametrize("state,upload_kind,expect", [
    ("ok", None, dict(found=True, recorded=True, file_present=True, file_intact=True,
                      upload=None)),
    ("ok", "orig", dict(found=True, recorded=True, file_present=True, file_intact=True,
                        matched=True, baseline="record")),
    ("ok", "bad", dict(found=True, recorded=True, file_present=True, file_intact=True,
                       matched=False, baseline="record")),
    ("altered", None, dict(found=True, recorded=True, file_present=True, file_intact=False,
                           upload=None)),
    ("altered", "orig", dict(found=True, recorded=True, file_present=True, file_intact=False,
                             matched=True, baseline="record")),
    ("altered", "bad", dict(found=True, recorded=True, file_present=True, file_intact=False,
                            matched=False, baseline="record")),
    ("missing", None, dict(found=True, recorded=True, file_present=False, file_intact=None,
                           upload=None)),
    ("missing", "orig", dict(found=True, recorded=True, file_present=False, file_intact=None,
                             matched=True, baseline="record")),
    ("missing", "bad", dict(found=True, recorded=True, file_present=False, file_intact=None,
                            matched=False, baseline="record")),
    ("legacy", None, dict(found=True, recorded=False, file_present=True, file_intact=None,
                          upload=None)),
    ("legacy", "orig", dict(found=True, recorded=False, file_present=True, file_intact=None,
                            matched=True, baseline="current")),
    ("legacy", "bad", dict(found=True, recorded=False, file_present=True, file_intact=None,
                           matched=False, baseline="current")),
])
def test_verify_matrix(out_dir, report, state, upload_kind, expect):
    rid = report["report_id"]
    pdf = _pdf_path(report)
    original = pdf.read_bytes()
    altered = original + b"\n%altered"
    if state == "altered":
        pdf.write_bytes(altered)
    elif state == "missing":
        pdf.unlink()
    elif state == "legacy":
        _rec_path(out_dir, rid).unlink()
    upload = None
    if upload_kind == "orig":
        upload = original
    elif upload_kind == "bad":
        upload = altered
    res = attest.verify_report(rid, upload_bytes=upload, out_dir=out_dir)
    assert res["success"] is True and res["status"] == 200
    data = res["data"]
    for key in ("found", "recorded", "file_present", "file_intact"):
        assert data[key] is expect[key], (state, upload_kind, key)
    if expect.get("upload") is None and "upload" in expect:
        assert data["upload"] is None
    if "matched" in expect:
        assert data["upload"]["matched"] is expect["matched"]
        assert data["upload"]["baseline"] == expect["baseline"]
    if state == "legacy":
        assert data["record"] is None
    if state in ("ok", "altered", "missing"):
        assert data["record"]["sha256"] == report["sha256"]
        assert data["record"]["usability_text"] == "可用 · 仅供辅助筛查"
    if state == "missing":
        assert data["file"] == {"sha256": None, "size": None}


def test_file_altered_keeps_record_sha(out_dir, report):
    rid = report["report_id"]
    _pdf_path(report).write_bytes(_pdf_path(report).read_bytes() + b"x")
    data = attest.verify_report(rid, out_dir=out_dir)["data"]
    assert data["file_intact"] is False
    assert data["record"]["sha256"] == report["sha256"]
    assert data["file"]["sha256"] != report["sha256"]


def test_not_found_returns_exactly_nine_keys(out_dir):
    res = attest.verify_report("VL-20990101-000000-deadbeef", out_dir=out_dir)
    assert res["status"] == 200
    data = res["data"]
    assert list(data.keys()) == [
        "report_id", "checked_at", "found", "recorded", "file_present",
        "file_intact", "record", "file", "upload",
    ]
    assert data["found"] is False and data["record"] is None
    assert data["file"] is None and data["upload"] is None


def test_upload_with_not_found_is_not_echoed(out_dir):
    res = attest.verify_report("VL-20990101-000000-deadbeef",
                               upload_bytes=b"%PDF-1.7 test", out_dir=out_dir)
    assert res["status"] == 200
    assert res["data"]["upload"] is None and res["data"]["found"] is False


# ------------------------------------------------------------------ 错误与兜底
def test_verify_empty_id(out_dir):
    res = attest.verify_report("   ", out_dir=out_dir)
    assert (res["success"], res["status"], res["message"]) == (False, 400, attest.MSG_EMPTY_ID)


@pytest.mark.parametrize("bad", ["../x", "VL-2027-1", "VL-20270102-153012-zzzzzzzz"])
def test_verify_bad_format(out_dir, bad):
    res = attest.verify_report(bad, out_dir=out_dir)
    assert res["status"] == 400
    assert res["message"] == attest.MSG_BAD_FORMAT
    assert res["message"] == "编号格式不对：应形如 VL-20270102-153012-3efd03b4（或后缀为 noimg）。"


def test_verify_empty_upload(out_dir, report):
    res = attest.verify_report(report["report_id"], upload_bytes=b"", out_dir=out_dir)
    assert res["status"] == 400 and res["message"] == attest.MSG_EMPTY_FILE


def test_verify_non_pdf_upload(out_dir, report):
    res = attest.verify_report(report["report_id"], upload_bytes=b"not a pdf at all", out_dir=out_dir)
    assert res["status"] == 400 and res["message"] == attest.MSG_NOT_PDF


def test_verify_corrupt_record_500(out_dir, report):
    _rec_path(out_dir, report["report_id"]).write_text("{broken", encoding="utf-8")
    res = attest.verify_report(report["report_id"], out_dir=out_dir)
    assert res["success"] is False and res["status"] == 500
    assert res["message"] == attest.MSG_CORRUPT
    assert res["message"] == "存证记录损坏，无法核验该编号。请稍后重试。"
    assert "outputs/" not in res["message"] and "reports/" not in res["message"]


def test_verify_hash_file_oserror_500(out_dir, report, monkeypatch):
    def boom(path):
        raise OSError("read failed")

    monkeypatch.setattr(attest, "_hash_file", boom)
    res = attest.verify_report(report["report_id"], out_dir=out_dir)
    assert res["status"] == 500 and res["message"] == attest.MSG_READ_FAIL


def test_verify_unexpected_exception_500_internal(out_dir, report, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("secret C:/path/leak")

    monkeypatch.setattr(attest, "load_record", boom)
    res = attest.verify_report(report["report_id"], out_dir=out_dir)
    assert res["status"] == 500 and res["message"] == attest.MSG_INTERNAL
    assert "secret" not in res["message"] and "C:/path" not in res["message"]


def test_verify_accepts_bytearray(out_dir, report):
    original = _pdf_path(report).read_bytes()
    res = attest.verify_report(report["report_id"], upload_bytes=bytearray(original), out_dir=out_dir)
    assert res["status"] == 200 and res["data"]["upload"]["matched"] is True


# ------------------------------------------------------------------ usability 映射 / 出口白名单 / 隐私
@pytest.mark.parametrize("key,want", [
    ("usable", "可用 · 仅供辅助筛查"),
    ("limited", "受限 · 需人工复核"),
    ("unusable", "不可用"),
    ("something-unknown", "受限 · 需人工复核"),
])
def test_usability_text_mapping(key, want):
    assert attest._usability_text(key) == want


def test_usability_text_none_when_both_null():
    view = attest._record_view({"sha256": "a" * 64, "reading_usability": None,
                                "reading_headline": None})
    assert view["usability_text"] is None and view["reading_headline"] is None


def test_usability_text_none_when_usability_missing_but_headline_present():
    view = attest._record_view({"sha256": "a" * 64, "reading_usability": None,
                                "reading_headline": "一句结论"})
    assert view["usability_text"] is None and view["reading_headline"] == "一句结论"


def test_record_view_whitelist_excludes_internal_keys():
    rec = json.loads(json.dumps({
        "v": 1, "report_id": "VL-20270102-153012-3efd03b4",
        "generated_at": "2027-01-02 15:30:12", "recorded_at": "2027-01-02 15:30:12",
        "sha256": "a" * 64, "size": 100, "file_name": "x.png",
        "image_sha256": None, "score": 87, "risk_level": "高", "risk_text": "高风险",
        "kernel_used": "ui_unet", "kernel_label": "手机截图",
        "reading_usability": "usable", "reading_headline": "一句结论",
        "case_id": "c001", "saved_path": "C:/x", "unknown": "drop",
    }))
    view = attest._record_view(rec)
    assert tuple(view.keys()) == attest.VIEW_KEYS
    for banned in ("v", "recorded_at", "kernel_used", "case_id", "saved_path", "unknown", "report_id"):
        assert banned not in view
    assert len(view) == 11


def test_verify_response_json_has_no_private_tokens(out_dir, report):
    _rec_path(out_dir, report["report_id"]).write_text(json.dumps({
        "v": 1, "report_id": report["report_id"], "sha256": report["sha256"],
        "size": report["size"], "kernel_used": "ui_unet", "kernel_label": "手机截图",
        "recorded_at": "2027-01-02 15:30:12",
    }), encoding="utf-8")
    res = attest.verify_report(report["report_id"], upload_bytes=_pdf_path(report).read_bytes(),
                               out_dir=out_dir)
    blob = json.dumps(res["data"], ensure_ascii=False)
    for token in NO_PRIVATE + ("ui_unet", "dfst", "open_vmunet", "ai_generated",
                               "daily_image", "doc_unet", "traditional", "recorded_at"):
        assert token not in blob, token


def test_verify_does_not_modify_directory_or_write_uploads(out_dir, report):
    before = sorted(p.name for p in out_dir.iterdir())
    res = attest.verify_report(report["report_id"],
                               upload_bytes=_pdf_path(report).read_bytes(), out_dir=out_dir)
    assert res["status"] == 200
    assert sorted(p.name for p in out_dir.iterdir()) == before


def test_default_out_dir_matches_generator():
    assert Path(attest.DEFAULT_OUT_DIR) == Path(rg.DEFAULT_REPORT_DIR)


def test_record_file_contains_no_private_tokens(out_dir, report):
    """存证记录落盘文本不含私有 token。

    2027-01-02 QA（F2，稳定化）：`c001` 是 4 位纯十六进制字符的短 token，直接做原文子串断言会
    偶然命中随机 `sha256` 摘要（约 1/4000 概率，本轮实际撞到 `"sha256":"cdc001c3…"`）。
    改为：带 `/` `_` 等非十六进制字符的路径 / 键名 token 仍按原文子串断言（不可能被哈希命中）；
    `case_id` 改为「JSON 里没有这个键 + 没有任何字段值等于该 token」的字段级断言；
    并补上「原图名 / 绝对路径不得落盘」两条真实隐私断言。
    """
    raw = _rec_path(out_dir, report["report_id"]).read_text(encoding="utf-8")
    for token in ("uploads/", "outputs/", "case_id", "saved_path", "/media/", "reports/"):
        assert token not in raw, token
    # 夹具里的绝对路径与原始文件名（`original_name`）同样不得落盘
    for token in ("C:/secret/uploads/x.png", "借款截图.png"):
        assert token not in raw, token
    stored = json.loads(raw)
    for key in ("case_id", "saved_path", "original_name", "path"):
        assert key not in stored, key
    for value in stored.values():
        assert value != "c001", value


def test_record_file_is_utf8_json_without_ascii_escape(out_dir, report):
    raw = _rec_path(out_dir, report["report_id"]).read_bytes()
    text = raw.decode("utf-8")
    assert "借款截图" in text  # ensure_ascii=False
    assert json.loads(text)["report_id"] == report["report_id"]
