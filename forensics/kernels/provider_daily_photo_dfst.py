"""日常图片检测（DFST 专项能力包）：只跑 DFST-UNet 深度通道，不融合传统线索。

为什么单列一个选项
------------------
站内「日常图片」原有能力包 `daily_image` 是 open_vmunet + 传统融合；
DFST-UNet 是另一个模型（Swin-Unet + 高频分支），两者判分尺度与响应分布都不同，
混在一个选项里会让用户无法判断「这次到底是哪个模型下的结论」。
故单开 `daily_photo_dfst`：**只取 DFST 一路分数**，传统通道不参与，也不额外跑。

分数口径
--------
与其它显式选定内核一致（D13 域门控）：`final = round(0.7 × dfst.score)`，
分档线（12 / 25 / 45 / 70）不变，便于与既有内核横向比较。

能力边界（实测见 docs/DFST接入_实验记录_20261117.md）
----------------------------------------------------
- ✅ 适用：自然照片的拼接 / 同图复制 / 移除修补，能给出像素级定位与「哪里被改了」的文字描述
- ❌ 不适用：UI 截图、手机拍摄的文档 / 票据（不属训练域）
- ⚠️ 已知短板：整图缩到 224 推理，大图上的小篡改会被稀释；强压缩 / 二次转发图高频信号丢失
"""
from __future__ import annotations

import time

from ..fusion import W_DEEP, risk_band
from .base import KernelAdapter, register

PROFILE = {
    "key": "daily_photo_dfst",
    "name": "日常图片检测 · DFST-UNet",
    "channels": ["dfst"],
    "weights": {"deep": W_DEEP},
    "trained_domain": "natural_photo",
    "domain": "自然拍摄照片的局部篡改检测与定位",
    "not_applicable": ["UI 截图", "手机拍摄的文档 / 票据", "强压缩 / 二次转发图"],
    "scope_note": ("适用：自然照片的拼接 / 同图复制 / 移除修补，含像素级定位；"
                   "不适用：UI 截图、拍摄文档 / 票据；细小篡改与强压缩图可能漏检"),
}


def _failed(message: str) -> dict:
    return {
        "provider": PROFILE["key"], "status": "failed", "message": message, "score": None,
        "mask_path": None, "heatmap_path": None, "overlay_path": None,
        "type_hint": "unknown", "elapsed_ms": 0, "source": None, "meta": {},
    }


@register
class DailyPhotoDfstKernel(KernelAdapter):
    """日常图片 · DFST 专项：单模型出分，定位产物直接取 DFST 的掩膜 / 热力图。"""

    provider = "daily_photo_dfst"
    maturity = "experimental"
    domain = "photo"
    label = "日常图片（照片）· DFST-UNet 定位（仅深度）"
    scope_note = PROFILE["scope_note"]

    def available(self) -> bool:
        from .base import get_provider

        p = get_provider("dfst")
        return bool(p is not None and p.available())

    def analyze(self, image_path: str) -> dict:
        t0 = time.time()
        from .base import get_provider

        provider = get_provider("dfst")
        if provider is None:
            return _failed("DFST 内核未注册（dfst）")
        deep = provider.analyze(image_path)
        final = self._final_from(deep)
        return {
            "provider": self.provider,
            "status": final["status"],
            "message": f"{PROFILE['name']}完成：{final['conclusion']}",
            "score": final["score"],
            "mask_path": deep.get("mask_path"),
            "heatmap_path": deep.get("heatmap_path"),
            "overlay_path": deep.get("overlay_path"),
            "type_hint": "unknown",
            "elapsed_ms": int((time.time() - t0) * 1000),
            "source": final["source"],
            # 结构与 daily_image 对齐：编排层 run_profile 统一消费 fusion / deep / traditional
            "meta": {"profile": PROFILE, "deep": deep, "traditional": {}, "fusion": final},
        }

    @staticmethod
    def _final_from(deep: dict) -> dict:
        """把 DFST 单通道结果整理成与 fuse() 同 schema 的最终结论（只取深度分）。"""
        raw = deep.get("score")
        status = deep.get("status")
        base_detail = {
            "kernel": {
                "provider": deep.get("provider"),
                "status": status,
                "score": raw,
                "score_raw": raw,
                "source": deep.get("source"),
                "message": deep.get("message"),
            },
            "traditional": None,
            "weights": {"deep": W_DEEP, "traditional": 0.0},
            "domain_gate": {
                "enabled": True,
                "scheme": "DFST 专项（仅深度，无传统通道）",
                "note": f"final = round({W_DEEP:g} × 深度分)",
            },
            "band_scheme": "契约 §6（<=12 低 / <=25 轻度 / <=45 中 / <=70 高 / >70 严重）",
        }
        if status != "ok" or not isinstance(raw, (int, float)) or isinstance(raw, bool):
            return {
                "score": None, "status": "failed",
                "risk_level": "未知", "risk_text": "未知",
                "conclusion": "分析失败：DFST 内核不可用，无可用结论。",
                "evidence_conflict": False, "mode": "none", "source": None,
                "final_channel": None,
                "type": {"type": "unknown", "confidence": None, "sources": []},
                "detail": dict(base_detail, notes=[f"DFST 状态={status}：{deep.get('message')}"]),
            }
        score = round(W_DEEP * float(raw))
        band = risk_band(score)
        return {
            "score": score,
            "status": "ok",
            "risk_level": band["risk_level"],
            "risk_text": band["risk_text"],
            "conclusion": band["conclusion"],
            "evidence_conflict": False,
            "mode": "deep",
            "source": deep.get("source") or "live",
            "final_channel": "deep",
            "type": {"type": "unknown", "confidence": None, "sources": ["kernel"]},
            "detail": dict(base_detail, notes=[
                f"DFST 专项：final = round({W_DEEP:g} × {float(raw):g}) = {score}；"
                "未启用传统通道（本选项只跑 DFST）。",
            ]),
        }
