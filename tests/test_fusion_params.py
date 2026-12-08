"""判读参数透传测试（专业模式，2026-12）：融合层参数化 / 编排层钳制 / 路由层解析 / 报告留痕。

覆盖：
1. 默认调用与改动前一致（两个固定样例，断言精确值：score / risk_level /
   final_channel / evidence_conflict）；
2. 覆盖参数：`w_deep=0.9` 按新权重重算；`conflict_deep_max=20` 让原本不冲突的样例变冲突；
3. `params_nondefault`：默认 False，改任一项 True；
4. `run_analysis` 钳制：`w_deep=2.0 → 1.0`；`w_deep="abc"` 丢弃回默认；
5. 路由层：`params` 非 dict → 400「params 必须是对象」；
6. 报告层：非默认参数在 PDF 里留痕，默认路径不出现该行。

运行：pytest tests/test_fusion_params.py -q
"""
import io
import json

import pytest
from PIL import Image

from app.app import create_app
from app.services import analysis, storage
from forensics.fusion import (
    CONFLICT_DEEP_MAX,
    CONFLICT_TRAD_MIN,
    W_DEEP,
    fuse,
)

# ------------------------------------------------------------------ 固定样例
def _kernel(score=80.0, status="ok", source="live", type_hint="copy_move",
            provider="open_vmunet"):
    return {
        "provider": provider,
        "status": status,
        "message": "深度内核分析完成",
        "score": score,
        "mask_path": None,
        "heatmap_path": None,
        "overlay_path": None,
        "type_hint": type_hint,
        "type_confidence": 0.82,
        "elapsed_ms": 1234,
        "source": source,
        "meta": {},
    }


def _trad(score=60.0, status="ok", type_hint="copy_move"):
    return {
        "score": score,
        "regions": 1,
        "status": status,
        "message": "传统取证线索分析完成",
        "type_hint": type_hint,
        "type_confidence": 0.4,
    }


# ------------------------------------------------ 1. 默认调用：与改动前一致
def test_default_same_direction_matches_pre_change_values():
    """样例 A（深度 80 / 传统 60，同向）—— 默认权重 0.7/0.3 的精确结果。"""
    r = fuse(_kernel(score=80.0), _trad(score=60.0))
    assert r["score"] == round(0.7 * 80.0 + 0.3 * 60.0) == 74
    assert r["risk_level"] == "严重"
    assert r["final_channel"] == "fused"
    assert r["evidence_conflict"] is False
    assert r["detail"]["weights"] == {"deep": 0.7, "traditional": 0.3}


def test_default_conflict_matches_pre_change_values():
    """样例 B（深度 10 <15 / 传统 50 >=40，冲突覆盖）—— 精确结果。"""
    r = fuse(_kernel(score=10.0), _trad(score=50.0))
    assert r["score"] == 50.0
    assert r["risk_level"] == "高"
    assert r["final_channel"] == "traditional"
    assert r["evidence_conflict"] is True
    assert r["detail"]["weights"] == {"deep": 0.7, "traditional": 0.3}


def test_default_params_recorded_and_marked_default():
    """默认调用：params_used 记录模块默认值，params_nondefault 为 False。"""
    r = fuse(_kernel(score=80.0), _trad(score=60.0))
    assert r["params_used"] == {
        "w_deep": W_DEEP,
        "conflict_deep_max": CONFLICT_DEEP_MAX,
        "conflict_trad_min": CONFLICT_TRAD_MIN,
    }
    assert r["params_nondefault"] is False


# ------------------------------------------------------------ 2. 覆盖参数生效
def test_custom_w_deep_recomputes_weighted_sum():
    """w_deep=0.9 → 传统权重取 0.1，加权分支按新权重重算。"""
    r = fuse(_kernel(score=80.0), _trad(score=60.0), w_deep=0.9)
    assert r["score"] == round(0.9 * 80.0 + 0.1 * 60.0) == 78
    assert r["final_channel"] == "fused"
    assert r["detail"]["weights"] == {"deep": 0.9, "traditional": 0.1}
    assert r["params_used"]["w_deep"] == 0.9


def test_custom_w_deep_applies_to_domain_gate():
    """域门控下 final = round(w_deep × 深度分)，同样跟随参数。"""
    r = fuse(_kernel(score=80.0), _trad(score=60.0), domain_gate=True, w_deep=0.9)
    assert r["score"] == round(0.9 * 80.0) == 72
    assert r["final_channel"] == "deep"


def test_custom_conflict_deep_max_turns_sample_into_conflict():
    """深度 18 默认（<15 才冲突）不算冲突；conflict_deep_max=20 时变成冲突。"""
    base = fuse(_kernel(score=18.0), _trad(score=50.0))
    assert base["evidence_conflict"] is False
    assert base["final_channel"] == "fused"
    assert base["score"] == round(0.7 * 18.0 + 0.3 * 50.0) == 28

    tuned = fuse(_kernel(score=18.0), _trad(score=50.0), conflict_deep_max=20.0)
    assert tuned["evidence_conflict"] is True
    assert tuned["final_channel"] == "traditional"
    assert tuned["score"] == 50.0


def test_custom_conflict_trad_min_relaxes_conflict():
    """传统分 35 默认（>=40 才冲突）不算冲突；conflict_trad_min=30 时变成冲突。"""
    base = fuse(_kernel(score=10.0), _trad(score=35.0))
    assert base["evidence_conflict"] is False

    tuned = fuse(_kernel(score=10.0), _trad(score=35.0), conflict_trad_min=30.0)
    assert tuned["evidence_conflict"] is True
    assert tuned["final_channel"] == "traditional"
    assert tuned["score"] == 35.0


# -------------------------------------------------------- 3. params_nondefault
def test_params_nondefault_flags_any_single_change():
    k, t = _kernel(score=80.0), _trad(score=60.0)
    assert fuse(k, t)["params_nondefault"] is False
    assert fuse(k, t, w_deep=0.8)["params_nondefault"] is True
    assert fuse(k, t, conflict_deep_max=20.0)["params_nondefault"] is True
    assert fuse(k, t, conflict_trad_min=45.0)["params_nondefault"] is True


# ------------------------------------------- 4. 编排层：透传与钳制（run_analysis）
class _FakeProvider:
    """最小 provider 替身：返回固定 schema dict。"""

    def __init__(self, result: dict):
        self._result = result
        self.calls = 0

    def available(self) -> bool:
        return True

    def analyze(self, image_path: str) -> dict:
        self.calls += 1
        return dict(self._result)


def _deep_ok(score=80.0) -> dict:
    return {
        "provider": "open_vmunet", "status": "ok", "message": "深度内核分析完成",
        "score": score, "mask_path": None, "heatmap_path": None, "overlay_path": None,
        "type_hint": "unknown", "elapsed_ms": 100, "source": "live", "meta": {},
    }


def _trad_ok(score=60.0) -> dict:
    return {
        "provider": "traditional", "status": "ok", "message": "传统取证线索分析完成",
        "score": score, "mask_path": None, "heatmap_path": None, "overlay_path": None,
        "type_hint": None, "elapsed_ms": 50, "source": "live",
        "meta": {"regions": 1, "maps": []},
    }


@pytest.fixture
def fake_providers(monkeypatch):
    """注入假 provider（不跑真推理）+ 固定深度内核选择，保证结果可精确断言。"""
    deep = _FakeProvider(_deep_ok(80.0))
    trad = _FakeProvider(_trad_ok(60.0))

    def fake_get_provider(name=None):
        if name == analysis.DEEP_PROVIDER:
            return deep
        if name == analysis.TRAD_PROVIDER:
            return trad
        return None

    monkeypatch.setattr(analysis, "get_provider", fake_get_provider)
    monkeypatch.setattr(analysis, "select_deep_provider", lambda: analysis.DEEP_PROVIDER)
    return {"deep": deep, "trad": trad}


@pytest.fixture(autouse=True)
def _isolate_uploads(tmp_path, monkeypatch):
    """上传目录隔离到 tmp，避免污染仓库 uploads/。"""
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path / "uploads")


@pytest.fixture
def sample_png(tmp_path):
    """一张真实可读的小图（run_analysis 会做像素上限校验，需要能打开）。"""
    path = tmp_path / "样本.png"
    Image.new("RGB", (64, 64), (120, 130, 140)).save(path)
    return str(path)


def test_run_analysis_clamps_w_deep_upper_bound(fake_providers, sample_png):
    """w_deep=2.0 → 钳制到上界 1.0（传统权重随之变 0）。"""
    result = analysis.run_analysis(sample_png, params={"w_deep": 2.0})
    final = result["final"]
    assert final["params_used"]["w_deep"] == 1.0
    assert final["params_nondefault"] is True
    assert final["detail"]["weights"] == {"deep": 1.0, "traditional": 0.0}
    assert final["score"] == round(1.0 * 80.0 + 0.0 * 60.0) == 80


def test_run_analysis_clamps_w_deep_lower_bound(fake_providers, sample_png):
    result = analysis.run_analysis(sample_png, params={"w_deep": 0.1})
    assert result["final"]["params_used"]["w_deep"] == 0.50


def test_run_analysis_drops_non_numeric_param(fake_providers, sample_png):
    """w_deep="abc" 被丢弃 → 回落默认 0.7，且不算「非默认参数」。"""
    result = analysis.run_analysis(sample_png, params={"w_deep": "abc"})
    final = result["final"]
    assert final["params_used"]["w_deep"] == W_DEEP
    assert final["params_nondefault"] is False
    assert final["detail"]["weights"] == {"deep": 0.7, "traditional": 0.3}
    assert final["score"] == round(0.7 * 80.0 + 0.3 * 60.0) == 74


def test_run_analysis_params_timeout_overrides_formal_arg(fake_providers, sample_png):
    """params 里给了 deep_timeout 就用它（覆盖形参），并记进 params_used。"""
    result = analysis.run_analysis(sample_png, deep_timeout=60.0,
                                   params={"deep_timeout": 45})
    final = result["final"]
    assert final["params_used"]["deep_timeout"] == 45.0
    assert final["params_nondefault"] is True


def test_run_analysis_without_params_is_default_path(fake_providers, sample_png):
    """params 缺省 / 空 dict 完全等价于不传：默认参数、无非默认标记。"""
    for params in (None, {}):
        final = analysis.run_analysis(sample_png, params=params)["final"]
        assert final["params_used"] == {
            "w_deep": W_DEEP,
            "conflict_deep_max": CONFLICT_DEEP_MAX,
            "conflict_trad_min": CONFLICT_TRAD_MIN,
            "deep_timeout": analysis.DEEP_TIMEOUT_SEC,
        }
        assert final["params_nondefault"] is False
        assert final["score"] == 74


# ---------------------------------------------------------- 5. 路由层参数解析
def _client():
    return create_app().test_client()


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (120, 130, 140)).save(buf, format="PNG")
    return buf.getvalue()


def test_route_rejects_non_object_params(fake_providers):
    """JSON 模式下 params 是字符串 → 400「params 必须是对象」。"""
    r = _client().post("/api/analyze", json={"case_id": "c001", "filename": "a.png",
                                             "params": "x"})
    assert r.status_code == 400
    body = r.get_json()
    assert body["success"] is False
    assert body["message"] == "params 必须是对象"


def test_route_rejects_non_object_params_multipart(fake_providers):
    """multipart 里 params 不是合法 JSON 对象 → 400。"""
    r = _client().post(
        "/api/analyze",
        data={"file": (io.BytesIO(_png_bytes()), "a.png"), "params": "not-json"},
        content_type="multipart/form-data",
    )
    assert r.status_code == 400
    assert r.get_json()["message"] == "params 必须是对象"


def test_route_passes_params_to_fusion(fake_providers):
    """multipart 传 JSON 字符串参数 → 生效（w_deep=0.9 → 74 变 78）。"""
    r = _client().post(
        "/api/analyze",
        data={
            "file": (io.BytesIO(_png_bytes()), "参数.png"),
            "params": json.dumps({"w_deep": 0.9}),
        },
        content_type="multipart/form-data",
    )
    assert r.status_code == 200
    final = r.get_json()["data"]["final"]
    assert final["params_used"]["w_deep"] == 0.9
    assert final["params_nondefault"] is True
    assert final["score"] == 78


def test_route_default_path_has_no_params_fields_change(fake_providers):
    """不传 params：结果仍是默认参数，params_nondefault=False。"""
    r = _client().post(
        "/api/analyze",
        data={"file": (io.BytesIO(_png_bytes()), "默认.png")},
        content_type="multipart/form-data",
    )
    final = r.get_json()["data"]["final"]
    assert final["params_nondefault"] is False
    assert final["params_used"]["w_deep"] == W_DEEP
    assert final["score"] == 74


def test_route_records_params_in_case_archive(fake_providers, tmp_path):
    """同一文件分析两次（先默认、后非默认）：档案里两次的参数记录各自正确。"""
    c = _client()
    up = c.post("/api/upload",
                data={"file": (io.BytesIO(_png_bytes()), "档案.png"), "case_id": "c-params"},
                content_type="multipart/form-data").get_json()["data"]
    ref = {"case_id": "c-params", "filename": up["filename"]}
    meta_path = tmp_path / "uploads" / "c-params" / "case.json"

    # 第一次：默认参数
    assert c.post("/api/analyze", json=ref).status_code == 200
    first = json.loads(meta_path.read_text(encoding="utf-8"))["analyses"][up["filename"]]
    assert first["params_used"] == {"w_deep": 0.7, "conflict_deep_max": 15.0,
                                    "conflict_trad_min": 40.0, "deep_timeout": 60.0}
    assert first["params_nondefault"] is False
    assert first["score"] == 74

    # 第二次：非默认参数（w_deep=0.9 → 78）
    r2 = c.post("/api/analyze", json={**ref, "params": {"w_deep": 0.9}})
    assert r2.status_code == 200
    second = json.loads(meta_path.read_text(encoding="utf-8"))["analyses"][up["filename"]]
    assert second["params_used"]["w_deep"] == 0.9
    assert second["params_nondefault"] is True
    assert second["score"] == 78

    # 档案详情接口同样能看到参数记录（不新增接口、不新增顶层字段）
    files = c.get("/api/cases/c-params").get_json()["data"]["files"]
    assert files[0]["analysis"]["params_used"]["w_deep"] == 0.9
    assert files[0]["analysis"]["params_nondefault"] is True


# ------------------------------------------------------- 6. 报告层：非默认留痕
def _report_final(**overrides) -> dict:
    """构造一份最小 final（含 params_used），供报告 payload 测试。"""
    final = {
        "score": 74, "status": "ok", "risk_level": "严重", "risk_text": "严重风险",
        "evidence_conflict": False, "mode": "deep", "source": "live",
        "final_channel": "fused", "conclusion": "存在大范围改动。",
        "advice": "不宜作为凭证，建议人工复核。",
        "type": {"type": "copy_move", "confidence": 0.8, "sources": ["kernel"]},
        "params_used": {"w_deep": W_DEEP, "conflict_deep_max": CONFLICT_DEEP_MAX,
                        "conflict_trad_min": CONFLICT_TRAD_MIN,
                        "deep_timeout": analysis.DEEP_TIMEOUT_SEC},
        "params_nondefault": False,
    }
    final.update(overrides)
    return final


def test_report_payload_omits_note_for_default_params():
    from app.services.report_generator import build_report_payload

    payload = build_report_payload(_report_final())
    assert payload["params_note"] == ""
    assert payload["fusion_formula"] == "0.7 深度 + 0.3 传统，冲突阈值 15／40"


def test_report_payload_lists_only_changed_params():
    from app.services.report_generator import build_report_payload

    final = _report_final(
        params_nondefault=True,
        params_used={"w_deep": 0.85, "conflict_deep_max": CONFLICT_DEEP_MAX,
                     "conflict_trad_min": CONFLICT_TRAD_MIN,
                     "deep_timeout": 90.0},
    )
    payload = build_report_payload(final)
    assert payload["params_note"] == (
        "本次分析使用非默认参数：深度通道权重 0.85；深度推理超时 90 秒。"
    )
    # 表格里的融合口径同步显示实际权重，不出现「正文说 0.7、实际用 0.85」的自相矛盾
    assert payload["fusion_formula"] == "0.85 深度 + 0.15 传统，冲突阈值 15／40"


def test_report_pdf_contains_params_note_only_when_nondefault(tmp_path):
    """PDF 实体比对：非默认参数在正文出现，默认路径不出现。"""
    from app.services.report_generator import generate_report

    default_res = generate_report(_report_final(), out_dir=tmp_path / "default")
    assert default_res["success"], default_res

    tuned = _report_final(
        params_nondefault=True,
        params_used={"w_deep": 0.85, "conflict_deep_max": 15.0,
                     "conflict_trad_min": 40.0, "deep_timeout": 60.0},
    )
    tuned_res = generate_report(tuned, out_dir=tmp_path / "tuned")
    assert tuned_res["success"], tuned_res

    def _text(path: str) -> str:
        try:
            import pymupdf
        except ImportError:  # pragma: no cover
            pytest.skip("pymupdf 未安装，跳过 PDF 文本比对")
        with pymupdf.open(path) as doc:
            return "\n".join(page.get_text() for page in doc)

    assert "本次分析使用非默认参数" not in _text(default_res["data"]["path"])
    assert "本次分析使用非默认参数：深度通道权重 0.85。" in _text(tuned_res["data"]["path"])
