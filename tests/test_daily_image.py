"""「日常图片检测」能力包测试（VM-UNetV2 深度 + 传统四线索，融合为单一结论）。

覆盖：
- 内核注册与列表可见（provider=daily_image，标签含「日常图片检测」）
- 双通道 → 融合：final 分数/风险档与 forensics.fusion 的 0.7/0.3 口径一致
- 证据冲突路径（深度 <15 且传统 ≥40）沿用融合层规则
- 深度通道失败时回退传统（source=fallback）
- 编排层 `run_analysis(kernel="daily_image")` 返回结构与 auto 一致（final/traditional/deep/kernel）
- 两路皆失败 → status=failed + 中文 message，不抛异常
- 返回的 meta 里带 profile 元信息（名称/通道/权重）

运行：pytest tests/test_daily_image.py
"""
import numpy as np
import pytest
from PIL import Image

from app.services import analysis
from forensics.kernels import get_provider, list_providers
from forensics.kernels.provider_open import OpenVMUNet
from forensics.kernels.provider_traditional import TraditionalKernel


def _make_img(tmp_path, name="daily.png") -> str:
    p = tmp_path / name
    Image.new("RGB", (128, 128), (120, 130, 140)).save(p)
    return str(p)


@pytest.fixture(autouse=True)
def _open_kernel_ready(monkeypatch):
    """本文件假定「深度通道已配置」：把 open_vmunet 置为可用。

    CI 上没有权重文件，`select_deep_provider()` 会认为两条深度通道都不可用而直接回退传统，
    与本文件要测的「双通道融合」前提不符。需要「不可用」的用例在函数内再改回来即可。
    """
    from forensics.kernels import base as KB

    cls = KB._REGISTRY.get("open_vmunet")
    if cls is not None:
        monkeypatch.setattr(cls, "available", lambda self: True)


def _fake_deep(score=80.0, status="ok", source="live", provider="open_vmunet"):
    def analyze(self, image_path):
        ok = status == "ok"
        return {"provider": provider, "status": status, "message": "深度内核分析完成",
                "score": score if ok else None,
                "mask_path": "outputs/masks/x_mask.png" if ok else None,
                "heatmap_path": "outputs/masks/x_heatmap.png" if ok else None,
                "overlay_path": None, "type_hint": "splice" if ok else None,
                "elapsed_ms": 100, "source": source if ok else None, "meta": {}}
    return analyze


def _fake_trad(score=60.0, status="ok"):
    def analyze(self, image_path):
        ok = status == "ok"
        return {"provider": "traditional", "status": status, "message": "传统取证线索分析完成",
                "score": score if ok else None,
                "mask_path": "outputs/heatmaps/x.png" if ok else None,
                "heatmap_path": "outputs/heatmaps/x.png" if ok else None,
                "overlay_path": None, "type_hint": None, "elapsed_ms": 50,
                "source": "live" if ok else None,
                "meta": {"regions": 1, "maps": ["ela", "noise", "ghost", "edge"],
                         "weights": {"ela": 0.35, "noise": 0.30, "ghost": 0.30, "edge": 0.05},
                         "threshold": 20.0, "jpeg_history": False, "excluded_clues": []}}
    return analyze


# ---------------------------------------------------------------- 注册与可见性
def test_profile_kernel_registered_and_listed():
    k = get_provider("daily_image")
    assert k is not None and k.provider == "daily_image"
    listed = {p["provider"]: p for p in list_providers()}
    assert "daily_image" in listed
    assert listed["daily_image"]["label"] == "自然照片"   # 2026-11-18：标签改为应用式短名


def test_kernel_list_always_carries_note_field():
    """note 是内核清单的固定字段（空串表示无补充），前端按需拼接。"""
    for p in list_providers():
        assert isinstance(p.get("note"), str)


def test_profile_note_reports_partial_channel(monkeypatch):
    """深度不可用时，"可用"必须带限定语——能力包只跑通了传统通道。"""
    from forensics.kernels import base as KB

    cls = KB._REGISTRY.get("open_vmunet")
    monkeypatch.setattr(cls, "available", lambda self: False)

    listed = {p["provider"]: p for p in list_providers()}
    assert listed["daily_image"]["available"] is True      # 传统仍可出结果
    assert "仅传统" in listed["daily_image"]["note"]         # 但必须说明只跑通一路


def test_profile_note_empty_when_deep_ready(monkeypatch):
    """深度通道就绪时不加后缀：下拉只显示短名（2026-11-18 改）。

    用的是哪条深度通道属于技术信息，放结果页 DEPTH 行与报告里，不塞进下拉。
    """
    from forensics.kernels import base as KB

    monkeypatch.setattr(KB._REGISTRY["dfst"], "available", lambda self: True)
    monkeypatch.setattr(KB._REGISTRY["open_vmunet"], "available", lambda self: True)

    listed = {p["provider"]: p for p in list_providers()}
    assert listed["daily_image"]["note"] == ""
    assert listed["dfst"]["selectable"] is False      # 内部内核，不进下拉
    assert listed["open_vmunet"]["selectable"] is False


def test_kernel_labels_are_user_facing():
    """下拉用短名：标签里不出现 provider id，也不用「自研内核」这类内部说法。"""
    for item in list_providers():
        label = item["label"]
        assert item["provider"] not in label, f"{item['provider']} 的标签仍带 provider id"
        assert "内核" not in label, f"{item['provider']} 的标签仍带「内核」"
        assert len(label) <= 12, f"{item['provider']} 的标签过长：{label}"


def test_profile_uses_dfst_as_deep_channel(tmp_path, monkeypatch):
    """dfst 就绪时能力包走 dfst，而不是 open_vmunet（同一融合口径）。"""
    from forensics.kernels import base as KB

    monkeypatch.setattr(KB._REGISTRY["dfst"], "available", lambda self: True)
    monkeypatch.setattr(KB._REGISTRY["dfst"], "analyze", _fake_deep(90.0, provider="dfst"))
    monkeypatch.setattr(OpenVMUNet, "analyze", _fake_deep(10.0))
    monkeypatch.setattr(TraditionalKernel, "analyze", _fake_trad(50.0))

    r = get_provider("daily_image").analyze(_make_img(tmp_path))

    assert r["meta"]["deep"]["provider"] == "dfst"
    assert r["meta"]["profile"]["deep_backend"] == "dfst"
    assert r["meta"]["profile"]["channels"] == ["dfst", "traditional"]
    assert r["score"] == round(0.7 * 90.0 + 0.3 * 50.0) == 78


def test_default_provider_unaffected_by_profile(monkeypatch):
    """能力包注册不应改变「无参 get_provider()」的结果。

    ★ 2026-09-19 Owner 修订：原实现隐含依赖「只有 traditional 可用」，
      在配置了深度权重的环境下（如本地运行版）会失败 —— 这是环境依赖缺陷。
      现显式将其余内核置为不可用，使断言与环境无关。
    """
    from forensics.kernels import base as KB
    for name in ("open_vmunet", "doc_unet", "ui_unet", "dfst", "daily_image",
                 "daily_photo_dfst", "ai_generated", "default_pipeline"):
        cls = KB._REGISTRY.get(name)
        if cls is not None:
            monkeypatch.setattr(cls, "available", lambda self: False)
    k = get_provider()
    assert k is not None and k.provider == "traditional"

def test_profile_fuses_two_channels(tmp_path, monkeypatch):
    monkeypatch.setattr(OpenVMUNet, "analyze", _fake_deep(80.0))
    monkeypatch.setattr(TraditionalKernel, "analyze", _fake_trad(60.0))
    r = get_provider("daily_image").analyze(_make_img(tmp_path))

    assert r["status"] == "ok"
    assert r["score"] == round(0.7 * 80.0 + 0.3 * 60.0) == 74
    assert r["meta"]["profile"]["name"] == "日常图片检测"
    assert r["meta"]["profile"]["channels"] == ["open_vmunet", "traditional"]
    assert r["meta"]["profile"]["weights"] == {"deep": 0.7, "traditional": 0.3}
    assert r["meta"]["fusion"]["detail"]["weights"] == {"deep": 0.7, "traditional": 0.3}
    assert r["meta"]["deep"]["score"] == 80.0
    assert r["meta"]["traditional"]["score"] == 60.0
    assert r["heatmap_path"] == "outputs/masks/x_heatmap.png"   # 优先深度定位图
    assert r["source"] == "live"


def test_profile_conflict_uses_traditional(tmp_path, monkeypatch):
    """深度 <15 且传统 >=40 → 以传统分为最终分，并标记证据冲突（融合层规则）。"""
    monkeypatch.setattr(OpenVMUNet, "analyze", _fake_deep(10.0))
    monkeypatch.setattr(TraditionalKernel, "analyze", _fake_trad(50.0))
    r = get_provider("daily_image").analyze(_make_img(tmp_path))

    assert r["meta"]["fusion"]["score"] == 50.0
    assert r["meta"]["fusion"]["evidence_conflict"] is True
    assert r["score"] == 50.0


def test_profile_falls_back_when_deep_fails(tmp_path, monkeypatch):
    """深度通道不可用 → 最终分取传统分，mode=traditional_fallback、source=fallback。"""
    monkeypatch.setattr(OpenVMUNet, "analyze",
                        _fake_deep(None, status="failed", source=None))
    monkeypatch.setattr(TraditionalKernel, "analyze", _fake_trad(30.0))
    r = get_provider("daily_image").analyze(_make_img(tmp_path))

    assert r["status"] == "ok"
    assert r["score"] == 30.0
    assert r["meta"]["fusion"]["mode"] == "traditional_fallback"
    assert r["source"] == "fallback"
    assert r["heatmap_path"] == "outputs/heatmaps/x.png"        # 回落传统热力图


def test_profile_fails_gracefully_when_both_fail(tmp_path, monkeypatch):
    monkeypatch.setattr(OpenVMUNet, "analyze", _fake_deep(None, status="failed", source=None))
    monkeypatch.setattr(TraditionalKernel, "analyze", _fake_trad(None, status="failed"))
    r = get_provider("daily_image").analyze(_make_img(tmp_path))

    assert r["status"] == "failed"
    assert r["score"] is None
    assert r["message"]                    # 中文说明，不抛异常


# -------------------------------------------------------------------- 编排层
def test_run_analysis_accepts_daily_image_kernel(tmp_path, monkeypatch):
    monkeypatch.setattr(OpenVMUNet, "analyze", _fake_deep(80.0))
    monkeypatch.setattr(TraditionalKernel, "analyze", _fake_trad(60.0))
    res = analysis.run_analysis(_make_img(tmp_path), kernel="daily_image")

    assert "error" not in res
    assert res["kernel"] == "daily_image"
    assert res["profile"] == "日常图片检测"
    # 与 auto 相同的返回结构，便于路由层与报告层复用
    assert {"final", "traditional", "deep"} <= set(res)
    assert res["final"]["score"] == 74
    assert res["deep"]["score"] == 80.0
    assert res["traditional"]["score"] == 60.0


def test_run_analysis_lists_daily_image_in_valid_kernels():
    assert "daily_image" in analysis.VALID_KERNELS
    # 既有的内核名不得因新增而丢失
    for name in ("auto", "open_vmunet", "doc_unet", "traditional"):
        assert name in analysis.VALID_KERNELS


def test_pixel_cap_still_enforced_for_profile(tmp_path, monkeypatch):
    """能力包同样受像素上限约束（契约 §11.3）。"""
    big = tmp_path / "big.png"
    Image.new("RGB", (4100, 4100), (128, 128, 128)).save(big)
    res = analysis.run_analysis(str(big), kernel="daily_image")
    assert "error" in res and "过大" in res["error"]
