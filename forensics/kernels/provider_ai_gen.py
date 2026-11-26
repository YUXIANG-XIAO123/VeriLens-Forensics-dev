"""AI 生成图鉴别（整图级）：判断「这张图整体是不是 AI 生成 / 重绘」，不提供区域定位。

与 DFST 的分工
--------------
- DFST（`daily_photo_dfst`）：一张**真实照片**里某块区域被贴入 / 复制 / 抹除 → 定位到坐标
- 本内核（`ai_generated`）：**整幅图**由生成模型合成或大范围重绘 → 只给图像级概率，不给框

为什么需要它（2026-11-17 实测）
------------------------------
用户提交的 AI 梗图（Kobe 拉皮）在 DFST 上 score=0、概率峰值 0.02，原分辨率 3×3 切片最高 0.12：
整幅合成图内部统计一致，没有「真背景 + 假区域」的边界可比，篡改定位类模型对此无解。
本内核在该图上给出 P(AI)=0.956，可补上这个缺口。

模型与阈值
----------
`Organika/sdxl-detector`（Swin-B 图像分类，二分类 artificial / human；
AutoTrain 微调自 `umm-maybe/AI-image-detector`，训练集 `Colby/autotrain-data-sdxl-detection`），权重在
`weights/ai_gen/sdxl-detector/`（可用 `VERILENS_AI_GEN_DIR` 覆盖）。
概率直接用 0~100 分，沿用站内分档线（12/25/45/70），便于与其它内核同屏比较。

已知边界（实测）
----------------
- 站内 negative 真图 20 张：0/20 误报（均值 0.003）
- 老式低分辨率 / 网络转载图（IMD2020 orig）20 张：6/20 被判 AI，存在误报
- 手机大图（4096×3072，Xiaomi）整图缩到 224 后达 0.934，但原生分辨率切片为
  0.005 / 0.83 / 1.00 / 0.93 / 0.97 —— 整图概率不可信

证据门（2026-11-17 新增）
------------------------
整图概率只作参考，出结论前过两道门，任一不通过就下调结论、交 DFST 复核：
1. **相机 EXIF 门**：读到 Make / Model 等相机信息且 P(AI) < 0.99 → 按实拍处理，分数封顶 12；
2. **切片一致性门**：原生分辨率取 5 块（中心 + 4 角）各算 P(AI)，
   ≥2 块低于 0.10（强实拍证据）视为模型自相矛盾 → 分数封顶 45。
只有两道门都通过且 P(AI) ≥ 0.90 才判「AI 生成」。
"""
from __future__ import annotations

import os
import threading
import time

from ..fusion import W_DEEP, risk_band
from .base import KernelAdapter, register

PROFILE = {
    "key": "ai_generated",
    "name": "AI 生成图鉴别",
    "channels": ["ai_gen"],
    "weights": {"deep": W_DEEP},
    "trained_domain": "all_photo",
    "domain": "整图是否为 AI 生成 / 大范围重绘（图像级，不定位）",
    "not_applicable": ["局部拼接定位（请用 DFST / 传统线索）", "文档 / 截图域"],
    "scope_note": ("判断整幅图是否由生成模型合成或大范围重绘；只给图像级概率，"
                   "不给篡改区域；老图 / 二次压缩图存在误判可能"),
}

_NO_LOC_NOTE = "本选项为整图 AI 生成判定，不提供篡改区域定位；如需定位请改用 DFST 或传统线索。"
_MODEL_DIR_DEFAULT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "weights", "ai_gen", "sdxl-detector",
)
_MODEL_DIR = os.environ.get("VERILENS_AI_GEN_DIR") or _MODEL_DIR_DEFAULT

AI_SHORTCUT_THRESHOLD = 0.90   # P(AI) 达到该值且通过两道证据门才判 AI 生成
_CAMERA_GATE_P = 0.99          # 有相机 EXIF 时，只有极高概率才推翻
_CROP_HUMAN_MAX = 0.10         # 切片 P(AI) 低于此值视为「强实拍证据」
_CROP_HUMAN_MIN_COUNT = 2      # 至少 2 块强实拍证据 → 判定模型自相矛盾
_SCORE_CAP_CAMERA = 12         # 相机 EXIF 门通过后的分数封顶（「低」档）
_SCORE_CAP_INCONSISTENT = 45   # 切片矛盾时的分数封顶（「中」档）
_CROP_SIDE = 448               # 原生分辨率切片边长
_CROP_MIN_IMAGE = 512          # 短边小于此值不做切片

_lock = threading.Lock()
_cache: dict = {"model": None, "proc": None, "device": None, "label_idx": None}


def _load():
    """懒加载（首次约 1~2 s），全进程复用；失败抛异常由 analyze 兜住。"""
    if _cache["model"] is not None:
        return _cache
    with _lock:
        if _cache["model"] is not None:
            return _cache
        import torch
        from transformers import AutoImageProcessor, AutoModelForImageClassification

        device = "cuda" if torch.cuda.is_available() else "cpu"
        proc = AutoImageProcessor.from_pretrained(_MODEL_DIR, use_fast=True)
        model = AutoModelForImageClassification.from_pretrained(_MODEL_DIR).to(device).eval()
        labels = {i: str(v).lower() for i, v in model.config.id2label.items()}
        ai_idx = [i for i, v in labels.items()
                  if any(k in v for k in ("artificial", "fake", "ai", "generated", "sdxl"))]
        _cache.update({"model": model, "proc": proc, "device": device,
                       "label_idx": ai_idx or [0], "labels": labels})
        return _cache


def _camera_exif(im) -> dict | None:
    """读相机 EXIF（Make / Model）；无则返回 None。"""
    try:
        from PIL import ExifTags

        exif = im.getexif()
        named = {ExifTags.TAGS.get(k, k): v for k, v in exif.items()}
    except Exception:
        return None
    make = str(named.get("Make") or "").strip()
    model = str(named.get("Model") or "").strip()
    if not make and not model:
        return None
    return {"make": make or None, "model": model or None}


def _crop_probs(cache: dict, im) -> list[float]:
    """原生分辨率取 5 块（中心 + 4 角）算 P(AI)，用于检验整图判定是否自洽。"""
    import torch

    w, h = im.size
    if w < _CROP_MIN_IMAGE or h < _CROP_MIN_IMAGE:
        return []
    side = min(_CROP_SIDE, w // 2, h // 2)
    boxes = [
        ((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2),
        (0, 0, side, side),
        (w - side, 0, w, side),
        (0, h - side, side, h),
        (w - side, h - side, w, h),
    ]
    crops = [im.crop(b) for b in boxes]
    with torch.no_grad():
        logits = cache["model"](
            **cache["proc"](images=crops, return_tensors="pt").to(cache["device"])
        ).logits.softmax(-1)
    idx = cache["label_idx"]
    return [round(sum(float(row[i]) for i in idx), 4) for row in logits]


def _gate(p_ai: float, crops: list[float], camera: dict | None) -> dict:
    """两道证据门：相机 EXIF + 切片一致性；返回结论与封顶后的分数。"""
    crop_min = min(crops) if crops else None
    crop_max = max(crops) if crops else None
    crop_mean = round(sum(crops) / len(crops), 4) if crops else None
    human_votes = sum(1 for p in crops if p < _CROP_HUMAN_MAX)
    consistent = True if not crops else human_votes < _CROP_HUMAN_MIN_COUNT

    base = round(100 * p_ai)
    if p_ai >= _CAMERA_GATE_P:
        verdict, score = "ai", base
        note = f"整图 P(AI)={p_ai:.1%} ≥ {_CAMERA_GATE_P:.0%}，判定为 AI 生成。"
    elif camera:
        verdict, score = "camera_exif", min(base, _SCORE_CAP_CAMERA)
        who = " ".join(v for v in (camera.get("make"), camera.get("model")) if v)
        note = (f"整图 P(AI)={p_ai:.1%}，但检测到相机 EXIF（{who}），"
                "按实拍图处理，AI 判定不成立。")
    elif not consistent:
        verdict, score = "inconsistent", min(base, _SCORE_CAP_INCONSISTENT)
        note = (f"整图 P(AI)={p_ai:.1%}，但原生切片 P(AI) 为 "
                f"{crop_min:.1%}–{crop_max:.1%}，其中 {human_votes} 块低于 "
                f"{_CROP_HUMAN_MAX:.0%}（强实拍证据），AI 判定不可信。")
    elif p_ai >= AI_SHORTCUT_THRESHOLD:
        verdict, score = "ai", base
        note = (f"整图 P(AI)={p_ai:.1%}，切片未见强实拍证据"
                f"（最低 {crop_min:.1%}），判定为 AI 生成。"
                if crops else f"整图 P(AI)={p_ai:.1%}，判定为 AI 生成。")
    else:
        verdict, score = "uncertain", base
        note = f"整图 P(AI)={p_ai:.1%} 未达高置信线 {AI_SHORTCUT_THRESHOLD:.0%}，不判 AI 生成。"

    return {
        "verdict": verdict, "score": score,
        "camera_exif": camera, "crop_probs": crops,
        "crop_min": crop_min, "crop_max": crop_max, "crop_mean": crop_mean,
        "consistent": consistent, "note": note,
    }


@register
class AIGeneratedKernel(KernelAdapter):
    provider = "ai_generated"
    # 2026-11-26 实测（Owner）：三个开源整图分类器（Organika / Ateeqq / umm-maybe）
    #   在「生成人像 vs 真实截图 vs 真实照片」上都无法分出界线，见 #255。
    #   代码保留供研究与复现，但不再作为用户入口（selectable=False → 前端不进下拉）。
    #   要恢复入口，把下一行改为 True，并在 #255 补新的评测数据。
    selectable = False
    # 2026-11-26 实测（Owner）：三个开源整图分类器（Organika / Ateeqq / umm-maybe）
    #   在「生成人像 vs 真实截图 vs 真实照片」上都无法分出界线，见 #255。
    #   代码保留供研究与复现，但不再作为用户入口（selectable=False → 前端不进下拉）。
    #   要恢复入口，把下一行改为 True，并在 #255 补新的评测数据。
    selectable = False
    maturity = "experimental"
    domain = "photo"
    label = "AI 生成鉴别"
    scope_note = PROFILE["scope_note"]

    def available(self) -> bool:
        return os.path.isfile(os.path.join(_MODEL_DIR, "config.json"))

    def analyze(self, image_path: str) -> dict:
        t0 = time.time()
        from PIL import Image

        try:
            cache = _load()
            import torch

            src = Image.open(image_path)
            camera = _camera_exif(src)
            im = src.convert("RGB")
            w, h = im.size
            with torch.no_grad():
                probs = cache["model"](
                    **cache["proc"](images=im, return_tensors="pt").to(cache["device"])
                ).logits.softmax(-1)[0]
            p_ai = float(sum(float(probs[i]) for i in cache["label_idx"]))
            p_ai = min(1.0, max(0.0, p_ai))
            crops = _crop_probs(cache, im)
            gate = _gate(p_ai, crops, camera)
        except Exception as exc:  # 契约：绝不抛异常
            return self._failed(f"AI 生成鉴别失败：{type(exc).__name__}: {exc}")

        score = gate["score"]
        band = risk_band(score)
        ai_meta = {
            "probability": round(p_ai, 4),
            "model": "Organika/sdxl-detector",
            "image_size": [w, h],
            "decision": gate["verdict"],
            "threshold": AI_SHORTCUT_THRESHOLD,
            "camera_exif": gate["camera_exif"],
            "crop_probs": gate["crop_probs"],
            "crop_min": gate["crop_min"],
            "crop_max": gate["crop_max"],
            "crop_mean": gate["crop_mean"],
            "consistent": gate["consistent"],
            "gate_note": gate["note"],
        }
        deep = {
            "provider": "ai_gen", "status": "ok", "score": score,
            "mask_path": None, "heatmap_path": None, "overlay_path": None,
            "source": "live", "elapsed_ms": int((time.time() - t0) * 1000),
            "meta": {
                "ai_gen": ai_meta,
                "regions": [], "region_text": _NO_LOC_NOTE,
            },
        }
        final = {
            "score": score, "status": "ok",
            "risk_level": band["risk_level"], "risk_text": band["risk_text"],
            "conclusion": band["conclusion"], "evidence_conflict": False,
            "mode": "deep", "source": "live", "final_channel": "deep",
            "type": {"type": "unknown", "confidence": None, "sources": ["ai_gen"]},
            "ai_gen": ai_meta,
            "detail": {
                "kernel": {"provider": "ai_gen", "status": "ok", "score": score,
                           "score_raw": round(p_ai, 4), "source": "live"},
                "traditional": None,
                "weights": {"deep": W_DEEP, "traditional": 0.0},
                "band_scheme": "契约 §6（<=12 低 / <=25 轻度 / <=45 中 / <=70 高 / >70 严重）",
                "notes": [
                    f"整图 AI 生成概率 {p_ai:.1%}（Organika/sdxl-detector，图像级二分类）",
                    gate["note"],
                    "本内核只判定整图是否 AI 生成，不定位篡改区域；老图 / 二次压缩图可能误判。",
                ],
            },
        }
        # 复用 dfst 内核的区域描述口径：无区域时明确说明「不提供定位」
        final["localization"] = {
            "source": "deep", "mask_path": None, "heatmap_path": None, "overlay_path": None,
            "regions": [],
            "region_text": _NO_LOC_NOTE,
            "basis": "图像级分类，无掩膜",
        }
        return {
            "provider": self.provider, "status": "ok",
            "message": f"{PROFILE['name']}完成：{final['conclusion']}",
            "score": score, "mask_path": None, "heatmap_path": None, "overlay_path": None,
            "type_hint": "unknown", "elapsed_ms": deep["elapsed_ms"], "source": "live",
            "meta": {"profile": PROFILE, "deep": deep, "traditional": {}, "fusion": final},
        }

    @staticmethod
    def _failed(message: str) -> dict:
        return {
            "provider": "ai_generated", "status": "failed", "message": message, "score": None,
            "mask_path": None, "heatmap_path": None, "overlay_path": None,
            "type_hint": "unknown", "elapsed_ms": 0, "source": None, "meta": {},
        }
