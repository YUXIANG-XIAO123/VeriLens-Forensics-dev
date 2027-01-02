# -*- coding: utf-8 -*-
"""前端内联 JS 语法校验（回归测试）

背景（2026-09-26 事故）：
    一次对 `index.html` 的 try/catch 收尾编辑漏掉了函数收尾大括号，
    导致整个内联 `<script>` 解析失败、**页面所有交互失效**（选图无响应、按钮全哑）。
    而当时的测试只是断言"某些字符串存在"，**抓不到语法错误**，CI 依然全绿。

本文件用真实解析器（Node 的 `--check`）校验内联脚本可被解析：
    · 有 Node  → 严格校验（CI 的 ubuntu runner 自带 node）
    · 无 Node  → 跳过（不误报），并在输出中说明
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = (
    "app/templates/index.html",
    "app/templates/report.html",
    # Issue #140：改版候选稿前端（平行前端，位于 static 下，由 Flask 默认静态路由提供）
    "app/static/revamp/index.html",
    "app/static/revamp/report.html",
)
# 外链脚本（无内联 <script>，需单独校验）
SCRIPTS = (
    "app/static/revamp/revamp.js",
    # API 开放平台页（/developers）：外链 JS，交互全在这里
    "app/static/revamp/api_docs.js",
    # API 控制台（/console，2027-01）：外链 JS，交互全在这里
    "app/static/revamp/console.js",
    # 批量送检（/batch，2027-01 第二轮）：外链 JS，选图/提交/轮询/导出都在这里
    "app/static/revamp/batch.js",
    # 报告存证核验（/verify，2027-01-02 第三轮）：外链 JS，输入/上传/结果渲染都在这里
    "app/static/revamp/verify.js",
    # 全站运营看板（/dashboard，2027-01-02 第四轮）：外链 JS，一次快照的取数与渲染都在这里
    "app/static/revamp/dashboard.js",
)
# 保底查找路径（本机 Node 可能不在 PATH 上）
NODE_FALLBACKS = (r"F:\node\node.exe", r"C:\Program Files\nodejs\node.exe", "/usr/bin/node", "/usr/local/bin/node")


def _find_node() -> str | None:
    for name in ("node", "node.exe"):
        p = shutil.which(name)
        if p:
            return p
    for p in NODE_FALLBACKS:
        if os.path.isfile(p):
            return p
    return None


def _inline_scripts(html: str) -> list[str]:
    """提取内联 <script>（排除带 src 的外链脚本）。"""
    return re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, flags=re.S | re.I)


@pytest.mark.parametrize("rel", TEMPLATES)
def test_inline_js_parses(rel: str) -> None:
    node = _find_node()
    if node is None:
        pytest.skip("未找到 node，跳过内联 JS 语法校验")

    src = (ROOT / rel).read_text(encoding="utf-8")
    blocks = _inline_scripts(src)
    assert blocks, f"{rel} 未找到内联 <script>，模板结构可能已变"

    failures = []
    for idx, js in enumerate(blocks):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
            fh.write(js)
            tmp = fh.name
        try:
            r = subprocess.run([node, "--check", tmp], capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                failures.append((idx, "\n".join((r.stderr or "").strip().splitlines()[:6])))
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    assert not failures, "内联 JS 语法错误（页面交互会整体失效）：%s" % failures


@pytest.mark.parametrize("rel", SCRIPTS)
def test_external_js_parses(rel: str) -> None:
    """外链脚本同样用真实解析器校验（候选稿的 revamp.js 无内联 <script> 可查）。"""
    node = _find_node()
    if node is None:
        pytest.skip("未找到 node，跳过外链 JS 语法校验")

    src = (ROOT / rel).read_text(encoding="utf-8")
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
        fh.write(src)
        tmp = fh.name
    try:
        r = subprocess.run([node, "--check", tmp], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, "%s 语法错误：%s" % (rel, "\n".join((r.stderr or "").strip().splitlines()[:6]))
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
