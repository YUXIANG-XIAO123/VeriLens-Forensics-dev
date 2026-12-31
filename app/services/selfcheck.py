"""运行状态 / 自检（2026-12-20）。

把「内核就绪 + 运行环境」汇总成一份只读清单，供工作台「运行状态」页展示。
内核缺什么、怎么修，直接取内核自述的 note（未就绪原因）与 scope_note（适用域），
这里不重写文案，也不做任何缓存或推断。

分级（B2 / F16）
----------------
每个检查项带 `level`：
    required —— 缺了就不能对外交付结论（存证目录 / 输出目录 / 权重 / 推理运行时）
    optional —— 只是加速与复用（结果缓存）
顶层 `summary` 给出通过 / 注意 / 异常计数与总体结论 `overall`：
    任一 required 为 fail → "fail"；否则任一 required 为 warn 或任一 optional 为 fail → "warn"；
    否则 "ok"。

脱敏（F16）：`build_status()` 返回前把 `checks[].detail`、`kernels[].note`、
`kernels[].scope_note` 统一过 `_sanitize()` —— 本机绝对路径换成相对名，
不在对外接口里泄露部署目录。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]

# 分级口径：required = 缺了就不能对外交付结论；optional = 只是加速与复用
LEVEL_REQUIRED = "required"
LEVEL_OPTIONAL = "optional"


def _version() -> str | None:
    """读取部署版本：仓库/部署根目录下的 VERSION（一行 `hash  built_at`）；本地开发无此文件。"""
    try:
        txt = (_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return txt or None


def _sanitize(text: str) -> str:
    """对外文本脱敏：本机绝对路径不外露（口径与 /api/kernels 的 note 同源，见 kernels.base）。"""
    from forensics.kernels.base import redact_paths

    return redact_paths(text, extra_roots=(str(_ROOT),))


def _dir_check(key: str, label: str, path: Path, *, auto_create: bool = False,
               level: str = LEVEL_REQUIRED) -> dict:
    """目录可用性检查。`detail` 只写「相对名 + 状态」，不写本机绝对路径。"""
    noun = f"{path.name}/"
    if not path.exists():
        return {
            "key": key, "label": label, "state": "warn" if auto_create else "fail",
            "level": level,
            "detail": f"{noun} 不存在" + ("（首次使用时自动创建）" if auto_create else ""),
        }
    if not os.access(path, os.W_OK):
        return {"key": key, "label": label, "state": "fail", "level": level,
                "detail": f"{noun} 不可写"}
    return {"key": key, "label": label, "state": "ok", "level": level,
            "detail": f"{noun} 可写"}


def _torch_check() -> dict:
    try:
        import torch
    except Exception as exc:  # noqa: BLE001 自检不得因缺 torch 失败
        return {"key": "torch", "label": "PyTorch / CUDA", "state": "warn",
                "level": LEVEL_REQUIRED, "detail": f"未安装或导入失败：{exc}"}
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
    return {"key": "torch", "label": "PyTorch / CUDA", "state": state,
            "level": LEVEL_REQUIRED, "detail": info}


def _weights_check() -> dict:
    weights = _ROOT / "weights"
    if not weights.is_dir():
        return {"key": "weights", "label": "权重目录", "state": "fail",
                "level": LEVEL_REQUIRED, "detail": "weights/ 不存在"}
    n = sum(1 for p in weights.rglob("*") if p.is_file())
    if not n:
        return {"key": "weights", "label": "权重目录", "state": "warn",
                "level": LEVEL_REQUIRED, "detail": "weights/ 为空（未放置任何权重文件）"}
    return {"key": "weights", "label": "权重目录", "state": "ok",
            "level": LEVEL_REQUIRED, "detail": f"weights/ 就绪（{n} 个文件）"}


def _cache_check() -> dict:
    from . import analysis

    try:
        st = analysis.cache_stats()
    except Exception as exc:  # noqa: BLE001
        return {"key": "cache", "label": "结果缓存", "state": "warn",
                "level": LEVEL_OPTIONAL, "detail": f"读取失败：{exc}"}
    detail = f"{st['entries']} 条 · {st['bytes'] / (1024 * 1024):.1f} MB"
    if st.get("latest_write"):
        detail += f" · 最近写入 {st['latest_write']}"
    return {"key": "cache", "label": "结果缓存", "state": "ok",
            "level": LEVEL_OPTIONAL, "detail": detail}


def summarize(checks: list[dict]) -> dict:
    """把检查项汇总成 {passed, warn, fail, overall}（口径见模块 docstring）。"""
    passed = sum(1 for c in checks if c.get("state") == "ok")
    warn = sum(1 for c in checks if c.get("state") == "warn")
    fail = sum(1 for c in checks if c.get("state") == "fail")
    required_fail = any(c.get("level") == LEVEL_REQUIRED and c.get("state") == "fail"
                        for c in checks)
    required_warn = any(c.get("level") == LEVEL_REQUIRED and c.get("state") == "warn"
                        for c in checks)
    optional_fail = any(c.get("level") == LEVEL_OPTIONAL and c.get("state") == "fail"
                        for c in checks)
    if required_fail:
        overall = "fail"
    elif required_warn or optional_fail:
        overall = "warn"
    else:
        overall = "ok"
    return {"passed": passed, "warn": warn, "fail": fail, "overall": overall}


def _clean(text) -> str:
    return _sanitize(text) if isinstance(text, str) else text


def build_status() -> dict:
    """汇总内核清单 + 运行环境自检；每次调用实时探测，不缓存。

    返回前统一脱敏（detail / note / scope_note）：对外不出现本机绝对路径。
    `kernels` 与 `/api/kernels` 同源同值（脱敏在 `list_providers()` 里做，两边一致）。
    """
    from . import analysis, storage

    root = Path(getattr(storage, "PROJECT_ROOT", _ROOT))
    checks = [
        _dir_check("uploads", "上传存证目录", Path(storage.DEFAULT_UPLOAD_DIR), auto_create=True),
        _dir_check("outputs", "输出目录", root / "outputs", auto_create=True),
        _weights_check(),
        _torch_check(),
        _cache_check(),
    ]
    for check in checks:
        check["detail"] = _clean(check.get("detail"))

    kernels = analysis.kernels_status()
    for item in kernels:
        if "note" in item:
            item["note"] = _clean(item["note"])
        if "scope_note" in item:
            item["scope_note"] = _clean(item["scope_note"])

    return {
        "version": _version(),
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "kernels": kernels,
        "checks": checks,
        "summary": summarize(checks),
    }
