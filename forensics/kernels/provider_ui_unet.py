"""UI 截图域内核（自研轻量 UNet，Issue #66 路径 3）。

为什么需要它
------------
`open_vmunet`（自然照片域）与 `traditional`（拼接域）在 **UI 截图** 上均无响应：
  · traditional 在 UI 截图上恒为 0.0（实测）
  · open_vmunet 对文档/截图零区分
本内核是**在 UI 截图域上重新训练**的（配对退化 + 块级训练）。

实测（两套口径，引用时必须并列，不得只取其一）
  A. 训练分布内（完整截图）
     · 检出率  **94%**
  B. 跨 App 未见样本（第二批真实截图，训练时**未见过的 App**：得物 / 拼多多 / 淘宝）
     · 误报率  **0%**（54 张干净图全部判低）
     · 检出率  67%
     · gap     66.6
     · 对照：用 27 张训练时，误报 33% / 检出 76% —— **扩数据把误报压到 0**

⚠️ 聚合口径说明（与契约 §12.3 的关系）
--------------------------------------
本内核**不使用 `score_from_map`**，而使用「块级 + 连通聚合」：
    1. 图切成 4x4 块（overlap 20%），逐块推理
    2. 取每块的 tail99（概率图 99 分位）
    3. 要求 **>= K 个块** tail99 >= T，且这些块在网格上**连通**
    4. 整图分 = 通过块的 tail99 最大值 x 100；不满足则 0

理由：UI 截图的篡改区是**文字级小块**（占比 <1%），`score_from_map`
的连通域过滤会将其整体剔除（实测恒为 0）；且「取全部块最大值」会把
未篡改图抬高（PR #60 的教训）。**「要求连通」是关键** —— 真篡改连成一片，
噪声响应是散落的。

标定过程（历史记录；下列组合**均非当前生效参数**，当前生效值见下方常量）
    T=0.90, K=3  ->  误报 0%  / 检出 67%（上表 B 口径的 67% 即出自该组合）
    T=0.80, K=2  ->  误报 30% / 检出 100%（过宽，不采用）
当前生效：T_THRESH=0.95 / K_CONNECT=2（2026-09-19 网格搜索结果，见常量注释）。
    该组合下的跨 App 检出率**尚未单独记录**；对外引用 67% 时须注明其出自 T=0.90/K=3 的标定。

能力边界
--------
- ✅ 适用：**手机屏幕截图**（UI 界面）的文字/数字字段篡改
- ❓ 未验证：平板截图、深色主题、横屏
- ❌ 不适用：拍摄件、文档扫描件（属 `doc_unet`）、自然照片（属 `daily_image`）

权重
----
`weights/ui_unet.pt`（约 4.4 MB）—— **不入库**，沿用既有分发方式。
环境变量 `UI_UNET_WEIGHT_PATH` 可覆盖路径。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import numpy as np

from .base import KernelAdapter, register
from ..type_classifier import classify as classify_type
from ..type_classifier import OPEN_TYPES as TYPE_OPEN_TYPES

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_WEIGHT = _PROJECT_ROOT / "weights" / "ui_unet.pt"
_ENV_WEIGHT = "UI_UNET_WEIGHT_PATH"

MODEL_BASE = 24
INPUT_SIZE = 256
GRID = 4
OVERLAP = 0.2
T_THRESH = 0.95        # 块尾分门限（2026-09-19 网格搜索：T=0.95/K=2 最优）
K_CONNECT = 2          # 要求连通块数（同上；K=2 覆盖更多跨 2 块的真篡改）
MASK_THRESH = 0.5      # 像素级掩膜二值化阈值（#129；与 type_classifier.PROB_THRESH 同源同值）
INFERENCE_CONFIG_VERSION = "v2"   # v2（#129）：mask_path 语义 块级并集 → 像素级（prob_map≥0.5）

_MODEL_CACHE: dict = {}
# 加载锁（Issue #107）：预热线程与首请求并发时串行化，避免双重 torch.load
_LOAD_LOCK = threading.Lock()


def get_weight_path() -> str:
    env = os.environ.get(_ENV_WEIGHT, "").strip()
    return env or str(_DEFAULT_WEIGHT)


def weight_file_exists() -> bool:
    return Path(get_weight_path()).is_file()


def torch_available() -> bool:
    try:
        import torch  # noqa: F401
        return True
    except Exception:
        return False


def is_ready() -> bool:
    return weight_file_exists() and torch_available()


def _build_model():
    import torch
    import torch.nn as nn

    class ConvBN(nn.Sequential):
        def __init__(self, i, o):
            super().__init__(nn.Conv2d(i, o, 3, padding=1, bias=False),
                             nn.BatchNorm2d(o), nn.ReLU(inplace=True))

    class UNet(nn.Module):
        def __init__(self, base=MODEL_BASE):
            super().__init__()
            b = base
            self.d1 = nn.Sequential(ConvBN(3, b), ConvBN(b, b))
            self.d2 = nn.Sequential(ConvBN(b, b * 2), ConvBN(b * 2, b * 2))
            self.d3 = nn.Sequential(ConvBN(b * 2, b * 4), ConvBN(b * 4, b * 4))
            self.d4 = nn.Sequential(ConvBN(b * 4, b * 8), ConvBN(b * 8, b * 8))
            self.pool = nn.MaxPool2d(2)
            self.up3 = nn.ConvTranspose2d(b * 8, b * 4, 2, stride=2)
            self.c3 = nn.Sequential(ConvBN(b * 8, b * 4), ConvBN(b * 4, b * 4))
            self.up2 = nn.ConvTranspose2d(b * 4, b * 2, 2, stride=2)
            self.c2 = nn.Sequential(ConvBN(b * 4, b * 2), ConvBN(b * 2, b * 2))
            self.up1 = nn.ConvTranspose2d(b * 2, b, 2, stride=2)
            self.c1 = nn.Sequential(ConvBN(b * 2, b), ConvBN(b, b))
            self.out = nn.Conv2d(b, 1, 1)

        def forward(self, x):
            x1 = self.d1(x)
            x2 = self.d2(self.pool(x1))
            x3 = self.d3(self.pool(x2))
            x4 = self.d4(self.pool(x3))
            y = self.c3(torch.cat([self.up3(x4), x3], 1))
            y = self.c2(torch.cat([self.up2(y), x2], 1))
            y = self.c1(torch.cat([self.up1(y), x1], 1))
            return self.out(y)

    return UNet()


def load_model():
    import torch

    wp = Path(get_weight_path())
    st = wp.stat()
    fp = f"{wp.name}-{st.st_size}-{int(st.st_mtime)}"
    if _MODEL_CACHE.get("model") is not None and _MODEL_CACHE.get("fp") == fp:
        return _MODEL_CACHE["model"]
    with _LOAD_LOCK:
        # 双重检查：预热线程与首请求并发时，仅一方实际加载
        if _MODEL_CACHE.get("model") is not None and _MODEL_CACHE.get("fp") == fp:
            return _MODEL_CACHE["model"]
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        model = _build_model()
        model.load_state_dict(torch.load(str(wp), map_location=dev))
        model.eval()
        model.to(dev)
        _MODEL_CACHE.update({"model": model, "fp": fp, "device": dev})
        return model


def _tile_boxes(w: int, h: int):
    tw, th = w / GRID, h / GRID
    ox, oy = tw * OVERLAP, th * OVERLAP
    out = []
    for i in range(GRID):
        for j in range(GRID):
            x0 = int(max(0, j * tw - ox)); x1 = int(min(w, (j + 1) * tw + ox))
            y0 = int(max(0, i * th - oy)); y1 = int(min(h, (i + 1) * th + oy))
            if x1 - x0 >= 24 and y1 - y0 >= 24:
                out.append(((x0, y0, x1, y1), (i, j)))
    return out


def _connected_count(cells: set) -> int:
    """网格上 4 邻域的最大连通块大小。"""
    seen, best = set(), 0
    for c in cells:
        if c in seen:
            continue
        st, comp = [c], 0
        seen.add(c)
        while st:
            cur = st.pop(); comp += 1
            for d in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nb = (cur[0] + d[0], cur[1] + d[1])
                if nb in cells and nb not in seen:
                    seen.add(nb); st.append(nb)
        best = max(best, comp)
    return best


def binarize_prob_map(prob_map: np.ndarray, thresh: float = MASK_THRESH) -> np.ndarray:
    """prob_map → 像素级二值掩膜（0/255 uint8，与原图同尺寸对齐）。

    纯函数（#129）：`prob_map ≥ thresh` 二值化，供 CI 单测。
    """
    return np.where(prob_map >= thresh, 255, 0).astype(np.uint8)


def block_union_mask(tiles: list, hits: list, h: int, w: int) -> np.ndarray:
    """过线块矩形并集 → 块级掩膜（0/255 uint8）。

    纯函数（#129）：原 L253-262 逻辑抽出，供 CI 单测与块级对照档复用。
    `tiles` 为 [((x0,y0,x1,y1), (i,j)), ...]；`hits` 为逐块布尔。
    """
    mask = np.zeros((h, w), np.uint8)
    for (b, _), hh in zip(tiles, hits):
        if hh:
            x0, y0, x1, y1 = b
            mask[y0:y1, x0:x1] = 255
    return mask


def _save_u8(arr_u8: np.ndarray, dest: Path) -> None:
    from PIL import Image
    Image.fromarray(arr_u8).save(dest)


@register
class UIUnet(KernelAdapter):
    provider = "ui_unet"
    maturity = "stable"   # 2026-09-19 声明
    domain = "ui"
    label = "手机截图"
    # Issue #84/#75：与 analyze meta 中的 scope_note 同源同文
    scope_note = "适用：转账 / 订单 / 账单 / 聊天记录类手机截图；不适用：拍摄件、扫描件、自然照片"

    def available(self) -> bool:
        return is_ready()

    def note(self) -> str:
        """未就绪原因（供内核清单与「运行状态」页展示）；就绪时无补充。"""
        if is_ready():
            return ""
        if not weight_file_exists():
            return (f"权重未就绪：{get_weight_path()} 不存在"
                    "（设置 UI_UNET_WEIGHT_PATH 或放入 weights/ui_unet.pt）")
        return "未安装 PyTorch"

    def analyze(self, image_path: str) -> dict:
        t0 = time.time()
        if not weight_file_exists():
            return self._fail("UI 域内核未就绪：权重文件不存在（%s）。"
                              "请设置 UI_UNET_WEIGHT_PATH 或放入 weights/ui_unet.pt" % get_weight_path())
        if not torch_available():
            return self._fail("UI 域内核未就绪：未安装 PyTorch")

        try:
            import torch
            import cv2
            from PIL import Image

            with Image.open(image_path) as im:
                rgb = np.asarray(im.convert("RGB"))
            h, w = rgb.shape[:2]
            tg = _tile_boxes(w, h)
            if not tg:
                return self._fail("图像过小，无法切块")

            xs = []
            for (b, _) in tg:
                x0, y0, x1, y1 = b
                t = cv2.resize(rgb[y0:y1, x0:x1], (INPUT_SIZE, INPUT_SIZE), cv2.INTER_AREA)
                xs.append(torch.from_numpy(t.astype(np.float32) / 255.0).permute(2, 0, 1))

            model = load_model()
            dev = _MODEL_CACHE.get("device", "cpu")
            X = torch.stack(xs).to(dev)
            outs = []
            with torch.no_grad():
                for i in range(0, len(X), 8):
                    outs.append(torch.sigmoid(model(X[i:i + 8])).flatten(1))
            q = torch.cat(outs)
            tails = torch.quantile(q, 0.99, dim=1).cpu().numpy()

            hit = tails >= T_THRESH
            grid = [g for (_, g) in tg]
            cells = set(g for g, hh in zip(grid, hit) if hh)
            conn = _connected_count(cells) if cells else 0
            passed = bool(hit.sum() >= K_CONNECT and conn >= K_CONNECT)
            score = float(tails[hit].max()) * 100 if passed else 0.0

            stem = Path(image_path).stem

            # 产物一：块级掩码（"过线块"的并集）→ 对照档（#129 降级）。
            #   mask_path 主路已切像素级（见下）；块级并集另存，供 Q2 展示口径沿用。
            mask_block = block_union_mask(tg, hit, h, w)
            out_dir = _PROJECT_ROOT / "outputs" / "masks"
            out_dir.mkdir(parents=True, exist_ok=True)
            mp_block = out_dir / f"{stem}_uiunet_mask_block.png"
            _save_u8(mask_block, mp_block)

            # 产物二：逐像素概率图（2026-09-28 新增）。
            #   模型对每块输出 256x256 的逐像素概率，此前只取 0.99 分位数做检测、
            #   把空间细节整块丢弃，下发掩膜最多只有 16 个矩形、形状特征接近为零，
            #   Q3 类型判别因此无论怎么训练都会塌向单一类。
            #   这里把各块概率图缩放回原块尺寸并做重叠平均，得到与原图对齐的细粒度概率图。
            #   检测判定（hit / passed / score）完全不变，仅新增产物。
            probs = q.reshape(len(tg), INPUT_SIZE, INPUT_SIZE).cpu().numpy()
            acc = np.zeros((h, w), np.float32)
            cnt = np.zeros((h, w), np.float32)
            for (b, _), pm in zip(tg, probs):
                x0, y0, x1, y1 = b
                acc[y0:y1, x0:x1] += cv2.resize(pm, (x1 - x0, y1 - y0),
                                                interpolation=cv2.INTER_LINEAR)
                cnt[y0:y1, x0:x1] += 1.0
            prob_map = acc / np.maximum(cnt, 1.0)

            hm_dir = _PROJECT_ROOT / "outputs" / "heatmaps"
            hm_dir.mkdir(parents=True, exist_ok=True)
            hp = hm_dir / f"{stem}_uiunet_heat.png"
            _save_u8((np.clip(prob_map, 0.0, 1.0) * 255.0).astype(np.uint8), hp)

            # 产物三：像素级掩膜（prob_map ≥ 0.5）→ mask_path 主路（#129）。
            #   score 仍来自 tail99 + 连通判定（上方 L244-249），与掩膜产物解耦，分数逐张不变。
            mask = binarize_prob_map(prob_map, MASK_THRESH)
            mp = out_dir / f"{stem}_uiunet_mask.png"
            _save_u8(mask, mp)

            # Q3（2026-09-28）：类型判别挂在内核分闸门之后；未达门槛或模型缺失一律 unknown。
            #   特征取自逐像素概率图（阈值 0.5 二值化），不再用块级掩码。
            type_result = classify_type(mask, rgb, score=score, prob=prob_map)

            return {
                "provider": self.provider,
                "status": "ok",
                "message": "UI 截图域内核分析完成（自研 UNet，训练域：手机屏幕截图）",
                "score": round(score, 1),
                "mask_path": str(mp),
                "heatmap_path": str(hp),
                "overlay_path": None,
                "type_hint": type_result["type"],
                "type_confidence": type_result["confidence"],
                "elapsed_ms": int((time.time() - t0) * 1000),
                "source": "live",
                "meta": {
                    "device": _MODEL_CACHE.get("device", "cpu"),
                    "grid": GRID, "overlap": OVERLAP,
                    "t_thresh": T_THRESH, "k_connect": K_CONNECT,
                    "tiles_total": len(tg), "tiles_hit": int(hit.sum()),
                    "max_connected": conn,
                    "tail_max": round(float(tails.max()), 4) if tails.size else 0.0,
                    "image_size": f"{w}x{h}",
                    "inference_config_version": INFERENCE_CONFIG_VERSION,
                    "aggregation": "tile_connectivity",
                    "mask_semantics": "pixel",   # #129：mask_path 主路 = 像素级（prob_map≥0.5）
                    "mask_thresh": MASK_THRESH,
                    "mask_block_path": str(mp_block),
                    "trained_domain": "screen_ui",
                    "measured": {"recall_in_distribution": "94%",
                                 "recall_cross_app": "67%",
                                 "false_positive": "0%",
                                 "note": "两套口径并列：94%=训练分布内（完整截图）；67%=跨 App 未见样本"
                                         "（dewu/pinduoduo/taobao），且该数出自 T=0.90/K=3 标定，当前生效为 T=0.95/K=2"},
                    "type_reason": type_result["reason"],
                    "type_open": list(TYPE_OPEN_TYPES),
                    "scope_note": "适用：转账 / 订单 / 账单 / 聊天记录类手机截图；不适用：拍摄件、扫描件、自然照片",
                },
            }
        except Exception as exc:
            return self._fail(f"UI 域内核分析失败：{exc}")

    def _fail(self, message: str) -> dict:
        return {
            "provider": self.provider, "status": "failed", "message": message,
            "score": None, "mask_path": None, "heatmap_path": None, "overlay_path": None,
            "type_hint": None, "type_confidence": None,
            "elapsed_ms": 0, "source": None, "meta": {},
        }
