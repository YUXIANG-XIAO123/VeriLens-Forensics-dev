"""四类状态提示文案测试（Issue #209 / B-U4）。

锁三件事：
1. `status_text.NOTICE_COPY` 是唯一文案来源，四类状态各一句、互不重复；
2. `describe_interpretation` 产出 `label` + `message`，且与常量逐字一致；
3. 结果页 / 报告页 / PDF 都读取同一份 `notices`，前端不再硬编码状态文案；
4. 传统回退只在「深度尝试过但失败」时算降级，显式选传统内核不报降级。
"""
from pathlib import Path

import pytest
from pypdf import PdfReader

from app.services import analysis
from app.services import report_generator as rg
from app.services.status_text import NOTICE_COPY, build_notices, copy_for

ROOT = Path(__file__).resolve().parents[1]
STATES = ("mismatched", "experimental", "degraded", "failed")


def _pdf_text(path) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def _analysis(final_status="ok", interp_status="normal"):
    """构造 report payload 入参；final_status="fallback" 表示深度失败后的传统回退。"""
    final = {
        "score": 0 if final_status != "failed" else None,
        "status": final_status,
        "risk_level": "低",
        "risk_text": "低风险",
        "conclusion": "未发现明显篡改痕迹。",
        "mode": "deep",
        "source": "live",
        "final_channel": "deep",
        "type": {"type": "unknown", "confidence": None, "sources": []},
    }
    if final_status == "fallback":
        final.update(status="ok", mode="traditional_fallback", source="fallback",
                     final_channel="traditional", score=30, deep_attempted=True)
    return {
        "final": final,
        "interpretation": {
            "status": interp_status,
            "label": copy_for(interp_status)["label"],
            "message": copy_for(interp_status)["message"],
            "guess_domain": "ui",
            "guess_confidence": 0.97,
            "kernel_maturity": "experimental",
            "selection_source": "manual",
        },
    }


def test_four_states_have_unique_standard_copy():
    labels = [NOTICE_COPY[k]["label"] for k in STATES]
    messages = [NOTICE_COPY[k]["message"] for k in STATES]
    assert len(set(labels)) == 4, "四类状态的短标签必须互不相同"
    assert len(set(messages)) == 4, "四类状态的说明必须互不相同"
    for kind in STATES:
        assert NOTICE_COPY[kind]["label"].strip()
        assert NOTICE_COPY[kind]["message"].strip()
        assert NOTICE_COPY[kind]["level"] in ("danger", "warning")


def test_describe_interpretation_returns_label_and_message():
    """后端不再是「只有 message」：mismatched / experimental 都要带 label。"""
    mismatched = analysis.describe_interpretation("traditional", "ui", 0.97)
    assert mismatched["status"] == "mismatched"
    assert mismatched["label"] == NOTICE_COPY["mismatched"]["label"]
    assert mismatched["message"] == NOTICE_COPY["mismatched"]["message"]
    # 文案给的操作用户做得到：改的是域确认那步选的内核，不是图片类型
    assert "请改选与图片类型匹配的检测方法重新检测" in mismatched["message"]
    assert "更换图像类型" not in mismatched["message"]

    # 域不确定 → experimental；与「内核成熟度不足」共用同一句标准文案
    experimental = analysis.describe_interpretation("traditional", None, None)
    assert experimental["status"] == "experimental"
    assert experimental["label"] == NOTICE_COPY["experimental"]["label"]
    assert experimental["message"] == NOTICE_COPY["experimental"]["message"]


@pytest.mark.parametrize("kind", STATES + ("fallback",))
def test_payload_uses_same_notice_copy(kind):
    if kind in ("mismatched", "experimental"):
        data = _analysis(final_status="ok", interp_status=kind)
    else:
        data = _analysis(final_status=kind, interp_status="normal")

    payload = rg.build_report_payload(data)
    notices = payload["notices"]
    assert len(notices) == 1, f"{kind} 应只产出一条提示"
    notice = notices[0]
    assert notice["label"] == NOTICE_COPY[kind]["label"]
    assert notice["message"] == NOTICE_COPY[kind]["message"]
    assert notice["level"] == NOTICE_COPY[kind]["level"]

    if kind in ("mismatched", "experimental"):
        assert dict(payload["verdict_fields"])["结果解释状态"] == NOTICE_COPY[kind]["label"]


@pytest.mark.parametrize("kind", STATES + ("fallback",))
def test_pdf_renders_label_and_message_verbatim(kind, tmp_path):
    """PDF 与页面同源：label 与 message 都出现在报告文本里（去掉折行空白后逐字比对）。"""
    if kind in ("mismatched", "experimental"):
        data = _analysis(final_status="ok", interp_status=kind)
    else:
        data = _analysis(final_status=kind, interp_status="normal")

    result = rg.generate_report(data, out_dir=tmp_path / "reports")
    assert result["success"] is True, result
    text = "".join(_pdf_text(result["data"]["path"]).split())
    assert "".join(NOTICE_COPY[kind]["label"].split()) in text
    assert "".join(NOTICE_COPY[kind]["message"].split()) in text


def test_build_notices_orders_interpretation_then_final_status():
    assert [n["kind"] for n in build_notices(
        {"status": "degraded"}, {"status": "mismatched"})] == ["mismatched", "degraded"]
    assert build_notices({"status": "ok"}, {"status": "normal"}) == []


def test_traditional_fallback_without_flag_has_no_notice():
    """最小 final（无 deep_attempted）：无法区分「没请求深度」，按未知不提示。"""
    final = {"status": "ok", "mode": "traditional_fallback", "source": "fallback"}
    assert build_notices(final, {"status": "normal"}) == []


def test_traditional_fallback_after_deep_failure_is_degraded():
    """深度尝试过但失败 → 传统回退，要给「降级」通知（Issue #209）。"""
    final = {"status": "ok", "mode": "traditional_fallback", "source": "fallback",
             "deep_attempted": True}
    notices = build_notices(final, {"status": "normal"})
    assert len(notices) == 1
    assert notices[0]["kind"] == "fallback"
    assert notices[0]["label"] == NOTICE_COPY["fallback"]["label"]
    assert notices[0]["message"] == NOTICE_COPY["fallback"]["message"]


def test_traditional_only_mode_is_not_degraded():
    """用户显式选传统内核（deep_attempted=False）走同一路径，但不是降级。"""
    final = {"status": "ok", "mode": "traditional_fallback", "source": "fallback",
             "deep_attempted": False}
    assert build_notices(final, {"status": "normal"}) == []


def test_frontend_does_not_hardcode_status_copy():
    """前端只渲染 notices 的 label/message，旧版写死的两句标题必须已删除。"""
    sources = {
        "结果页": ROOT / "app" / "templates" / "index.html",
        "报告页": ROOT / "app" / "templates" / "report.html",
        "候选稿": ROOT / "app" / "static" / "revamp" / "revamp.js",
    }
    for name, path in sources.items():
        src = path.read_text(encoding="utf-8")
        assert "notices" in src, f"{name} 未读取后端 notices"
        assert "n.label" in src and "n.message" in src, f"{name} 未渲染 label/message"
        assert "域不匹配：不可直接作为篡改结论" not in src, f"{name} 仍在硬编码状态文案"
        assert "实验性：不可直接作为篡改结论" not in src, f"{name} 仍在硬编码状态文案"
