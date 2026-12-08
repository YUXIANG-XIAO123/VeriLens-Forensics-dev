"""存证档案记录「最近一次分析」摘要（2026-11-07）。

背景：档案此前只存原件与 SHA256，看不出当时判了多少分。
分析结束由 `/api/analyze` 写入摘要，档案列表/详情据此显示「上次：70 分 · 高 · ui_unet」。

运行：pytest tests/test_case_analysis_record.py
"""
import io
import json

from PIL import Image

import app.services.storage as storage
from app.app import create_app
from app.services.storage import get_case, handle_upload, record_analysis


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (0, 90, 160)).save(buf, format="PNG")
    return buf.getvalue()


def _upload(tmp_path, case_id="case-rec"):
    res = handle_upload(_png_bytes(), "订单截图.png", case_id=case_id, upload_dir=tmp_path)
    assert res["success"] is True
    return res["data"]


def test_record_analysis_appears_in_case_files(tmp_path):
    up = _upload(tmp_path)
    r = record_analysis(up["case_id"], up["filename"], {
        "score": 70, "risk_level": "高", "risk_text": "高风险",
        "final_channel": "deep", "kernel_used": "ui_unet", "status": "ok",
    }, upload_dir=tmp_path)
    assert r["success"] is True

    files = get_case(up["case_id"], upload_dir=tmp_path)["data"]["files"]
    assert len(files) == 1
    a = files[0]["analysis"]
    assert a["score"] == 70
    assert a["risk_level"] == "高"
    assert a["kernel_used"] == "ui_unet"
    assert a["analyzed_at"]  # 自动补时间戳


def test_record_analysis_keeps_only_whitelisted_fields(tmp_path):
    """只写摘要字段：整份 payload / 掩膜路径这类内容不得进 case.json。"""
    up = _upload(tmp_path)
    record_analysis(up["case_id"], up["filename"], {
        "score": 12, "risk_level": "低",
        "mask_path": "outputs/masks/x.png",   # 不应写入
        "deep": {"raw": [1, 2, 3]},            # 不应写入
    }, upload_dir=tmp_path)

    meta = json.loads((tmp_path / up["case_id"] / "case.json").read_text(encoding="utf-8"))
    entry = meta["analyses"][up["filename"]]
    assert "mask_path" not in entry and "deep" not in entry
    assert entry["score"] == 12


def test_record_analysis_overwrites_same_file(tmp_path):
    """同一文件重复分析 → 覆盖为最近一次，不新增条目。"""
    up = _upload(tmp_path)
    record_analysis(up["case_id"], up["filename"], {"score": 36, "risk_level": "中"}, upload_dir=tmp_path)
    record_analysis(up["case_id"], up["filename"], {"score": 70, "risk_level": "高"}, upload_dir=tmp_path)

    meta = json.loads((tmp_path / up["case_id"] / "case.json").read_text(encoding="utf-8"))
    assert len(meta["analyses"]) == 1
    assert meta["analyses"][up["filename"]]["score"] == 70
    assert meta["analyses"][up["filename"]]["risk_level"] == "高"


def test_record_analysis_rejects_unknown_case_or_file(tmp_path):
    assert record_analysis("no-such-case", "x.png", {"score": 1}, upload_dir=tmp_path)["success"] is False
    up = _upload(tmp_path)
    assert record_analysis(up["case_id"], "no-such-file.png", {"score": 1}, upload_dir=tmp_path)["success"] is False


def test_record_analysis_writes_default_params(tmp_path):
    """默认参数也写：值为默认、params_nondefault=false（历史档案口径一致）。"""
    up = _upload(tmp_path)
    record_analysis(up["case_id"], up["filename"], {
        "score": 74, "risk_level": "严重",
        "params_used": {"w_deep": 0.7, "conflict_deep_max": 15.0,
                        "conflict_trad_min": 40.0, "deep_timeout": 60.0},
        "params_nondefault": False,
    }, upload_dir=tmp_path)

    meta = json.loads((tmp_path / up["case_id"] / "case.json").read_text(encoding="utf-8"))
    entry = meta["analyses"][up["filename"]]
    assert entry["params_used"] == {"w_deep": 0.7, "conflict_deep_max": 15.0,
                                    "conflict_trad_min": 40.0, "deep_timeout": 60.0}
    assert entry["params_nondefault"] is False


def test_record_analysis_writes_nondefault_params(tmp_path):
    """非默认参数：如实记录调整后的值，并标记 params_nondefault=true。"""
    up = _upload(tmp_path)
    record_analysis(up["case_id"], up["filename"], {
        "score": 78, "risk_level": "严重",
        "params_used": {"w_deep": 0.9, "conflict_deep_max": 20.0,
                        "conflict_trad_min": 35.0, "deep_timeout": 90.0},
        "params_nondefault": True,
    }, upload_dir=tmp_path)

    meta = json.loads((tmp_path / up["case_id"] / "case.json").read_text(encoding="utf-8"))
    entry = meta["analyses"][up["filename"]]
    assert entry["params_used"]["w_deep"] == 0.9
    assert entry["params_used"]["deep_timeout"] == 90.0
    assert entry["params_nondefault"] is True


def test_record_analysis_params_missing_falls_back_to_defaults(tmp_path):
    """老调用方不传 params_used 时补默认值，不写空值/不写非法结构。"""
    up = _upload(tmp_path)
    record_analysis(up["case_id"], up["filename"], {
        "score": 36, "params_used": {"w_deep": "坏值", "nested": {"a": 1}},
    }, upload_dir=tmp_path)

    meta = json.loads((tmp_path / up["case_id"] / "case.json").read_text(encoding="utf-8"))
    entry = meta["analyses"][up["filename"]]
    assert entry["params_used"]["w_deep"] == 0.7          # 非数值被丢弃 → 默认
    assert "nested" not in entry["params_used"]           # 白名单外字段不写入
    assert entry["params_nondefault"] is False


def test_file_without_analysis_has_no_field(tmp_path):
    """未分析过的文件不带 analysis 字段（前端显示「未分析」，而不是伪造 0 分）。"""
    up = _upload(tmp_path)
    files = get_case(up["case_id"], upload_dir=tmp_path)["data"]["files"]
    assert "analysis" not in files[0]


def test_api_case_detail_exposes_analysis(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path)
    c = create_app().test_client()

    up = _upload(tmp_path)
    record_analysis(up["case_id"], up["filename"], {
        "score": 70, "risk_level": "高", "kernel_used": "ui_unet",
    }, upload_dir=tmp_path)

    r = c.get(f"/api/cases/{up['case_id']}")
    assert r.status_code == 200
    files = r.get_json()["data"]["files"]
    assert files[0]["analysis"]["score"] == 70
