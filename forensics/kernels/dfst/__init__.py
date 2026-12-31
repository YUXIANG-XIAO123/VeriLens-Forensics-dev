"""DFST-UNet 深度内核（实验室成果 · 自然照片域）。

定位
----
**不是**用户可选的独立入口，而是 `daily_image` 能力包的深度通道
（优先于开源 `open_vmunet`）。因此 `selectable = False`：不出现在内核下拉里，
避免出现「两个自然照片内核该选哪个」的问题。

排障与对照评测仍可通过 `get_provider("dfst")` 或 `/api/analyze` 的
`kernel="dfst"` 直接调用。

结论口径
--------
- 分数走全系统唯一聚合 `score_from_map`（契约 §12）
- 阈值 0.7 二值化；阳性面积 > 20% 时 `status="degraded"`、`score=None`，
  不按「篡改」采信（见 `runtime.AREA_GUARDRAIL` 的标定依据）
- 模型定义与权重不入库（实验室未发表资产），就绪判定见 `forensics.kernels.dfst.runtime`
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from ... import result_cache
from ...utils import score_from_map
from ..base import KernelAdapter, register
from . import runtime

SCOPE_NOTE = (
    "适用：自然拍摄照片的局部篡改（拼接 / 复制移动 / 移除）；"
    "不适用：UI 截图、文档 / 票据；阳性面积 >55%（过半图判红）不按篡改采信，转人工复核"
)


def _fail(message: str) -> dict:
    return {
        "provider": "dfst", "status": "failed", "message": message, "score": None,
        "mask_path": None, "heatmap_path": None, "overlay_path": None,
        "type_hint": None, "elapsed_ms": 0, "source": None, "meta": {},
    }


def _save_png(arr: np.ndarray, dest: Path) -> None:
    """落盘 PNG（PIL 支持中文路径；cv2.imwrite 在 Windows 下会静默失败）。"""
    from PIL import Image

    Image.fromarray(arr.astype("uint8")).save(dest)


def _cache_key(image_path: str, code_file: Path | None) -> str:
    digest = result_cache.sha256_of_file(image_path)
    code = f"{code_file.name}-{int(code_file.stat().st_mtime)}" if code_file else "no-code"
    return f"{digest}-dfst-{runtime.weight_fingerprint()}-{code}-{runtime.INFERENCE_CONFIG_VERSION}"


@register
class DFSTKernel(KernelAdapter):
    provider = "dfst"
    maturity = "experimental"      # 域内已实测（Columbia），未做跨数据集泛化
    domain = "photo"
    label = "自然照片（深度模型）"   # 2026-12-31：对外不出现「实验室」这类内部说法
    scope_note = SCOPE_NOTE
    selectable = False             # 仅作为 daily_image 的深度通道，不单独下拉

    def available(self) -> bool:
        return runtime.is_ready()

    def note(self) -> str:
        ok, reason = runtime.readiness()
        return "" if ok else reason

    def analyze(self, image_path: str) -> dict:
        t0 = time.time()
        ok, reason = runtime.readiness()
        if not ok:
            return _fail(f"深度内核未就绪：{reason}")
        try:
            code_file = runtime.code_path()
            key = _cache_key(image_path, code_file)
            cached = result_cache.get(key)
            if cached is not None:
                hit = dict(cached)
                hit["source"] = result_cache.SOURCE_CACHED
                hit["elapsed_ms"] = int((time.time() - t0) * 1000)
                return hit

            model, info = runtime.load_model()
            prob = runtime.predict(image_path, model=model)

            # 分数走唯一聚合（契约 §12）：用连续概率图，不先二值化
            score = score_from_map(prob.astype("float32"))
            mask = (prob >= runtime.SCORE_THRESHOLD).astype("uint8")
            prob_area = float(mask.mean())

            out_dir = Path(__file__).resolve().parents[3] / "outputs" / "masks"
            out_dir.mkdir(parents=True, exist_ok=True)
            stem = Path(image_path).stem
            mask_path = out_dir / f"{stem}_dfst_mask.png"
            heatmap_path = out_dir / f"{stem}_dfst_heatmap.png"
            _save_png(mask * 255, mask_path)
            _save_png(np.clip(prob, 0.0, 1.0) * 255, heatmap_path)

            guardrail = prob_area > runtime.AREA_GUARDRAIL
            meta = {
                "device": runtime.device(),
                "threshold": runtime.SCORE_THRESHOLD,
                "prob_area": round(prob_area, 4),
                "input_size": runtime.INPUT_SIZE,
                "missing_keys": info.get("missing_count", 0),
                "unexpected_keys": info.get("unexpected_count", 0),
                "matched_ratio": info.get("matched_ratio", 1.0),
                "inference_config_version": runtime.INFERENCE_CONFIG_VERSION,
                "trained_domain": "natural_photo",
                "scope_note": SCOPE_NOTE,
                "guardrail": {
                    "triggered": guardrail,
                    "area_limit": runtime.AREA_GUARDRAIL,
                    "raw_score": round(float(score), 2),
                },
                "measured": {
                    "dataset": "Columbia 4cam_splc / 4cam_auth（24 + 24 张，微调留出集）",
                    "f1": 0.842, "iou": 0.816, "fp": "1/24",
                    "known_fp": "24 张真实图中有 1 张被整片判红（阳性 41%），与大面积真拼接不可区分，"
                                 "只能靠人工复核兜底",
                    "note": "阈值 0.7；见 docs/深度内核跨域_DFST-UNet_20261116.md",
                },
            }

            if guardrail:
                # 过半图判红：属病态输出，不按篡改采信（阈值见 runtime.AREA_GUARDRAIL 的标定说明）
                meta["guardrail"]["message"] = (
                    f"阳性面积 {prob_area * 100:.1f}% 超过 {runtime.AREA_GUARDRAIL * 100:.0f}% 上限，"
                    "判为整图异常而非局部篡改"
                )
                result = {
                    "provider": self.provider,
                    "status": "degraded",
                    "message": f"深度内核未采信：{meta['guardrail']['message']}，建议人工复核",
                    "score": None,
                    "mask_path": str(mask_path),
                    "heatmap_path": str(heatmap_path),
                    "overlay_path": None,
                    "type_hint": "unknown",
                    "elapsed_ms": int((time.time() - t0) * 1000),
                    "source": result_cache.SOURCE_LIVE,
                    "meta": meta,
                }
            else:
                degraded = info.get("matched_ratio", 1.0) < runtime.MIN_KEY_MATCH_RATIO
                result = {
                    "provider": self.provider,
                    "status": "degraded" if degraded else "ok",
                    "message": ("深度内核分析完成（权重 key 匹配度不足，结果可能不可靠）"
                                if degraded else "深度内核分析完成"),
                    "score": None if degraded else round(float(score), 2),
                    "mask_path": str(mask_path),
                    "heatmap_path": str(heatmap_path),
                    "overlay_path": None,
                    "type_hint": "unknown",
                    "elapsed_ms": int((time.time() - t0) * 1000),
                    "source": result_cache.SOURCE_LIVE,
                    "meta": meta,
                }

            result["meta"]["cache_write_ok"] = result_cache.put(key, result)
            return result
        except Exception as exc:      # Fail Gracefully：任何异常不外抛
            return _fail(f"深度内核分析失败：{exc}")
