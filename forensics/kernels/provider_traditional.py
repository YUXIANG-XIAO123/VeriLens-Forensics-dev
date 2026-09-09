"""传统取证内核（契约 v1 §4）：包装 forensics/traditional 引擎，始终可用。

状态：骨架版 —— run_traditional 当前返回占位结果（见 forensics/traditional），
由 Issue #4（庾杨发）实现真实四线索后自动生效。
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from .base import KernelAdapter, register


@register
class TraditionalKernel(KernelAdapter):
    provider = "traditional"
    label = "传统取证线索（ELA/噪声/JPEG ghost/边缘）"

    def available(self) -> bool:
        # 无外部权重依赖，始终可用（Fail Gracefully 的兜底内核）
        return True

    def analyze(self, image_path: str) -> dict:
        t0 = time.time()
        try:
            from ..traditional import run_traditional

            trad = run_traditional(image_path)
            heat = (np.clip(trad["heatmap"], 0.0, 1.0) * 255).astype(np.uint8)
            stem = Path(image_path).stem
            out_dir = Path(__file__).resolve().parents[2] / "outputs" / "heatmaps"
            out_dir.mkdir(parents=True, exist_ok=True)
            p = out_dir / f"{stem}_trad_heatmap.png"
            # Windows 中文路径安全写法：imencode + 二进制写盘
            import cv2

            ok, buf = cv2.imencode(".png", heat)
            if ok:
                with open(p, "wb") as f:
                    f.write(buf.tobytes())
            return {
                "provider": self.provider,
                "status": "ok",
                "message": "传统取证线索分析完成（骨架版，待 #4 接入真实算法）",
                "score": float(trad["score"]),
                "mask_path": str(p),
                "heatmap_path": str(p),
                "overlay_path": None,
                "type_hint": None,
                "elapsed_ms": int((time.time() - t0) * 1000),
                "meta": {"regions": int(trad["regions"]), "maps": list(trad["maps"].keys())},
            }
        except Exception as exc:  # Fail Gracefully：任何异常都不外抛
            return {
                "provider": self.provider,
                "status": "failed",
                "message": f"传统分析失败：{exc}",
                "score": None,
                "mask_path": None,
                "heatmap_path": None,
                "overlay_path": None,
                "type_hint": None,
                "elapsed_ms": 0,
                "meta": {},
            }
