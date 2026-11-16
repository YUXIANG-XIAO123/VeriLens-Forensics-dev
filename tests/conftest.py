"""pytest 全局夹具。

单测不依赖本机环境
------------------
`dfst`（实验室 DFST-UNet）的就绪与否取决于本机是否放好了权重与模型定义。
若直接按真实环境跑，同一份测试在「有权重」和「无权重」两台机器上会走不同分支，
断言结果不一致（历史上 open_vmunet 就踩过这个坑）。

因此默认把 `dfst` 置为不可用，让「深度通道回退到 open_vmunet」成为测试基线；
需要 dfst 的用例在自己的 `monkeypatch` 里把它打开即可（后设置的覆盖本夹具）。
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _dfst_disabled_by_default(monkeypatch):
    from forensics.kernels import base as KB

    cls = KB._REGISTRY.get("dfst")
    if cls is not None:
        monkeypatch.setattr(cls, "available", lambda self: False)
