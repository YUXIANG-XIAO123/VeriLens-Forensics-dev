"""进程启动预加载（Issue #107 任务 1②，承接 R12 / Issue #23 的预加载落地）。

职责：app 启动时把各内核的权重加载进进程内存，把「首张分析承担权重加载」
的等待挪到启动阶段，使首图 analyze 命中缓存（冷启动 → 热态）。

设计要点：
- 幂等：所有内核 load_model 均为「缓存命中即返回」，warmup 与首请求并发时
  由内核内部锁串行化，不会双重加载（见各 provider 的 _LOCK）。
- 安静失败：缺权重/缺依赖的内核直接跳过（记录 skip），不抛异常、不阻塞启动。
- 不强制 open_vmunet：171MB 深度权重加载耗时远超 UI 主线收益，默认不预热；
  需要时传 include_open=True（daily_image 走该通道的首图仍会冷加载，属预期）。
- 线程：由 app 启动方以 daemon 线程调用 warmup_all()，不阻塞 Flask serve。
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def _warm_ui() -> dict:
    from forensics.kernels import provider_ui_unet as P
    if not P.is_ready():
        return {"kernel": "ui_unet", "status": "skipped", "message": "缺权重或 torch"}
    P.load_model()
    return {"kernel": "ui_unet", "status": "ok", "device": P._MODEL_CACHE.get("device")}


def _warm_cls_domain() -> dict:
    from app.services import domain_guess
    if not domain_guess.available():
        return {"kernel": "cls_domain", "status": "skipped", "message": "缺权重或 torch"}
    domain_guess._load()
    return {"kernel": "cls_domain", "status": "ok", "device": domain_guess._CACHE.get("device")}


def _warm_open() -> dict:
    from forensics import model_loader
    if not model_loader.is_ready():
        return {"kernel": "open_vmunet", "status": "skipped", "message": "缺权重或依赖"}
    model_loader.load_model()
    return {"kernel": "open_vmunet", "status": "ok", "device": model_loader.get_device()}


def warmup_all(include_open: bool = False) -> list[dict]:
    """预热全部可用内核，返回 [{kernel, status, elapsed_s, ...}]。绝不抛异常。

    每个内核单独计时（elapsed_s），便于首载优化前后对比（Issue #107）。
    """
    import time

    def _timed(fn, name: str) -> dict:
        t0 = time.perf_counter()
        try:
            r = fn()
        except Exception as exc:  # noqa: BLE001 启动钩子必须安静
            r = {"kernel": name, "status": "failed", "message": str(exc)}
        r = dict(r)
        r["elapsed_s"] = round(time.perf_counter() - t0, 2)
        log.info("warmup %s: %s (%ss)", r.get("kernel"), r.get("status"), r["elapsed_s"])
        return r

    results = [
        _timed(_warm_cls_domain, "cls_domain"),
        _timed(_warm_ui, "ui_unet"),
    ]
    if include_open:
        results.append(_timed(_warm_open, "open_vmunet"))
    return results
