"""域分类器推理封装（供 app 调用）。

模型：MobileNetV3-small，4 类（ui / doc / photo / splice），验证准确率 94.7%
权重：weights/cls_domain.pt（约 10 MB，不入库）

★ 重要：只输出【推测的域 + 置信度】，不替用户做决定。
   前端应把结果显示给用户、允许修改，再调用对应内核。
"""
from __future__ import annotations

import threading
from pathlib import Path

CLASSES = ["ui", "doc", "photo", "splice"]
SIZE = 224

# 推测域 -> 建议内核
DOMAIN_TO_KERNEL = {
    "ui": "ui_unet",
    "doc": "doc_unet",
    "photo": "daily_image",
    "splice": "traditional",
}
DOMAIN_NAME = {
    "ui": "手机屏幕截图",
    "doc": "拍摄的文档 / 票据",
    "photo": "自然拍摄照片",
    "splice": "疑似拼接图像",
}

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT = _PROJECT_ROOT / "weights" / "cls_domain.pt"
_CACHE: dict = {}
# 加载锁（Issue #107）：预热线程与首请求并发时串行化，避免双重 torch.load
_LOAD_LOCK = threading.Lock()


def weight_path() -> Path:
    import os
    env = os.environ.get("VERILENS_CLS_WEIGHT", "").strip()
    return Path(env) if env else _DEFAULT


def available() -> bool:
    if not weight_path().is_file():
        return False
    try:
        import torch  # noqa: F401
        return True
    except Exception:
        return False


def _load():
    import torch
    wp = weight_path()
    key = f"{wp.name}-{wp.stat().st_size}-{int(wp.stat().st_mtime)}"
    if _CACHE.get("model") is not None and _CACHE.get("key") == key:
        return _CACHE["model"], _CACHE.get("device", "cpu")
    with _LOAD_LOCK:
        # 双重检查：预热线程与首请求并发时，仅一方实际加载
        if _CACHE.get("model") is not None and _CACHE.get("key") == key:
            return _CACHE["model"], _CACHE.get("device", "cpu")

        ck = torch.load(str(wp), map_location="cpu")
        classes = ck.get("classes", CLASSES)
        size = ck.get("size", SIZE)

        import torch.nn as nn
        try:
            from torchvision.models import mobilenet_v3_small
            m = mobilenet_v3_small(weights=None)
            m.classifier[3] = nn.Linear(m.classifier[3].in_features, len(classes))
        except Exception:
            m = None
        if m is None:
            raise RuntimeError("torchvision 不可用")
        # 2026-10-10 Issue #107：两种权重键都支持，二者均正确，无「旧口径」之分。
        #   · train_cls_domain.py（#106）产出的权重用 "model" 键；
        #   · 既有 / 演示权重 cls_domain.pt 用 "state_dict" 键
        #     （实测 keys = ['state_dict', 'classes', 'size']）。
        # 另：裸 state_dict（含 features.* 键）也直接加载。
        sd = ck.get("model") or ck.get("state_dict") or (ck if "features" in ck else None)
        if sd is None:
            raise RuntimeError(f"权重格式不识别（缺 model/state_dict 键）：{wp.name}")
        m.load_state_dict(sd)
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        m.to(dev).eval()
        _CACHE.update({"model": m, "device": dev, "key": key, "classes": classes, "size": size})
        return m, dev


def guess(image_path: str) -> dict:
    """从文件路径推测（内部使用；接口层请优先用 guess_bytes）。"""
    import numpy as np
    from PIL import Image
    with Image.open(image_path) as im:
        a = np.asarray(im.convert("RGB").resize((_size(), _size()), Image.BILINEAR), np.float32) / 255.0
    return _infer(a)


def guess_bytes(data: bytes) -> dict:
    """从字节流推测 —— **不落盘**。

    ★ 2026-09-19 Owner：识别阶段不应产生任何存储副作用。
      此前走「先落盘再识别」，导致同一张图在 uploads/ 里存两份
      （识别一次、分析一次），且 dry_run 模式下路径不存在会直接失败。
      改为直接吃内存字节，彻底与存储解耦。
    """
    import io as _io
    import numpy as np
    from PIL import Image
    try:
        with Image.open(_io.BytesIO(data)) as im:
            a = np.asarray(im.convert("RGB").resize((_size(), _size()), Image.BILINEAR), np.float32) / 255.0
    except Exception as exc:
        return {"available": False, "message": f"图片无法解析：{exc}"}
    return _infer(a)


def _size() -> int:
    return _CACHE.get("size", SIZE)


def _infer(a) -> dict:
    """共用推理与结果组装。"""
    if not available():
        return {"available": False, "message": "域分类器未就绪（缺 weights/cls_domain.pt）"}
    try:
        import torch

        model, dev = _load()
        classes = _CACHE.get("classes", CLASSES)

        x = torch.from_numpy(a).permute(2, 0, 1).unsqueeze(0).to(dev)
        with torch.no_grad():
            p = torch.softmax(model(x), dim=1)[0].cpu().numpy()

        i = int(p.argmax())
        dom = classes[i]
        conf = float(p[i])
        return {
            "available": True,
            "domain": dom,
            "kernel": DOMAIN_TO_KERNEL.get(dom, "auto"),
            "name": DOMAIN_NAME.get(dom, dom),
            "confidence": round(conf, 3),
            "confidence_text": ("高" if conf >= 0.85 else "中" if conf >= 0.6 else "低"),
            "probs": {classes[j]: round(float(p[j]), 3) for j in range(len(classes))},
            "note": "系统推测，仅供参考；若与实际不符请手动切换内核。",
        }
    except Exception as exc:
        return {"available": False, "message": f"域分类失败：{exc}"}
