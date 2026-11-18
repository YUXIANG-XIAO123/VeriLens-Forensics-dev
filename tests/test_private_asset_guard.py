"""私有资产提交拦截（scripts/check_no_private_assets.py）测试。

覆盖：
- 权重文件（任意路径的 .pth / .safetensors）、weights/ 目录、实验室模型定义、实验室代码目录
- 正常文件不误伤（内核实现、测试图、文档）
- 单文件体积上限
- 命令行退出码（命中 1 / 通过 0）

说明：这里只测判定逻辑与退出码，不依赖 git 仓库状态。
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_no_private_assets.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_assets", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_assets"] = mod
    spec.loader.exec_module(mod)
    return mod


guard = _load()


# ------------------------------------------------------------------ 命中
@pytest.mark.parametrize("path,reason_kw", [
    ("weights/dfst_natural.pth", "权重目录"),
    ("forensics/dfst_natural.pth", "模型权重文件"),
    ("outputs/model.PT", "模型权重文件"),                   # 大小写不敏感
    ("models/foo.safetensors", "模型权重文件"),
    ("deploy/model.onnx", "模型权重文件"),
    ("forensics/config_local.py", "本地配置"),
    ("vendor/dfst/fusion_su_modify.py", "实验室模型定义"),
    ("vendor/dfst/fusion_su_modify_ori_latest.py", "实验室模型定义"),
    ("Eloise/model/ours/x.py", "实验室训练代码目录"),
    ("代码/代码/Eloise/main.py", "实验室训练代码目录"),
])
def test_blocked_paths(path, reason_kw):
    hits = guard.violations([path])
    assert hits, f"应命中：{path}"
    assert reason_kw in hits[0][1]


def test_windows_separator_is_normalised():
    hits = guard.violations([r"weights\dfst.pth"])
    assert hits and hits[0][1] == "权重目录"


# ------------------------------------------------------------------ 不误伤
@pytest.mark.parametrize("path", [
    "forensics/kernels/dfst/runtime.py",
    "forensics/kernels/vmunet/vmunet_v2.py",
    "app/services/analysis.py",
    "tests/fixtures/negative/photo_low_05.jpg",
    "docs/深度内核跨域_DFST-UNet_20261116.md",
    "scripts/check_no_private_assets.py",
])
def test_allowed_paths(path):
    assert guard.violations([path]) == []


def test_size_limit_triggers():
    hits = guard.violations(["assets/big.zip"], {"assets/big.zip": 60 * 1024 * 1024})
    assert hits and "上限" in hits[0][1]


def test_size_limit_not_triggered_below():
    assert guard.violations(["assets/ok.zip"], {"assets/ok.zip": 5 * 1024 * 1024}) == []


# ------------------------------------------------------------------ 命令行
def test_cli_fails_on_weight(tmp_path):
    bad = tmp_path / "sneaky.pth"
    bad.write_bytes(b"x")
    r = subprocess.run([sys.executable, str(SCRIPT), "--files", str(bad)],
                       capture_output=True, text=True, cwd=str(ROOT))
    assert r.returncode == 1
    assert "命中" in r.stdout


def test_cli_passes_on_clean_files(tmp_path):
    ok = tmp_path / "module.py"
    ok.write_text("print('hi')\n", encoding="utf-8")
    r = subprocess.run([sys.executable, str(SCRIPT), "--files", str(ok)],
                       capture_output=True, text=True, cwd=str(ROOT))
    assert r.returncode == 0
    assert "通过" in r.stdout
