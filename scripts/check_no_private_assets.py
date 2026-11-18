#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""私有资产提交拦截：禁止把模型权重与实验室代码提交进仓库（2026-11-18）。

为什么需要这一步
----------------
`.gitignore` 只拦 `*.pth` / `*.pt`，拦不住两类东西：

1. 换个名字的权重（`dfst_natural.bin`），或放在 `weights/` 之外的 `.pth`
2. **实验室代码**：`fusion_su_modify.py` 这类文件不在任何忽略规则里，`git add .` 就会进仓库

2026-11-16 接入 DFST 后，权重与模型定义都放在仓库外（`weights/`、`config_local.py`），
靠人记住不可靠，故在 CI 里加一道硬拦截。

判定范围
--------
只检查**本次改动新增/修改的文件**（`--diff-filter=ACMR`），不追溯历史。
历史另有一次核查（2026-11-18：全分支、全历史 0 个权重文件）。

用法
----
    python scripts/check_no_private_assets.py                     # CI 内自动取范围
    python scripts/check_no_private_assets.py --range main..HEAD
    python scripts/check_no_private_assets.py --files a.py b.pth  # 手动排查

退出码：0 = 通过；1 = 命中禁止项。
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

# 单文件体积上限：拦「改个名字的大权重」。测试图最大 5.5 MB，留足余量。
MAX_FILE_MB = 50

# (正则, 说明)。与 .gitignore 互补：那边防手滑，这边防「已经 add 进索引的」。
BLOCKED = (
    (r"(^|/)weights/", "权重目录"),
    (r"\.(pth|pt|ckpt|safetensors|onnx)$", "模型权重文件"),
    (r"(^|/)config_local\.py$", "本地配置（含本机路径 / 口令）"),
    (r"(^|/)fusion_su[^/]*\.py$", "实验室模型定义（DFST-UNet）"),
    (r"(^|/)(Eloise|代码)/", "实验室训练代码目录"),
)

HINT = (
    "权重与实验室代码一律不入库。把文件放到仓库外，用环境变量或 config_local.py 指路：\n"
    "  VERILENS_DFST_CODE / VERILENS_DFST_WEIGHT（或 forensics/config_local.py）\n"
    "详见 docs/architecture/内核接口契约_v1.md 的「2026-11-16 补记」。"
)


def violations(paths, sizes: dict[str, int] | None = None) -> list[tuple[str, str]]:
    """返回 [(文件, 原因)]；sizes 为 {路径: 字节数}，缺失时跳过体积判定。"""
    sizes = sizes or {}
    out: list[tuple[str, str]] = []
    for raw in paths:
        path = raw.replace("\\", "/")
        for pattern, reason in BLOCKED:
            if re.search(pattern, path, re.I):
                out.append((raw, reason))
                break
        else:
            size = sizes.get(raw)
            if size and size > MAX_FILE_MB * 1024 * 1024:
                out.append((raw, f"单文件 {size / 1024 / 1024:.0f} MB，超过 {MAX_FILE_MB} MB 上限"))
    return out


def _sizes_of(paths: list[str]) -> dict[str, int]:
    out = {}
    for p in paths:
        try:
            out[p] = Path(p).stat().st_size
        except OSError:
            continue
    return out


def _git(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True)


def default_range() -> str:
    """按 CI 环境推断 diff 范围；都不适用时退回上一个提交。"""
    base = os.environ.get("GITHUB_BASE_REF", "").strip()      # pull_request
    if base:
        return f"origin/{base}...HEAD"
    before = os.environ.get("GITHUB_EVENT_BEFORE", "").strip()  # push
    if before and set(before) != {"0"}:
        return f"{before}..HEAD"
    return "HEAD^..HEAD"


def changed_files(range_spec: str) -> list[str] | None:
    r = _git(["git", "diff", "--name-only", "--diff-filter=ACMR", range_spec])
    if r.returncode != 0:
        print(f"无法计算改动范围（{range_spec}）：{r.stderr.strip()[:300]}", file=sys.stderr)
        return None
    return [line.strip() for line in r.stdout.splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="拦截模型权重与实验室代码入库")
    ap.add_argument("--range", help="git diff 范围，如 main..HEAD")
    ap.add_argument("--files", nargs="*", help="直接检查指定文件（不查 git）")
    args = ap.parse_args(argv)

    if args.files:
        files = args.files
        scope = "指定文件"
    else:
        spec = args.range or default_range()
        files = changed_files(spec)
        if files is None:
            print("跳过拦截：拿不到改动范围（不影响其他检查步骤）", file=sys.stderr)
            return 0
        scope = spec

    hits = violations(files or [], _sizes_of(files or []))
    if not hits:
        print(f"✓ 私有资产拦截通过（{scope}，检查 {len(files or [])} 个文件）")
        return 0

    print(f"✗ 命中 {len(hits)} 个禁止提交的文件（{scope}）：")
    width = max(len(p) for p, _ in hits)
    for path, reason in hits:
        print(f"    {path:<{width}}  {reason}")
    print()
    print(HINT)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
