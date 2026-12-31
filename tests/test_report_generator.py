"""鉴定报告测试（#8）：报告字段整理 + PDF 渲染 + 生成/下载接口。

策略：
- **内容断言**：用 `pypdf` 提取 PDF 文本，直接验证 DoD 要求的字段（文件名 / SHA256 / 分数 / 风险等级 / 结论）
  真的出现在报告里 —— 中文字体走「本机字体文件 → reportlab 内置 CID 字体」两级回退，
  故 CI（无 CJK 字体文件）也能提取中文，断言无需跳过。
- **证据图断言**：检查页面资源里确有内嵌图像对象（XObject），不是只看文件大小。
- **不依赖权重/GPU**：入参用契约 §2 schema 的 mock dict（Owner 放行说明允许）。

运行：pytest tests/test_report_generator.py -q
"""
import io
from datetime import datetime

import pytest
from PIL import Image
from pypdf import PdfReader

from app.app import create_app
from app.services import report_generator as rg
from app.services import storage
from app.templates import report_layout as layout


# ------------------------------------------------------------------ 测试数据
def _img_file(tmp_path, name="heat.png", size=(256, 256), fill=0) -> str:
    p = tmp_path / name
    Image.new("L", size, fill).save(p)
    return str(p)


def _mock_analysis(tmp_path, **final_overrides) -> dict:
    """契约 §2 schema 风格的 mock 分析结果（final + image + deep + traditional）。"""
    heat = _img_file(tmp_path, "heat.png", fill=0)
    mask = _img_file(tmp_path, "mask.png", fill=128)
    final = {
        "score": 85, "status": "ok", "risk_level": "严重", "risk_text": "严重风险",
        "conclusion": "检测到大面积高置信可疑区域，强烈建议人工复核。",
        "evidence_conflict": False, "mode": "deep", "source": "live",
        "type": {"type": "unknown", "confidence": None, "sources": []},
        "detail": {"notes": []},
    }
    final.update(final_overrides)
    return {
        "image": {
            "filename": "转账截图_20260915_223301_ab12cd34.png",
            "original_name": "转账截图.png",
            "sha256": "ab12cd34" + "0" * 56,
            "size": 23743,
            "case_id": "c001",
        },
        "final": final,
        "deep": {"provider": "open_vmunet", "status": "ok", "score": 100.0, "source": "live",
                 "heatmap_path": heat, "mask_path": mask, "message": "深度内核分析完成"},
        "traditional": {"provider": "traditional", "status": "ok", "score": 51.3, "source": "live",
                        "heatmap_path": heat, "message": "传统取证线索分析完成"},
        "kernel": "auto",
    }


def _pdf_text(path) -> str:
    reader = PdfReader(str(path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _page_image_count(path) -> int:
    """统计 PDF 内嵌图像对象数量（证明证据图真的进了报告）。"""
    total = 0
    for page in PdfReader(str(path)).pages:
        try:
            res = page["/Resources"]
            res = res.get_object() if hasattr(res, "get_object") else res
            xobj = res.get("/XObject")
            if xobj is None:
                continue
            xobj = xobj.get_object() if hasattr(xobj, "get_object") else xobj
            total += sum(1 for k in xobj if str(xobj[k].get("/Subtype")) == "/Image")
        except Exception:
            continue
    return total


# ------------------------------------------------------- 报告字段整理（纯函数）
def test_payload_contains_dod_fields(tmp_path):
    payload = rg.build_report_payload(
        _mock_analysis(tmp_path), generated_at=datetime(2026, 9, 15, 22, 33, 1)
    )
    flat = dict(payload["image_fields"]) | dict(payload["verdict_fields"])

    assert flat["文件名"] == "转账截图_20260915_223301_ab12cd34.png"
    assert flat["SHA256 指纹"] == "ab12cd34" + "0" * 56
    assert flat["可疑度分数"] == "85 / 100"
    assert flat["风险等级"] == "严重（严重风险）"
    assert flat["检测结论"] == "检测到大面积高置信可疑区域，强烈建议人工复核。"
    assert flat["结果来源"] == "live（本次实跑）"
    assert flat["判定通道"] == "深度融合（深度主证 + 传统佐证）"
    assert payload["report_id"] == "VL-20260915-223301-ab12cd34"
    assert payload["generated_at"] == "2026-09-15 22:33:01"


def test_payload_handles_bare_final_dict(tmp_path):
    """兼容入参：直接传 final dict（无 image/deep/traditional）。"""
    payload = rg.build_report_payload({"score": 0, "risk_level": "低", "risk_text": "低风险",
                                       "conclusion": "未发现明显篡改痕迹。", "mode": "deep",
                                       "source": "cached", "status": "ok"})
    flat = dict(payload["verdict_fields"])
    assert flat["可疑度分数"] == "0 / 100"
    assert flat["结果来源"] == "cached（命中缓存）"
    assert dict(payload["image_fields"])["SHA256 指纹"] == "—"


def test_payload_notes_conflict_and_fallback(tmp_path):
    payload = rg.build_report_payload(_mock_analysis(
        tmp_path, evidence_conflict=True, mode="traditional_fallback", source="fallback",
    ))
    notes = " ".join(payload["notes"])
    assert "传统回退" in notes
    assert dict(payload["verdict_fields"])["证据冲突"].startswith("是")


def test_payload_includes_interpretation_warning(tmp_path):
    analysis = _mock_analysis(tmp_path)
    analysis["interpretation"] = {
        "status": "mismatched",
        "message": "当前内核不适用于该图像域：不可直接作为篡改结论。",
        "guess_domain": "ui",
        "guess_confidence": 0.977,
        "kernel_maturity": "experimental",
        "selection_source": "manual",
    }
    payload = rg.build_report_payload(analysis)
    fields = dict(payload["verdict_fields"])
    assert fields["结果解释状态"].startswith("检测方法不适用")
    assert "ui（置信度 97.7%）" == fields["域识别"]
    assert fields["内核成熟度"] == "实验性"
    # Issue #209：状态说明改由 notices 统一承载；notes 只保留操作与口径说明。
    notices = " ".join(n["message"] for n in payload["notices"])
    assert "不能当作篡改结论" in notices
    notes = " ".join(payload["notes"])
    assert "手动选择" in notes


def test_payload_lists_engine_rows_and_images(tmp_path):
    payload = rg.build_report_payload(_mock_analysis(tmp_path))
    labels = [row[0] for row in payload["engine_rows"]]
    assert labels == ["深度（自然照片（开源深度）：open_vmunet）", "传统（ELA/噪声/ghost/边缘）"]
    assert payload["engine_rows"][1][2] == "51.3"          # 传统分数原样展示
    # 深度 heatmap 与传统 heatmap 同路径 → 去重后 2 张（heat + mask）
    assert len(payload["evidence_images"]) == 2


def test_payload_reads_attestation_time(tmp_path, monkeypatch):
    """上传（存证）时间：缺字段时回查案例元信息（case.json）。"""
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path / "uploads")
    storage.create_case("c009")
    payload = rg.build_report_payload({"final": {"score": 1, "risk_level": "低"}},
                                      image={"case_id": "c009", "filename": "a.png"})
    uploaded = dict(payload["image_fields"])["上传（存证）时间"]
    assert uploaded != "—" and len(uploaded) >= 10


# --------------------------------------------------------------- PDF 渲染
def test_generate_report_creates_valid_pdf(tmp_path):
    r = rg.generate_report(_mock_analysis(tmp_path), out_dir=tmp_path / "reports")
    assert r["success"] is True, r
    path = r["data"]["path"]
    raw = open(path, "rb").read()
    assert raw.startswith(b"%PDF") and raw.rstrip().endswith(b"%%EOF")
    assert r["data"]["size"] == len(raw) > 5000
    assert len(r["data"]["sha256"]) == 64


def test_report_pdf_contains_dod_text(tmp_path):
    """DoD：PDF 里能看到 SHA256（以及分数/风险等级/结论）。"""
    analysis = _mock_analysis(tmp_path)
    r = rg.generate_report(analysis, out_dir=tmp_path / "reports")
    text = _pdf_text(r["data"]["path"])
    # 长串在版面上会折行 → 断言时去掉空白（不改变「全文可见」这一事实）
    compact = "".join(text.split())

    assert analysis["image"]["sha256"] in compact         # SHA256 全文可见
    assert "85/100" in compact
    assert "严重" in text and "严重风险" in text
    assert "强烈建议人工复核" in text
    assert "转账截图_20260915_223301_ab12cd34.png" in compact
    assert "VeriLens" in text


def test_report_pdf_embeds_evidence_images(tmp_path):
    """DoD：报告里能看到热力图（内嵌图像对象，而非仅文字）。"""
    r = rg.generate_report(_mock_analysis(tmp_path), out_dir=tmp_path / "reports")
    images = _page_image_count(r["data"]["path"])
    assert images >= 2, f"证据图未内嵌（count={images}）"


def test_report_pdf_without_evidence_images_still_builds(tmp_path):
    """证据图路径不存在时不崩（fail-graceful），报告仍可生成。"""
    analysis = _mock_analysis(tmp_path)
    analysis["deep"]["heatmap_path"] = str(tmp_path / "missing.png")
    analysis["deep"]["mask_path"] = str(tmp_path / "missing2.png")
    analysis["traditional"]["heatmap_path"] = str(tmp_path / "missing3.png")
    r = rg.generate_report(analysis, out_dir=tmp_path / "reports")
    assert r["success"] is True
    assert _page_image_count(r["data"]["path"]) == 0
    assert "强烈建议人工复核" in _pdf_text(r["data"]["path"])   # 文字结论仍在


def test_font_registration_has_cjk_fallback():
    """字体两级回退：本机字体文件或内置 CID 字体，都不应退化成 Helvetica。"""
    font = layout.register_report_font()
    assert font["source"] in ("file", "builtin")
    assert font["name"]


def test_generate_report_fails_gracefully(tmp_path, monkeypatch):
    """异常不外抛：渲染失败返回 success=False + 中文原因。"""
    monkeypatch.setattr(rg, "render_report", lambda *a, **k: (_ for _ in ()).throw(OSError("磁盘满")))
    r = rg.generate_report(_mock_analysis(tmp_path), out_dir=tmp_path / "reports")
    assert r["success"] is False
    assert "报告生成失败" in r["message"]


# ------------------------------------------------------------------ find_report
def test_find_report_and_reject_traversal(tmp_path):
    r = rg.generate_report(_mock_analysis(tmp_path), out_dir=tmp_path / "reports")
    rid = r["data"]["report_id"]
    assert rg.find_report(rid, out_dir=tmp_path / "reports") is not None
    assert rg.find_report("../../etc/passwd", out_dir=tmp_path / "reports") is None
    assert rg.find_report("VL-20990101-000000-deadbeef", out_dir=tmp_path / "reports") is None
    assert rg.find_report("", out_dir=tmp_path / "reports") is None


# ------------------------------------------------------------------ 接口
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(rg, "DEFAULT_REPORT_DIR", tmp_path / "reports")
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path / "uploads")
    return create_app().test_client()


def test_api_generate_and_download(client, tmp_path):
    r = client.post("/api/report/generate", json=_mock_analysis(tmp_path))
    assert r.status_code == 201
    data = r.get_json()["data"]
    assert data["report_id"].startswith("VL-")
    assert data["download_url"] == f"/api/report/download/{data['report_id']}"

    d = client.get(data["download_url"])
    assert d.status_code == 200
    assert d.mimetype == "application/pdf"
    assert "attachment" in d.headers["Content-Disposition"]
    assert d.data.startswith(b"%PDF")


def test_api_generate_path_is_redacted(client, tmp_path):
    """R-2：/api/report/generate 的 path 不得暴露部署绝对路径（下载请用 download_url）。"""
    data = client.post("/api/report/generate", json=_mock_analysis(tmp_path)).get_json()["data"]
    path = data["path"]
    assert isinstance(path, str) and path
    norm = path.replace("\\", "/")
    assert ":" not in path, "不应出现盘符：" + path
    assert not norm.startswith("/"), "不应是绝对路径：" + path
    assert norm.endswith(".pdf"), path
    # 生产形如 outputs/reports/<id>.pdf（测试注入 tmp 目录时仍必须以相对路径出现）
    assert "reports/" in norm or "/" not in norm, path
    assert data["download_url"] == f"/api/report/download/{data['report_id']}"


def test_api_generate_path_is_redacted(client, tmp_path):
    """R-2：/api/report/generate 的 path 不得暴露部署绝对路径（下载请用 download_url）。"""
    data = client.post("/api/report/generate", json=_mock_analysis(tmp_path)).get_json()["data"]
    path = data["path"]
    assert isinstance(path, str) and path
    norm = path.replace("\\", "/")
    assert ":" not in path, "不应出现盘符：" + path
    assert not norm.startswith("/"), "不应是绝对路径：" + path
    assert norm.endswith(".pdf"), path
    # 生产形如 outputs/reports/<id>.pdf（测试注入 tmp 目录时仍必须以相对路径出现）
    assert "reports/" in norm or "/" not in norm, path
    assert data["download_url"] == f"/api/report/download/{data['report_id']}"


def test_api_download_by_query_param(client, tmp_path):
    rid = client.post("/api/report/generate",
                      json=_mock_analysis(tmp_path)).get_json()["data"]["report_id"]
    d = client.get(f"/api/report/download?report_id={rid}")
    assert d.status_code == 200 and d.data.startswith(b"%PDF")


def test_api_generate_requires_analysis(client):
    r = client.post("/api/report/generate", json={})
    assert r.status_code == 400
    assert "缺少分析结果" in r.get_json()["message"]


def test_api_download_unknown_report(client):
    r = client.get("/api/report/download/VL-20990101-000000-deadbeef")
    assert r.status_code == 404
    assert "不存在" in r.get_json()["message"]


def test_api_download_missing_id(client):
    r = client.get("/api/report/download")
    assert r.status_code == 400
    assert "报告编号" in r.get_json()["message"]


def test_api_generate_accepts_bare_final(client):
    """前端只拿到 final 时也应能生成（契约 §2 schema 可直接入参）。"""
    r = client.post("/api/report/generate", json={
        "final": {"score": 12, "risk_level": "低", "risk_text": "低风险",
                  "conclusion": "未发现明显篡改痕迹。", "mode": "deep", "source": "live",
                  "status": "ok"},
        "image": {"filename": "a.png", "sha256": "f" * 64, "size": 1024},
    })
    assert r.status_code == 201
    assert r.get_json()["data"]["size"] > 0


# ------------------------------------------------------------------ Q3（2026-09-28）
def test_type_text_shows_chinese_name_and_confidence():
    """Q3：输出类型时展示中文名与置信度。"""
    from app.services.report_generator import build_report_payload
    payload = build_report_payload({"score": 87.0, "risk_level": "严重", "risk_text": "高度可疑",
                                    "type": {"type": "splice", "confidence": 0.83,
                                             "sources": ["kernel"]}})
    assert "拼接" in payload["type_text"]
    assert "83%" in payload["type_text"]


def test_type_text_shows_undeterminable_when_unknown():
    """Q3：未输出类型时显示无法判定，且不得出现具体类型名。"""
    from app.services.report_generator import build_report_payload
    payload = build_report_payload({"score": 87.0, "risk_level": "严重", "risk_text": "高度可疑",
                                    "type": {"type": "unknown", "confidence": None, "sources": []}})
    assert "无法判定" in payload["type_text"]
    for name in ("同图复制", "拼接", "修补填充", "插入", "替换"):
        assert name not in payload["type_text"]


# --------------------------------------------- #135 缺 image 的显式降级（非静默）
def _bare_final() -> dict:
    """裸 final dict（无 image/deep/traditional）——缺图入参的最小形态。"""
    return {"score": 0, "risk_level": "低", "risk_text": "低风险",
            "conclusion": "未发现明显篡改痕迹。", "mode": "deep",
            "source": "cached", "status": "ok"}


def test_no_image_report_id_uses_explicit_marker():
    """缺 image：编号后缀为说明性标记 noimg，不再是形似哈希的 nohash。"""
    payload = rg.build_report_payload(_bare_final(), generated_at=datetime(2026, 10, 5, 18, 12, 23))
    assert payload["report_id"] == "VL-20261005-181223-noimg"
    assert "nohash" not in payload["report_id"]


def test_no_image_adds_degrade_note():
    """缺 image：口径区首条显式标注降级（不含图指纹与证据图）。"""
    payload = rg.build_report_payload(_bare_final())
    first = payload["notes"][0]
    assert "不含图指纹与证据图" in first
    assert rg.NO_IMAGE_STEM in first


def test_with_image_keeps_fingerprint_stem_and_no_degrade_note(tmp_path):
    """完整入参回归：编号仍取 sha256 前 8 位，且不出现降级说明。"""
    payload = rg.build_report_payload(_mock_analysis(tmp_path),
                                      generated_at=datetime(2026, 9, 15, 22, 33, 1))
    assert payload["report_id"] == "VL-20260915-223301-ab12cd34"
    assert not any("不含图指纹与证据图" in n for n in payload["notes"])


def test_report_pdf_without_image_shows_degrade_note(tmp_path):
    """缺 image 的 PDF 里能看到降级说明（内容可追溯到报告正文，不靠编号猜）。"""
    r = rg.generate_report(_bare_final(), out_dir=tmp_path / "reports")
    assert r["success"] is True
    assert r["data"]["report_id"].endswith(f"-{rg.NO_IMAGE_STEM}")
    text = _pdf_text(r["data"]["path"])
    assert "noimg" in text and "不含图指纹与证据图" in text


def test_api_generate_without_image_marks_degraded(client):
    """接口层：缺 image 仍 201，但编号带 noimg —— 降级语义对调用方可见。"""
    r = client.post("/api/report/generate", json=_bare_final())
    assert r.status_code == 201
    assert r.get_json()["data"]["report_id"].endswith("-noimg")


# ------------------------------------------------- #198 Q4 证据解读接入 PDF
def _reading_final(score=85, **extra) -> dict:
    """用 #195 的真实分支生成 reading，避免测试里手抄文案造成漂移。"""
    from forensics.evidence_reading import build_reading

    final = {"score": score, "status": "ok", "mode": "deep", "risk_level": "严重",
             "risk_text": "严重风险", "evidence_conflict": False, "source": "live"}
    final.update(extra)
    final["reading"] = build_reading(final)
    return final


def test_payload_reads_final_reading(tmp_path):
    """build_report_payload 取 final.reading，字段原样透传（不重算、不改写）。"""
    analysis = _mock_analysis(tmp_path, **_reading_final())
    payload = rg.build_report_payload(analysis)
    rd = payload["reading"]
    assert rd["has_content"] is True
    assert rd["usability"] == "usable"
    assert rd["headline"] and rd["next_step"] and rd["limits"]


def test_payload_without_reading_is_not_available(tmp_path):
    """reading 缺失时不抛异常，标记 has_content=False（PDF 据此注明）。"""
    payload = rg.build_report_payload(_mock_analysis(tmp_path))
    assert payload["reading"] == {
        "has_content": False, "usability": "", "headline": "", "next_step": "", "limits": [],
        "basis": [], "tech": {}, "tech_text": "",
    }


def test_report_pdf_contains_reading_sections(tmp_path):
    """PDF 里能看到「证据解读」三段：可用性+headline / 下一步 / 不能推出。"""
    analysis = _mock_analysis(tmp_path, **_reading_final(score=85))
    r = rg.generate_report(analysis, out_dir=tmp_path / "reports")
    compact = "".join(_pdf_text(r["data"]["path"]).split())
    # 2026-12-05：报告版式按《图片篡改鉴定报告模板》重排，证据解读改为「六、分析说明」
    assert "六、分析说明" in compact
    assert "可用性：可用·仅供辅助筛查" in compact
    assert "发现可疑迹象" in compact
    assert "下一步" in compact and "不能推出" in compact


def test_report_pdf_reading_missing_is_noted(tmp_path):
    """reading 缺失：PDF 仍能生成，并注明「本次未生成证据解读」。"""
    r = rg.generate_report(_mock_analysis(tmp_path), out_dir=tmp_path / "reports")
    assert r["success"] is True
    compact = "".join(_pdf_text(r["data"]["path"]).split())
    assert "本次未生成证据解读" in compact


def test_report_pdf_score_45_says_not_reached(tmp_path):
    """45 分整走「未达判据」分支：不得写成「达到判据」。"""
    analysis = _mock_analysis(tmp_path, **_reading_final(score=45, risk_level="中",
                                                         risk_text="中风险"))
    r = rg.generate_report(analysis, out_dir=tmp_path / "reports")
    compact = "".join(_pdf_text(r["data"]["path"]).split())
    assert "少量疑点" in compact
    assert "发现可疑迹象" not in compact


def test_report_pdf_traditional_channel_wording(tmp_path):
    """final_channel=traditional：文案不得出现「模型发现异常」，且说明最终分取自传统。"""
    final = _reading_final(score=50, evidence_conflict=True, final_channel="traditional")
    analysis = _mock_analysis(tmp_path, **final)
    r = rg.generate_report(analysis, out_dir=tmp_path / "reports")
    compact = "".join(_pdf_text(r["data"]["path"]).split())
    assert "检测结果存在分歧" in compact
    assert "模型发现异常" not in compact


def test_report_pdf_failed_still_renders_reading(tmp_path):
    """分支 1（failed）：final.reading.available=False 但仍有 headline，
    PDF 应按 has_content 渲染「可用性：不可用」，而不是退化成「本次未生成证据解读」。"""
    analysis = _mock_analysis(tmp_path, **_reading_final(score=None, status="failed"))
    payload = rg.build_report_payload(analysis)
    assert analysis["final"]["reading"]["available"] is False
    assert payload["reading"]["has_content"] is True

    r = rg.generate_report(analysis, out_dir=tmp_path / "reports")
    compact = "".join(_pdf_text(r["data"]["path"]).split())
    assert "可用性：不可用" in compact
    assert "本次未取得可用的分析结果" in compact
    assert "本次未生成证据解读" not in compact


def test_payload_reading_limits_non_list_is_ignored(tmp_path):
    """入参来自 HTTP 请求体：limits 非列表时按空处理，不被逐字符迭代。"""
    analysis = _mock_analysis(tmp_path, reading={
        "headline": "测试解读", "usability": "limited", "next_step": "下一步", "limits": "不是列表",
    })
    payload = rg.build_report_payload(analysis)
    assert payload["reading"]["limits"] == []


def test_report_pdf_unknown_usability_falls_back_to_limited(tmp_path):
    """未知 usability 兜底为「受限 · 需人工复核」，与两个结果页保持一致。"""
    analysis = _mock_analysis(tmp_path, reading={
        "headline": "测试解读", "usability": "weird", "next_step": "下一步", "limits": ["不能推出"],
    })
    r = rg.generate_report(analysis, out_dir=tmp_path / "reports")
    compact = "".join(_pdf_text(r["data"]["path"]).split())
    assert "可用性：受限·需人工复核" in compact


# ------------------------------------------------- #204 报告字段三处对齐
def _reading_with_basis() -> dict:
    """带完整 basis / tech 的 final（用 #195 真实分支生成，不经手抄）。"""
    from forensics.evidence_reading import build_reading

    final = {"score": 62.4, "status": "ok", "mode": "deep", "risk_level": "高",
             "risk_text": "高风险", "evidence_conflict": False, "source": "live",
             "final_channel": "traditional"}
    interp = {"domain_match": "matched", "kernel_maturity": "stable",
              "guess_domain": "ui", "guess_confidence": 0.977, "kernel_used": "ui_unet"}
    final["reading"] = build_reading(
        final,
        {"score": 12.0, "provider": "ui_unet"},
        {"score": 62.4, "meta": {"jpeg_history": True}},
        interp,
    )
    return final


def test_payload_shows_final_channel(tmp_path):
    """final_channel 与 mode 并列展示：同向性保护下 mode=deep 但最终分取自传统线索。"""
    analysis = _mock_analysis(tmp_path, **_reading_with_basis())
    fields = dict(rg.build_report_payload(analysis)["verdict_fields"])
    assert fields["判定通道"].startswith("深度融合")
    assert fields["最终分取自"] == "传统线索"


def test_payload_final_channel_missing_is_dash(tmp_path):
    """旧缓存结果没有 final_channel：显式「—」，不按 mode 推测。"""
    fields = dict(rg.build_report_payload(_mock_analysis(tmp_path))["verdict_fields"])
    assert fields["最终分取自"] == "—"


def test_payload_reading_includes_basis_and_tech_text(tmp_path):
    analysis = _mock_analysis(tmp_path, **_reading_with_basis())
    rd = rg.build_report_payload(analysis)["reading"]
    assert len(rd["basis"]) == 3
    assert "域：手机屏幕截图（置信度 97.7%）" in rd["tech_text"]
    assert "内核：ui_unet（已验证）" in rd["tech_text"]
    assert "JPEG 量化表：有" in rd["tech_text"]


def test_payload_reading_basis_non_list_is_ignored(tmp_path):
    """basis / tech 非合法类型时按空处理，不抛异常。"""
    analysis = _mock_analysis(tmp_path, reading={
        "headline": "x", "usability": "limited", "next_step": "y",
        "limits": [], "basis": "不是列表", "tech": "不是字典",
    })
    rd = rg.build_report_payload(analysis)["reading"]
    assert rd["basis"] == []
    assert rd["tech"] == {} and rd["tech_text"] == ""


def test_report_pdf_contains_tech_basis(tmp_path):
    """PDF 的「技术依据（本次）」：basis 逐条 + tech 摘要，与两页面同源。"""
    analysis = _mock_analysis(tmp_path, **_reading_with_basis())
    r = rg.generate_report(analysis, out_dir=tmp_path / "reports")
    compact = "".join(_pdf_text(r["data"]["path"]).split())
    assert "技术依据（本次）" in compact
    assert "融合分62.4" in compact
    assert "域：手机屏幕截图（置信度97.7%）" in compact
    assert "内核：ui_unet（已验证）" in compact
    assert "JPEG量化表：有" in compact


