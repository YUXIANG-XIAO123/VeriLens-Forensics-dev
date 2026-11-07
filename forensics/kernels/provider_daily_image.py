"""日常图片检测（能力包内核 · Issue #69）

把「VM-UNetV2 深度内核」与「传统四线索引擎」打成一个**单一可选项**，
对外只暴露一个 provider：`daily_image`。

为什么需要它
------------
两个引擎各自都是「单通道」，单独看都有明显短板：
- 深度通道（open_vmunet）：自然照片**拼接**域内有效（Columbia AUC 0.924），
  但对文档/截图/同图复制域无效；本版本无分块推理，大图会被稀释。
- 传统通道（traditional）：2026-09-17 完成「局部异常」口径改造后重新可用
  （Columbia AUC 0.898），但对纯纹理假阳性敏感、且不提供定位。
融合后两者互补：Columbia 准确率 78%（纯深度）→ 86%（0.7/0.3 融合）。

能力边界（README / 报告须如实转述）
-----------------------------------
- ✅ 适用：**自然拍摄照片**（日常拍照）的局部篡改检测与定位
     实测（每数据集 50 正 + 50 负，阈值 45，融合 0.7/0.3）：
       Columbia 拼接     准确率 86.0%  检出 74.0%  误报 2.0%
       AutoSplice 生成式 准确率 64.0%  检出 40.0%  误报 12.0%
       GRIP 同图复制     准确率 50.0%  检出 6.0%   误报 6.0%（该域两个通道均无信号）
- ❌ 不适用：UI 截图、手机拍摄文档/票据（属另两个域，需 doc_unet 或另训）
- ⚠️ 已知短板：本版本**无分块推理**，长边 >1024 的图会被整图缩到 256×256，
     局部篡改被稀释；>1600 万像素的图会被编排层直接拒绝。

配置（标定值，非出厂默认）
--------------------------
- 融合权重：深度 0.7 / 传统 0.3（契约 §6 原值）
- 传统通道判读门限：20（Columbia 标定）
- 深度通道超时：60s（契约 §11.3）
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout

from ..fusion import fuse

# 能力包元信息（供报告/前端展示，勿在别处重复硬编码）
PROFILE = {
    "key": "daily_image",
    "name": "日常图片检测",
    "channels": ["open_vmunet", "traditional"],
    "weights": {"deep": 0.7, "traditional": 0.3},
    "trad_threshold": 20.0,
    "domain": "自然拍摄照片（日常拍照）的局部篡改检测与定位",
    "not_applicable": ["UI 截图", "手机拍摄的文档 / 票据"],
    # ★ 与 auto 的关系（2026-09-17 Owner 补充，避免使用者误以为是新增能力）
    # 2026-09-18 Owner：统一域声明字段名（与其他内核对齐）
    "trained_domain": "natural_photo",
    "scope_note": ("适用：自然拍摄照片的局部篡改；"
                   "不适用：UI 截图、手机拍摄的文档 / 票据；同图复制（copy-move）基本不适用"),
    "relation_to_auto": "本包 = auto 双通道（open_vmunet + traditional）的封装，"
                        "结论与 auto 同口径；差别仅在「可被单独选择 / 调用 / 评测」并自带域声明。",
}

DEEP_PROVIDER = "open_vmunet"
TRAD_PROVIDER = "traditional"
DEEP_TIMEOUT_SEC = 60.0          # 契约 §11.3：深度推理超时上限

from .base import KernelAdapter, register  # noqa: E402


def _failed(message: str) -> dict:
    return {
        "provider": "daily_image", "status": "failed", "message": message, "score": None,
        "mask_path": None, "heatmap_path": None, "overlay_path": None, "type_hint": None,
        "elapsed_ms": 0, "source": None, "meta": {},
    }


def _run_channel(name: str, image_path: str, timeout: float | None = None) -> dict:
    """跑单通道；未注册 / 超时 / 异常都返回 failed dict（不抛异常）。"""
    from .base import get_provider

    provider = get_provider(name)
    if provider is None:
        return {"provider": name, "status": "failed", "message": f"内核未注册（{name}）",
                "score": None, "mask_path": None, "heatmap_path": None, "overlay_path": None,
                "type_hint": None, "elapsed_ms": 0, "source": None, "meta": {}}
    if timeout is None:
        try:
            return provider.analyze(image_path)
        except Exception as exc:      # 兜底：provider 已 fail-gracefully，此处防第三方异常
            return {"provider": name, "status": "failed", "message": f"通道异常：{exc}",
                    "score": None, "mask_path": None, "heatmap_path": None,
                    "overlay_path": None, "type_hint": None, "elapsed_ms": 0,
                    "source": None, "meta": {}}

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"{name}-infer")
    try:
        return executor.submit(provider.analyze, image_path).result(timeout=timeout)
    except FuturesTimeout:
        return {"provider": name, "status": "failed",
                "message": f"深度通道超时（>{timeout:g}s），已回退传统线索",
                "score": None, "mask_path": None, "heatmap_path": None, "overlay_path": None,
                "type_hint": None, "elapsed_ms": int(timeout * 1000), "source": None, "meta": {}}
    except Exception as exc:
        return {"provider": name, "status": "failed", "message": f"通道异常：{exc}",
                "score": None, "mask_path": None, "heatmap_path": None, "overlay_path": None,
                "type_hint": None, "elapsed_ms": 0, "source": None, "meta": {}}
    finally:
        executor.shutdown(wait=False)


@register
class DailyImageKernel(KernelAdapter):
    """日常图片检测：VM-UNetV2（深度）+ 传统四线索，融合为一个结论。

    ★ 与 `auto` 的关系（2026-09-17 Owner 补充）
    ------------------------------------------
    本内核在**结论口径上与 `auto` 等价**（同样是双通道 + 契约 §6 融合），
    **不构成新增检测能力**。它的价值仅在于「封装形态」：
    可被单独选择 / 单独调用 / 单独评测，并自带域声明（`not_applicable` 清单）。

    之所以单列为一个内核，是为了让"日常图片检测"这个说法有对应的可选项；
    若只需默认行为，用 `auto` 即可。
    """

    provider = "daily_image"
    maturity = "experimental"   # 2026-09-19 声明
    domain = "photo"
    label = "自然照片（实拍图）· 能力包（深度 + 传统）"
    # Issue #84/#75：与 analyze meta（PROVIDER_PROFILE）中的 scope_note 同源同文
    scope_note = ("适用：自然拍摄照片的局部篡改；"
                  "不适用：UI 截图、手机拍摄的文档 / 票据；同图复制（copy-move）基本不适用")

    def available(self) -> bool:
        """任一通道可用即算可用（传统通道始终可用）。"""
        from .base import get_provider

        for name in (DEEP_PROVIDER, TRAD_PROVIDER):
            p = get_provider(name)
            if p is not None and p.available():
                return True
        return False

    def note(self) -> str:
        """能力包只跑通部分通道时给出限定语，避免前端显示无限定的「可用」。"""
        from .base import get_provider

        deep = get_provider(DEEP_PROVIDER)
        if deep is None or not deep.available():
            return "深度通道未就绪，仅传统可用"
        return ""

    def analyze(self, image_path: str) -> dict:
        t0 = time.time()
        deep = _run_channel(DEEP_PROVIDER, image_path, timeout=DEEP_TIMEOUT_SEC)
        trad = _run_channel(TRAD_PROVIDER, image_path)
        final = fuse(deep, trad)

        # 证据图优先级：深度定位图（掩膜/热力图）> 传统热力图
        heat = deep.get("heatmap_path") or trad.get("heatmap_path")
        mask = deep.get("mask_path") or trad.get("mask_path")

        return {
            "provider": self.provider,
            "status": final.get("status", "failed"),
            "message": f"{PROFILE['name']}完成：{final.get('conclusion', '')}",
            "score": final.get("score"),
            "mask_path": mask,
            "heatmap_path": heat,
            "overlay_path": deep.get("overlay_path"),
            "type_hint": (final.get("type") or {}).get("type"),
            "elapsed_ms": int((time.time() - t0) * 1000),
            "source": final.get("source"),
            "meta": {
                "profile": PROFILE,
                "deep": deep,
                "traditional": trad,
                "fusion": final,
            },
        }
