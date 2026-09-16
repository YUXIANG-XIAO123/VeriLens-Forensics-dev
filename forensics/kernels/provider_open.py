"""开源深度内核（契约 v1 §4）：VM-UNetV2 真实接入（Issue #5）。

available()：权重文件存在且 torch、mamba/selective_scan 可导入。
analyze()：加载模型 → 预处理 → 推理 → 输出 mask 图 + score（S 用 sigmoid 概率图）；任何异常都 fail-gracefully。
权重路径：环境变量 VMUNET_WEIGHT_PATH / forensics/config_local.py / 默认 weights/vmunet_v2.pth。
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from .. import model_loader, result_cache
from ..utils import score_from_map
from .base import KernelAdapter, register


def _save_mask(mask: np.ndarray, dest: Path) -> None:
    from PIL import Image

    Image.fromarray((mask * 255).astype("uint8")).save(dest)


def _save_heatmap(prob: np.ndarray, dest: Path) -> None:
    """概率图（0-1，float）归一化为灰度热力图落盘（与 0/1 mask 区分）。"""
    from PIL import Image

    u8 = (np.clip(prob, 0.0, 1.0) * 255).astype("uint8")
    Image.fromarray(u8).save(dest)


def _cache_key(image_path: str) -> str:
    """缓存 key = 图片 SHA256 + 权重指纹 + 推理配置版本（Issue #24 / 契约 §13）。

    用 `-` 拼接（不能用 `:`，Windows 文件名非法）。

    组成（任一变化 → key 变化 → 旧缓存自动失效）：
    - 图片内容 SHA256
    - 权重指纹：文件名 + 大小 + mtime（换权重即失效）
    - 推理配置版本 `INFERENCE_CONFIG_VERSION`：覆盖预处理参数、输入尺寸、
      阈值、模型结构等无法从权重文件推断的配置（改这些须递增版本号）
    """
    digest = result_cache.sha256_of_file(image_path)
    wp = Path(model_loader.get_weight_path())
    if wp.is_file():
        st = wp.stat()
        wf = f"{wp.name}-{st.st_size}-{int(st.st_mtime)}"
    else:
        wf = "no-weight"
    cfg = model_loader.INFERENCE_CONFIG_VERSION
    return f"{digest}-{wf}-{cfg}"


# ---- 分块推理配置（Issue #58）----
# 动机：大尺寸图整图缩放到 256x256 会稀释篡改区（截图篡改区常仅占 <4% 像素），
# 使 score_from_map 的面积项 sqrt(r/r_ref) 趋近 0 -> 分数归零。
# 分块提高局部占比；重叠是必要的（否则跨块边界的篡改区会被切碎）。
TILE_TRIGGER_SIZE = 1024   # max(w, h) >= 此值 -> 触发分块细查
TILE_GRID = 4              # 4x4
TILE_OVERLAP = 0.2         # 块间 20% 重叠


def _gen_tiles(img, grid: int = TILE_GRID, overlap: float = TILE_OVERLAP):
    """把 PIL 图切成 grid x grid 个块，块间保留 overlap 比例的重叠。

    返回 [(x, y, w, h, tile), ...]；末尾对齐到右/下边界，保证覆盖全图。
    """
    w, h = img.size
    tw = min(int(round(w / grid * (1 + overlap))), w)
    th = min(int(round(h / grid * (1 + overlap))), h)
    sx = max(1, int(round(w / grid)))
    sy = max(1, int(round(h / grid)))
    xs = list(range(0, max(1, w - tw + 1), sx))
    ys = list(range(0, max(1, h - th + 1), sy))
    if xs[-1] != w - tw:
        xs.append(w - tw)
    if ys[-1] != h - th:
        ys.append(h - th)
    return [(x, y, tw, th, img.crop((x, y, x + tw, y + th))) for y in ys for x in xs]


def _tiled_score(image_path: str, model) -> tuple[float, int, tuple]:
    """分块推理 -> (最高块分, 块数, 各块分)。

    读图用 PIL（不是 cv2）：cv2.imread 在非 ASCII 路径下会**静默失败**返回 None，
    产生「分数 0」的假读数（见 docs/W6联调记录_20260917.md 7.3）。
    """
    import tempfile
    from PIL import Image

    with Image.open(image_path) as im:
        img = im.convert("RGB")
    scores = []
    with tempfile.TemporaryDirectory() as td:
        fp = Path(td) / "tile.png"
        for _, _, _, _, tile in _gen_tiles(img):
            tile.save(fp)
            t = model_loader.preprocess(str(fp))
            prob = model_loader.infer(model, t)
            scores.append(float(score_from_map(prob.astype("float32"))))
    return (max(scores) if scores else 0.0), len(scores), tuple(scores)


@register
class OpenVMUNet(KernelAdapter):
    provider = "open_vmunet"
    label = "开源深度内核（VM-UNetV2）"

    def available(self) -> bool:
        return model_loader.is_ready()

    def analyze(self, image_path: str) -> dict:
        t0 = time.time()
        if not model_loader.weight_file_exists():
            return self._fail(
                f"深度内核未就绪：权重文件不存在（{model_loader.get_weight_path()}）。"
                "请设置环境变量 VMUNET_WEIGHT_PATH 或 forensics/config_local.py"
            )
        if not model_loader.torch_available():
            return self._fail("深度内核未就绪：未安装 PyTorch")
        if not model_loader.mamba_available():
            return self._fail(
                "深度内核未就绪：未安装 mamba_ssm / selective_scan（vendor 架构依赖）。"
                "请参照 requirements-gpu.txt 安装，Windows 下需用预编译 wheel"
            )
        try:
            # SHA256 精确缓存兜底（R12 / Issue #24）：同一图命中直接返回，跳过推理
            cache_key = _cache_key(image_path)
            cached = result_cache.get(cache_key)
            if cached is not None:
                hit = dict(cached)
                hit["source"] = result_cache.SOURCE_CACHED
                hit["elapsed_ms"] = int((time.time() - t0) * 1000)
                return hit

            model, load_info = model_loader.load_model()
            tensor = model_loader.preprocess(image_path)
            prob = model_loader.infer(model, tensor)  # [256,256] 0-1 概率图
            mask = (prob >= 0.5).astype("uint8")  # 0/1 掩码仅用于可视化/落盘

            out_dir = Path(__file__).resolve().parents[2] / "outputs" / "masks"
            out_dir.mkdir(parents=True, exist_ok=True)
            mask_path = out_dir / f"{Path(image_path).stem}_vmunet_mask.png"
            heatmap_path = out_dir / f"{Path(image_path).stem}_vmunet_heatmap.png"
            _save_mask(mask, mask_path)
            _save_heatmap(prob, heatmap_path)

            # 契约 §12.3：score 走唯一聚合；S = sigmoid 概率图（保留置信度，勿先二值化）
            score = score_from_map(prob.astype("float32"))

            # 大图分块细查（Issue #58）：整图缩放会稀释篡改区 -> 面积项趋近 0
            tile_max = None
            tile_count = 0
            tile_scores: tuple = ()
            try:
                from PIL import Image as _PILImage

                with _PILImage.open(image_path) as _im:
                    _img_w, _img_h = _im.size
                if max(_img_w, _img_h) >= TILE_TRIGGER_SIZE:
                    tile_max, tile_count, tile_scores = _tiled_score(image_path, model)
                    if float(tile_max) > float(score):
                        score = tile_max
            except Exception:
                # 分块为增益路径：失败时退回整图结果，不让整次分析失败
                tile_max, tile_count, tile_scores = None, 0, ()

            matched_ratio = load_info.get("matched_ratio", 1.0)
            degraded = matched_ratio < model_loader.MIN_KEY_MATCH_RATIO
            status = "degraded" if degraded else "ok"
            message = (
                "深度内核分析完成（权重 key 匹配度不足，结果可能不可靠）"
                if degraded
                else "深度内核分析完成"
            )
            result = {
                "provider": self.provider,
                "status": status,
                "message": message,
                "score": round(float(score), 2),
                "mask_path": str(mask_path),
                "heatmap_path": str(heatmap_path),
                "overlay_path": None,
                "type_hint": "unknown",
                "elapsed_ms": int((time.time() - t0) * 1000),
                "source": result_cache.SOURCE_LIVE,
                "meta": {
                    "device": model_loader.get_device(),
                    "tamper_ratio": round(float((prob >= 0.5).mean()), 4),
                    "tiled": tile_max is not None,
                    "tile_grid": f"{TILE_GRID}x{TILE_GRID}" if tile_max is not None else None,
                    "tile_overlap": TILE_OVERLAP if tile_max is not None else None,
                    "tile_count": tile_count,
                    "tile_max_score": None if tile_max is None else round(float(tile_max), 2),
                    "missing_keys": load_info.get("missing_count", 0),
                    "unexpected_keys": load_info.get("unexpected_count", 0),
                    "matched_ratio": matched_ratio,
                    "inference_config_version": model_loader.INFERENCE_CONFIG_VERSION,
                },
            }
            # 缓存写入是兜底优化，失败不影响本次结果；但必须可观测（禁止静默失败）
            result["meta"]["cache_write_ok"] = result_cache.put(cache_key, result)
            return result
        except Exception as exc:  # Fail Gracefully：任何异常不外抛
            return self._fail(f"深度内核分析失败：{exc}")

    def _fail(self, message: str) -> dict:
        return {
            "provider": self.provider,
            "status": "failed",
            "message": message,
            "score": None,
            "mask_path": None,
            "heatmap_path": None,
            "overlay_path": None,
            "type_hint": None,
            "elapsed_ms": 0,
            "source": None,
            "meta": {},
        }
