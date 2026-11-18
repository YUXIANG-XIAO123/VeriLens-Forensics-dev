"""默认选项（两级流水线）：先判整图是否 AI 生成，未命中再转 DFST 做局部篡改定位。

流程
----
1. `ai_generated`（Organika/sdxl-detector，Swin-B）先判整幅图是否 AI 生成 / 大范围重绘。
   P(AI) ≥ `AI_GEN_THRESHOLD` → **直接出结论**（不再跑 DFST），报告里给 AI 生成概率。
2. 否则视为「更像自然照片」→ 交给 `dfst` 做局部篡改检测与定位，
   `final = round(0.7 × dfst.score)`，并把 Swin-B 的概率作为辅助信息一并写入结论。

为什么阈值取 0.90
----------------
AI 生成鉴别器在老图 / 二次压缩图上有误报（实测 IMD2020 原图 6/20 被判 AI，均值 0.263），
而站内真实照片负样本 0/20 误报（均值 0.003）。为避免「把真实老照片直接判成 AI 生成、
跳过 DFST」这种不可逆短路，只在**高置信**（≥0.90，对应「严重」档）且**通过证据门**
（无相机 EXIF、原生切片一致偏高）时才短路。

失败处理
--------
- 两级内核都缺权重 → 本内核不可用，前端下拉里不出现。
- 第一级失败（异常）→ 跳过，直接走 DFST，并在结论里注明。
- 第二级 DFST 失败 → 如实返回失败，不拿第一级的低概率结论冒充篡改结论。
"""
from __future__ import annotations

import time

from ..fusion import W_DEEP, risk_band
from .base import KernelAdapter, get_provider, register
from .provider_ai_gen import AI_SHORTCUT_THRESHOLD
from .provider_daily_photo_dfst import DailyPhotoDfstKernel

AI_GEN_THRESHOLD = AI_SHORTCUT_THRESHOLD   # P(AI) 达到该值且通过证据门才短路
AI_MODEL_NAME = "Organika/sdxl-detector"

PROFILE = {
    "key": "default_pipeline",
    "name": "默认选项（先 AI 生成，后 DFST 定位）",
    "channels": ["ai_gen", "dfst"],
    "weights": {"deep": W_DEEP},
    "trained_domain": "natural_photo",
    "domain": "先判整图是否 AI 生成；未命中再做自然照片的局部篡改定位",
    "not_applicable": ["UI 截图", "手机拍摄的文档 / 票据"],
    "scope_note": ("两步：① Swin-B 先判整图是否 AI 生成，高置信时直接出结论；"
                   "② 否则交给 DFST 定位局部篡改（拼接 / 复制 / 修补）。"
                   "UI 截图、拍摄文档不适用"),
}


def _failed(message: str, elapsed_ms: int = 0) -> dict:
    return {
        "provider": PROFILE["key"], "status": "failed", "message": message, "score": None,
        "mask_path": None, "heatmap_path": None, "overlay_path": None,
        "type_hint": "unknown", "elapsed_ms": elapsed_ms, "source": None, "meta": {},
    }


@register
class DefaultPipelineKernel(KernelAdapter):
    """默认选项：Swin-B 整图判定 → 未命中再 DFST 定位。"""

    provider = "default_pipeline"
    maturity = "experimental"
    domain = "photo"
    label = "默认选项（AI 生成 → DFST 定位）"
    scope_note = PROFILE["scope_note"]

    def available(self) -> bool:
        ai = get_provider("ai_generated")
        dfst = get_provider("dfst")
        return bool(ai and ai.available() and dfst and dfst.available())

    def analyze(self, image_path: str) -> dict:
        t0 = time.time()
        ai_res = self._run_ai(image_path)
        p_ai = self._ai_probability(ai_res)
        gate = self._ai_gate(ai_res)

        if (p_ai is not None and p_ai >= AI_GEN_THRESHOLD
                and (gate or {}).get("verdict") == "ai"):
            return self._ai_branch(ai_res, p_ai, int((time.time() - t0) * 1000))
        return self._dfst_branch(image_path, p_ai, gate, int((time.time() - t0) * 1000))

    # ------------------------------------------------------------ 一级：AI 生成
    @staticmethod
    def _run_ai(image_path: str) -> dict | None:
        provider = get_provider("ai_generated")
        if provider is None or not provider.available():
            return None
        try:
            return provider.analyze(image_path)
        except Exception:      # 一级异常不阻断二级
            return None

    @staticmethod
    def _ai_probability(ai_res: dict | None) -> float | None:
        if not isinstance(ai_res, dict) or ai_res.get("status") != "ok":
            return None
        final = (ai_res.get("meta") or {}).get("fusion") or {}
        value = (final.get("ai_gen") or {}).get("probability")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None

    @staticmethod
    def _ai_gate(ai_res: dict | None) -> dict | None:
        """一级内核的证据门结论（verdict / note / 相机 EXIF / 切片统计）。"""
        if not isinstance(ai_res, dict) or ai_res.get("status") != "ok":
            return None
        final = (ai_res.get("meta") or {}).get("fusion") or {}
        ai = final.get("ai_gen") or {}
        if not ai.get("decision"):
            return None
        return {
            "verdict": ai.get("decision"),
            "note": ai.get("gate_note"),
            "camera_exif": ai.get("camera_exif"),
            "crop_min": ai.get("crop_min"),
            "crop_max": ai.get("crop_max"),
        }

    def _ai_branch(self, ai_res: dict, p_ai: float, elapsed_ms: int) -> dict:
        """短路分支：整图判为 AI 生成，直接出结论（复用 ai_generated 的 final）。"""
        meta = ai_res.get("meta") or {}
        final = dict(meta.get("fusion") or {})
        deep = meta.get("deep") or {}

        final["pipeline"] = {
            "stage": "ai_generated",
            "short_circuit": True,
            "ai_probability": round(p_ai, 4),
            "threshold": AI_GEN_THRESHOLD,
            "note": (f"Swin-B 判定 AI 生成概率 {p_ai:.1%} ≥ {AI_GEN_THRESHOLD:.0%}，"
                     "且通过相机 EXIF / 切片一致性证据门，直接出结论，未运行 DFST。"),
        }
        final.setdefault("detail", {}).setdefault("notes", []).append(
            f"流水线：① Swin-B P(AI)={p_ai:.1%} ≥ 阈值 {AI_GEN_THRESHOLD:.0%} → "
            "按 AI 生成图出结论；② 未运行 DFST（整图合成无局部边界可比）。"
        )
        return {
            "provider": self.provider,
            "status": "ok",
            "message": f"默认选项完成：{final.get('conclusion', '')}（AI 生成判定命中）",
            "score": final.get("score"),
            "mask_path": None, "heatmap_path": None, "overlay_path": None,
            "type_hint": "unknown",
            "elapsed_ms": elapsed_ms,
            "source": final.get("source") or "live",
            "meta": {"profile": PROFILE, "deep": deep, "traditional": {}, "fusion": final},
        }

    # ------------------------------------------------------------ 二级：DFST
    def _dfst_branch(self, image_path: str, p_ai: float | None,
                     gate: dict | None, elapsed_ms: int) -> dict:
        provider = get_provider("dfst")
        if provider is None:
            return _failed("默认选项失败：DFST 内核未注册（dfst）", elapsed_ms)
        deep = provider.analyze(image_path)
        final = DailyPhotoDfstKernel._final_from(deep)

        if p_ai is None:
            ai_note = "Swin-B 未给出可用概率（内核缺失或异常），直接转 DFST 做局部篡改定位。"
            decision = "unavailable"
        elif gate and gate.get("verdict") == "camera_exif":
            who = gate.get("camera_exif") or {}
            who_text = " ".join(v for v in (who.get("make"), who.get("model")) if v)
            ai_note = (f"Swin-B 整图 P(AI)={p_ai:.1%}，但检测到相机 EXIF（{who_text}），"
                       "AI 判定不成立，转 DFST 做局部篡改定位。")
            decision = "camera_exif"
        elif gate and gate.get("verdict") == "inconsistent":
            ai_note = (f"Swin-B 整图 P(AI)={p_ai:.1%}，但原生切片"
                       f"{gate.get('crop_min', 0):.1%}–{gate.get('crop_max', 0):.1%} 自相矛盾，"
                       "AI 判定不可信，转 DFST 做局部篡改定位。")
            decision = "inconsistent"
        else:
            ai_note = (f"Swin-B P(AI)={p_ai:.1%} < 阈值 {AI_GEN_THRESHOLD:.0%}，"
                       "按自然照片转 DFST 做局部篡改定位。")
            decision = "below_threshold"

        final["pipeline"] = {
            "stage": "dfst",
            "short_circuit": False,
            "ai_probability": None if p_ai is None else round(p_ai, 4),
            "threshold": AI_GEN_THRESHOLD,
            "note": ai_note,
        }
        if p_ai is not None:
            # 辅助信息：报告里单列「AI 生成概率」，但结论仍由 DFST 给
            final["ai_gen"] = {
                "probability": round(p_ai, 4),
                "model": AI_MODEL_NAME,
                "decision": decision,
                "threshold": AI_GEN_THRESHOLD,
                "gate_note": (gate or {}).get("note"),
            }
        if isinstance(final.get("detail"), dict):
            final["detail"].setdefault("notes", []).append("流水线：" + ai_note)

        if final.get("status") == "failed":
            return _failed(
                f"默认选项失败：{ai_note} DFST 未给出可用结论（{deep.get('message')}）",
                elapsed_ms,
            )

        band = risk_band(final["score"])
        return {
            "provider": self.provider,
            "status": "ok",
            "message": f"默认选项完成：{band['conclusion']}",
            "score": final.get("score"),
            "mask_path": deep.get("mask_path"),
            "heatmap_path": deep.get("heatmap_path"),
            "overlay_path": deep.get("overlay_path"),
            "type_hint": "unknown",
            "elapsed_ms": elapsed_ms,
            "source": final.get("source") or "live",
            "meta": {"profile": PROFILE, "deep": deep, "traditional": {}, "fusion": final},
        }


__all__ = ["DefaultPipelineKernel", "PROFILE", "AI_GEN_THRESHOLD", "_NO_LOC_NOTE"]
