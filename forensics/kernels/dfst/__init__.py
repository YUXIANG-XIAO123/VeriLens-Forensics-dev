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

定位（2026-11-17，2026-11-18 迁入本模块）
----------------------------------------
概率图阈值 0.5 取连通域，输出「画面方位 + 原图坐标」的中文描述，
供结果页 / 报告直接回答「哪里被改了」。函数原先在 `provider_dfst.py`，
随 DFST 模型定义外置一并迁到这里，不再单独保留一个内核实现。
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

LOC_THRESH = 0.5           # 定位连通域阈值（与论文 F1 口径一致）
_MAX_REGIONS = 5
_MIN_REGION_RATIO = 0.002  # 小于 0.2% 面积的连通域视为噪点，不进入定位描述

_GRID_NAME = (
    ("左上", "上方中部", "右上"),
    ("左侧中部", "中央", "右侧中部"),
    ("左下", "下方中部", "右下"),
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


def _image_size(image_path: str) -> tuple[int, int]:
    """原图尺寸（供定位描述把 224 网格坐标换算回原图坐标）。"""
    from PIL import Image

    with Image.open(image_path) as im:
        return im.size


def _cache_key(image_path: str, code_file: Path | None) -> str:
    digest = result_cache.sha256_of_file(image_path)
    code = f"{code_file.name}-{int(code_file.stat().st_mtime)}" if code_file else "no-code"
    return f"{digest}-dfst-{runtime.weight_fingerprint()}-{code}-{runtime.INFERENCE_CONFIG_VERSION}"


def locate_regions(prob: np.ndarray, thresh: float = LOC_THRESH) -> list[dict]:
    """把概率图二值化后取连通域，返回按面积降序的前 5 个可疑区域（224 网格坐标）。

    纯 numpy + 栈式洪泛：输入仅 224×224（最多 5 万像素），不值得为此引入 scipy。
    """
    binary = np.asarray(prob) >= thresh
    h, w = binary.shape
    seen = np.zeros((h, w), dtype=bool)
    min_area = max(1, int(round(_MIN_REGION_RATIO * h * w)))
    found: list[dict] = []
    for y0 in range(h):
        for x0 in range(w):
            if not binary[y0, x0] or seen[y0, x0]:
                continue
            stack = [(y0, x0)]
            seen[y0, x0] = True
            ys: list[int] = []
            xs: list[int] = []
            while stack:
                y, x = stack.pop()
                ys.append(y)
                xs.append(x)
                for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                    if 0 <= ny < h and 0 <= nx < w and binary[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
            if len(xs) < min_area:
                continue
            ys_a, xs_a = np.asarray(ys), np.asarray(xs)
            cx, cy = float(xs_a.mean()), float(ys_a.mean())
            found.append({
                "bbox_224": [int(xs_a.min()), int(ys_a.min()),
                             int(xs_a.max()) + 1, int(ys_a.max()) + 1],
                "center_224": [round(cx, 1), round(cy, 1)],
                "position": _GRID_NAME[min(2, int(cy * 3 / h))][min(2, int(cx * 3 / w))],
                "area_pct": round(len(xs) / (h * w) * 100, 2),
                "peak_prob": round(float(prob[ys_a, xs_a].max()), 4),
            })
    found.sort(key=lambda r: r["area_pct"], reverse=True)
    return found[:_MAX_REGIONS]


def region_text(regions: list[dict], prob: np.ndarray, size: tuple[int, int],
                thresh: float = LOC_THRESH) -> str:
    """把区域清单写成一句人话（供报告「改在哪」使用），并回填原图坐标。"""
    w, h = size
    if not regions:
        peak = float(np.max(prob)) if np.size(prob) else 0.0
        return (f"概率图未出现超过 {thresh:g} 的连通区域（峰值 {peak:.2f}），"
                "本次无法给出具体篡改位置。")
    ph, pw = prob.shape[:2]
    sx, sy = w / pw, h / ph
    marks = "①②③④⑤"
    parts = []
    for i, r in enumerate(regions):
        x0, y0, x1, y1 = r["bbox_224"]
        ox0, oy0 = int(round(x0 * sx)), int(round(y0 * sy))
        ox1, oy1 = int(round(x1 * sx)), int(round(y1 * sy))
        r["bbox_orig"] = [ox0, oy0, ox1, oy1]
        parts.append(
            f"{marks[i]}画面{r['position']}（约 {r['area_pct']:.2f}% 面积，"
            f"原图坐标 x {ox0}–{ox1}、y {oy0}–{oy1}，峰值 {r['peak_prob']:.2f}）"
        )
    head = f"检测到 {len(regions)} 处可疑区域：" if len(regions) > 1 else "检测到 1 处可疑区域："
    return (head + "；".join(parts)
            + f"。（按概率 ≥{thresh:g} 的连通域外接框定位，供人工复核，非篡改认定）")


@register
class DFSTKernel(KernelAdapter):
    provider = "dfst"
    maturity = "experimental"      # 域内已实测（Columbia），未做跨数据集泛化
    domain = "photo"
    label = "自然照片（实验室深度）"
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

            # 2026-11-17：定位到「哪一块」—— 供结果页/报告直接回答「哪里被改了」
            width, height = _image_size(image_path)
            regions = locate_regions(prob)
            loc_text = region_text(regions, prob, (width, height))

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
                "peak_prob": round(float(np.quantile(prob, 0.99)), 4),
                "tamper_ratio": round(float((prob >= runtime.SCORE_THRESHOLD).mean()), 4),
                "regions": regions,
                "region_text": loc_text,
                "loc_threshold": LOC_THRESH,
                "image_size": f"{width}x{height}",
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


__all__ = ["DFSTKernel", "locate_regions", "region_text", "LOC_THRESH"]
