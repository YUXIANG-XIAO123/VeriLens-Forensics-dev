#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""VeriLens · probe_model_env.py —— 服务器深度环境探测（A2 测试第 ③ 步）

在服务器的 vmunet conda 环境下运行（本脚本会联网探测本机环境，不需要其他依赖）：
    source /home/zh/.bashrc
    conda activate /data2/hl/conda_envs/vmunet
    python probe_model_env.py

输出：GPU/torch/CUDA、关键权重清单、NetEvidenceGuard 上传接口名、权重加载尝试。
用途：深度内核出活测试（见 docs/深度内核出活测试要求_20260910.md）——结果贴 #5 评论回报。
"""
import subprocess
import sys


def sh(cmd, timeout=40):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return (r.stdout + r.stderr).strip()
    except Exception as exc:  # 超时/异常都转成可读文本，不中断脚本
        return f"<执行失败/超时: {exc}>"


print("=" * 64)
print("[1] Python / torch / CUDA")
print("python:", sys.version.split()[0])
try:
    import torch
    print("torch:", torch.__version__)
    print("cuda_available:", torch.cuda.is_available())
    if torch.cuda.is_available():
        print("gpu:", torch.cuda.get_device_name(0), "| 显存 GB:", round(torch.cuda.get_device_properties(0).total_memory / 1e9, 1))
except Exception as exc:
    print("torch 导入失败:", exc)

print("=" * 64)
print("[2] 关键权重 / 项目文件")
for p in [
    "/data2/hl/IMDLBenCo/checkpoint-epoch14.pth",
    "/data2/hl/VM-UNetV2/vm_unet_epoch_11.pth",
    "/data2/hl/IMDLBenCo/stable-diffusion-v1-5",
    "/data2/hl/NetEvidenceGuard/scripts/diagnose_vmunet_checkpoint.py",
]:
    s = sh(f"ls -d '{p}' 2>/dev/null && du -sh '{p}' 2>/dev/null | cut -f1 || echo MISSING")
    line = s.splitlines()[0] if s else "MISSING"
    print(f"  {p} -> {line}")

print("=" * 64)
print("[3] NetEvidenceGuard 上传相关路由（供第 ④ 步 curl 用）")
print(sh("grep -n 'api/upload\\|@app.route.*upload' /data2/hl/NetEvidenceGuard/app.py 2>/dev/null | head -15"))

print("=" * 64)
print("[4] 尝试运行官方诊断脚本（验证权重能否加载，最多 150 秒）")
print(sh("cd /data2/hl/NetEvidenceGuard && python scripts/diagnose_vmunet_checkpoint.py 2>&1 | tail -30", timeout=150))

print("=" * 64)
print("[5] 结论指引")
print("  - 若 [1] cuda=True 且 [4] 无致命报错 → 深度环境基本可用，继续测试文档第 ④ 步")
print("  - 若 [4] 报权重 key 不匹配/缺依赖 → 记录原因截图，回报即可（#5 需要这个信息）")
print("  - 任何一步失败 → 截图回报，勿硬磕")
print("DONE")
