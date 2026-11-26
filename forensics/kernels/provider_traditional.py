"""传统取证内核（契约 v1 §4）：包装 forensics/traditional 引擎，始终可用。

状态：可用 —— run_traditional 为真实四线索实现（ELA / 噪声 / JPEG-ghost / 边缘，
Issue #4 已交付）；本内核无外部权重依赖，作为 Fail Gracefully 的兜底内核。
降级透明：线索失败时透传 run_traditional 的 status / message（契约 §7.2）。
来源标注：传统引擎无缓存路径，成功时输出 `source="live"`（契约 §13.5）。
定位产物（2026-10-30，#186）：`heatmap_path` 为综合热力图，`mask_path` 为同一热图
按 0.5 二值化的掩膜（阈值与 ui_unet 一致）。此前两者指向同一文件，展示层把灰度热图
当二值掩膜用，语义不对。
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from .base import KernelAdapter, register


@register
class TraditionalKernel(KernelAdapter):
    provider = "traditional"
    maturity = "stable"   # 2026-09-19 声明
    domain = "splice"
    label = "拼接与合成"
    # Issue #84/#75：与 analyze meta 中的 scope_note 同源同文
    scope_note = ("适用：拼接类篡改（不同来源图块压缩历史不一致）；"
                  "不适用：UI 截图（实测恒为 0）、同图复制（copy-move）")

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

            # 2026-10-30（#186）：掩膜与热图分离 —— mask_path 必须是二值图。
            mp = out_dir / f"{stem}_trad_mask.png"
            mask_u8 = ((np.clip(trad["heatmap"], 0.0, 1.0) >= 0.5).astype(np.uint8)) * 255
            ok2, buf2 = cv2.imencode(".png", mask_u8)
            if ok2:
                with open(mp, "wb") as f:
                    f.write(buf2.tobytes())
            return {
                "provider": self.provider,
                "status": trad.get("status", "ok"),
                "message": trad.get("message", "传统取证线索分析完成"),
                "score": float(trad["score"]),
                "mask_path": str(mp),
                "heatmap_path": str(p),
                "overlay_path": None,
                "type_hint": None,
                "elapsed_ms": int((time.time() - t0) * 1000),
                "source": "live",  # 传统引擎无缓存，本次必然实跑（契约 §13.5）
                "meta": {
                    "regions": int(trad["regions"]),
                    "maps": list(trad["maps"].keys()),
                    # 2026-11-26：线索图降采样网格（24×12，按各自最大值归一），
                    #   供结果页做「区域级证据卡」——不传原始线索图，体积可控。
                    "clue_grid": _clue_grid(trad.get("maps") or {}),
                    # 2026-09-28（Q3）：线索相对贡献（可序列化的百分比摘要），
                    #   供 forensics/method_note.py 生成「篡改手法说明」时判断主导线索。
                    #   线索图本身是 numpy 数组，不进 meta、不进 JSON。
                    "clue_contrib": trad.get("clue_contrib"),
                    # 2026-09-17：条件线索与门限透明化（ELA/ghost 仅在有 JPEG 压缩历史时参与）
                    "jpeg_history": trad.get("jpeg_history"),
                    "excluded_clues": trad.get("excluded_clues"),
                    "weights": trad.get("weights"),
                    "threshold": trad.get("threshold"),
                    # 2026-10-30（#186）：掩膜语义与阈值显式声明
                    "mask_semantics": "pixel",
                    "mask_thresh": 0.5,
                    # 2026-09-18 Owner：补域声明（供结果页展示"适用性说明"）
                    "trained_domain": "splicing",
                    "scope_note": ("适用：拼接类篡改（不同来源图块压缩历史不一致）；"
                                   "不适用：UI 截图（实测恒为 0）、同图复制（copy-move）"),
                    "measured": {"splicing_pass_rate": "12/25 (48%)",
                                 "clean_photo_false_positive": "0/40",
                                 "note": "Columbia 数据集；未在其他域系统评测"},
                },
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
                "source": None,  # 失败无可用来来源（契约 §13.4）
                "meta": {},
            }

GRID_W, GRID_H = 24, 12


def _clue_grid(maps: dict) -> dict:
    """四线索 → 24×12 归一化网格，供前端按框取区域证据。失败返回空。"""
    try:
        import cv2
        import numpy as np
    except Exception:
        return {}
    out = {}
    for name, arr in maps.items():
        try:
            a = np.asarray(arr, dtype="float32")
            if a.ndim != 2 or a.size == 0:
                continue
            small = cv2.resize(a, (GRID_W, GRID_H), interpolation=cv2.INTER_AREA)
            mx = float(small.max())
            if mx <= 1e-6:
                continue
            out[str(name)] = [[round(float(v) / mx, 3) for v in row] for row in small]
        except Exception:
            continue
    return {"w": GRID_W, "h": GRID_H, "maps": out} if out else {}
