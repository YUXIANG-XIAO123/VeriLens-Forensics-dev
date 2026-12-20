"""运行状态 / 自检（2026-12-20）。

把「内核就绪 + 运行环境」汇总成一份只读清单，供工作台「运行状态」页展示。
内核缺什么、怎么修，直接取内核自述的 note（未就绪原因）与 scope_note（适用域），
这里不重写文案，也不做任何缓存或推断。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]


def _version() -> str | None:
    """读取部署版本：仓库/部署根目录下的 VERSION（一行 `hash  built_at`）；本地开发无此文件。"""
    try:
        txt = (_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return txt or None


def _dir_check(key: str, label: str, path: Path, *, auto_create: bool = False) -> dict:
    if not path.exists():
        return {
            "key": key, "label": label, "state": "warn" if auto_create else "fail",
            "detail": f"目录不存在：{path}" + ("（首次使用时自动创建）" if auto_create else ""),
        }
    if not os.access(path, os.W_OK):
        return {"key": key, "label": label, "state": "fail", "detail": f"目录不可写：{path}"}
    return {"key": key, "label": label, "state": "ok", "detail": str(path)}


def _torch_check() -> dict:
    try:
        import torch
    except Exception as exc:  # noqa: BLE001 自检不得因缺 torch 失败
        return {"key": "torch", "label": "PyTorch / CUDA", "state": "warn",
                "detail": f"未安装或导入失败：{exc}"}
    info = f"torch {torch.__version__}"
    state = "ok"
    if torch.cuda.is_available():
        try:
            names = [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]
        except Exception:  # noqa: BLE001 自检只影响展示
            names = []
        info += " · CUDA 可用" + (f"（{len(names)} 卡：{' / '.join(names)}）" if names else "")
    else:
        info += " · CUDA 不可用（CPU 推理较慢）"
        state = "warn"
    return {"key": "torch", "label": "PyTorch / CUDA", "state": state, "detail": info}


def _weights_check() -> dict:
    weights = _ROOT / "weights"
    if not weights.is_dir():
        return {"key": "weights", "label": "权重目录", "state": "fail", "detail": f"目录不存在：{weights}"}
    n = sum(1 for p in weights.rglob("*") if p.is_file())
    if not n:
        return {"key": "weights", "label": "权重目录", "state": "warn", "detail": f"目录为空：{weights}"}
    return {"key": "weights", "label": "权重目录", "state": "ok", "detail": f"{weights}（{n} 个文件）"}


def _cache_check() -> dict:
    from . import analysis

    try:
        st = analysis.cache_stats()
    except Exception as exc:  # noqa: BLE001
        return {"key": "cache", "label": "结果缓存", "state": "warn", "detail": f"读取失败：{exc}"}
    detail = f"{st['entries']} 条 · {st['bytes'] / (1024 * 1024):.1f} MB"
    if st.get("latest_write"):
        detail += f" · 最近写入 {st['latest_write']}"
    return {"key": "cache", "label": "结果缓存", "state": "ok", "detail": detail}


def build_status() -> dict:
    """汇总内核清单 + 运行环境自检；每次调用实时探测，不缓存。"""
    from . import analysis, storage

    root = Path(getattr(storage, "PROJECT_ROOT", _ROOT))
    checks = [
        _dir_check("uploads", "上传存证目录", Path(storage.DEFAULT_UPLOAD_DIR), auto_create=True),
        _dir_check("outputs", "输出目录", root / "outputs", auto_create=True),
        _weights_check(),
        _torch_check(),
        _cache_check(),
    ]
    return {
        "version": _version(),
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "kernels": analysis.kernels_status(),
        "checks": checks,
    }
