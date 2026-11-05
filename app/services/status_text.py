"""错误与降级提示文案的唯一运行时来源（Issue #209 / B-U4）。

四类状态各一句标准文案（「降级」有两种触发，各一句）：
    域不匹配    interpretation.status = "mismatched"
    实验性      interpretation.status = "experimental"
    降级·通道   final.status = "degraded"
    降级·回退   final.mode = "traditional_fallback" 且深度**确实尝试过**
    失败        final.status = "failed"

「降级·回退」的判定依据：`final["deep_attempted"]`（由 `run_analysis` / `run_profile`
写入）。用户显式选 `kernel="traditional"` 时 `deep={}`、`deep_attempted=False`，
同一路径但不报降级——那是「本来就没请求深度」，不是降级。

三处渲染（结果页 / 报告页 / PDF）都读取本模块：
- `/api/analyze` 的 `notices` 由 `build_notices()` 生成，前端只展示 `label` + `message`；
- PDF 的 `build_report_payload()` 使用同一份常量，不另写文案。
文档镜像：`docs/错误提示文案表_20261105.md`（改文案时两处一起改）。
"""
from __future__ import annotations

# label 是短标签（前端提示标题 / PDF 字段值），message 是一句话说明。
NOTICE_COPY = {
    "mismatched": {
        "label": "域不匹配",
        "message": "当前内核不适用于该图像域：模型虽输出了分数，但该分数不构成篡改证据，"
                   "不可直接作为篡改结论，请改用适配当前图像域的内核重新检测。",
        "level": "danger",
    },
    "experimental": {
        "label": "实验性",
        "message": "图像域识别把握不足或内核跨风格泛化尚未完成（实验性），"
                   "本结果不可直接作为篡改结论，建议人工复核。",
        "level": "warning",
    },
    "degraded": {
        "label": "降级",
        "message": "部分通道不可用或权重匹配度不足，本次结果处于降级状态，"
                   "结论仅可作辅助参考，不可直接作为篡改结论，建议人工复核。",
        "level": "warning",
    },
    "fallback": {
        "label": "降级",
        "message": "深度通道不可用（超时或异常），本次结果由传统线索回退产出，"
                   "不可直接作为篡改结论，建议人工复核。",
        "level": "warning",
    },
    "failed": {
        "label": "失败",
        "message": "深度与传统通道均不可用，本次未产出可用结论，不可直接作为篡改结论，"
                   "请核对输入图像后重新检测。",
        "level": "danger",
    },
}

_NORMAL = {"label": "正常", "message": "", "level": ""}


def copy_for(kind: str) -> dict:
    """取某个状态的文案；未知状态按正常处理。"""
    return NOTICE_COPY.get(str(kind), _NORMAL)


def build_notices(final: dict | None, interpretation: dict | None) -> list[dict]:
    """汇总本次结果需要展示的提示（顺序：解释状态 → 最终状态）。

    返回 `[{"kind", "label", "message", "level"}, ...]`，前端与 PDF 直接渲染，
    不自行判断状态、也不各自维护文案。
    """
    notices: list[dict] = []

    interp_status = (interpretation or {}).get("status")
    if interp_status in ("mismatched", "experimental"):
        notices.append({"kind": interp_status, **copy_for(interp_status)})

    final = final or {}
    final_status = final.get("status")
    if final_status in ("degraded", "failed"):
        notices.append({"kind": final_status, **copy_for(final_status)})
    elif final.get("mode") == "traditional_fallback" and final.get("deep_attempted") is True:
        # 深度尝试过但失败 → 传统回退，属降级（Issue #209）。
        # 显式选传统内核（deep_attempted=False）走同一条融合路径，但不报降级。
        notices.append({"kind": "fallback", **copy_for("fallback")})

    return notices
