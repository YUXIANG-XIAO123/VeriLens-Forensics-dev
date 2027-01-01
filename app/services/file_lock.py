"""跨进程文件锁 + 退避重试（2027-01 从 `review_store` 抽出的共享工具）。

为什么单独抽出来：`uploads/` 下的 `_review_queue.json` 与 `_api_keys.json` 都是
「一个 JSON 文件的读-改-写」，线上是 gunicorn 多 worker（多个独立进程），只靠
进程内 `threading.RLock` 挡不住跨进程相互覆盖。这套坑在 review_store 里已经踩完
并写清了（见其模块 docstring 18-31 行），所以两处共用同一份实现，不再复制第二份。

本模块只做「拿锁」这一件事，不含任何业务语义：
    · POSIX 用 `fcntl.flock`，Windows 用 `msvcrt.locking`（都是标准库，不引依赖）；
    · 锁文件建不出来 / 打不开（目录只读等）→ **降级**放行（调用方的读还能读出来，
      写会在自己的写盘步骤如实失败，不静默成功）；
    · 文件锁拿不到（别的进程一直占着）→ **不降级**，异常抛给调用方。

拿锁顺序全局固定：**先进程内锁、后文件锁**（调用方负责前者，本模块负责后者），
因此不会死锁。
"""
from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path

# Windows os.replace / read 被占用（PermissionError / WinError 32）时的短暂退避重试
IO_RETRIES = 3
IO_RETRY_DELAY = 0.02  # 秒；第 n 次失败后退避 n × 20ms


if os.name == "nt":  # pragma: no cover - 平台分支，另一支在 Linux CI 上跑
    import msvcrt

    def _lock_handle(fh):
        """锁住第 0 字节（msvcrt 语义：从当前文件位置起锁 n 字节）。"""
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)

    def _unlock_handle(fh):
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock_handle(fh):
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)

    def _unlock_handle(fh):
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def file_lock(lock_path: Path):
    """跨进程互斥（阻塞拿锁）。两种失败要区别对待：

    · 锁文件建不出来 / 打不开（目录只读等）→ **降级**放行：读还得读得出来，
      写会在调用方自己的写盘步骤如实失败（不静默成功）；
    · 文件锁拿不到（别的进程一直占着；Windows 上 msvcrt 自己会等约 10s 再报错）→
      **不降级**，异常抛给调用方 —— 宁可这次失败，也不能在没锁的情况下读旧值覆盖别人。

    ★ 打开锁文件本身要重试：Windows 上两个进程同时 `open(同一个新文件, "a+b")`
      会瞬时 `PermissionError`（实测 200 次里会撞到 1 次）。如果这时直接降级，
      恰好是「两个进程都在第一批写」的窗口 —— 那正是丢更新的现场（实测丢过 1 条）。
    """
    fh = None
    for attempt in range(IO_RETRIES):
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            # "a+b"：不截断既有锁文件；Windows 的 msvcrt.locking 要求文件至少 1 字节可锁
            fh = open(lock_path, "a+b")
            break
        except Exception:  # noqa: BLE001 —— 可能是并发的瞬时占用，退避再试
            fh = None
            if attempt == IO_RETRIES - 1:
                break
            time.sleep(IO_RETRY_DELAY * (attempt + 1))
    if fh is None:  # 真的建不出来：降级为只有进程内锁（见 docstring）
        yield
        return

    try:
        try:
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"\0")     # 给 Windows 留一个可锁的字节
                fh.flush()
        except Exception:  # noqa: BLE001 —— 哨兵字节写失败不影响拿锁（POSIX 不需要它）
            pass
        _lock_handle(fh)
        try:
            yield
        finally:
            try:
                _unlock_handle(fh)
            except Exception:  # noqa: BLE001 —— 释放失败不应盖掉业务异常
                pass
    finally:
        try:
            fh.close()
        except Exception:  # noqa: BLE001
            pass
