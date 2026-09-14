"""VM-UNetV2 模型架构（vendor 自 https://github.com/nobodyplayer1/VM-UNetV2）。

Apache-2.0 License（见本目录 LICENSE）。
上游版本：commit b65f04c10237158ddd4ebe5bf2c1b5cbb15524fb（vmunet_v2.py / 原始 vmamba）。
vmamba.py：采用团队服务器 /data2/hl/VM-UNetV2 版本（含 HF 高频分支），
  HF 分支作者：导师 陈艺芳（非上游所有）；已获授权 vendor、使用范围含参赛作品、权重归陈艺芳；
  适配 vm_unet_epoch_11.pth 权重（加载 0 missing / 0 unexpected）。
声明：本目录视为第三方代码，不参与团队评审、不改内部逻辑；确需改动时在文件头注明。
注意：模型权重不入库；本包仅在 torch / einops / timm / mamba_ssm 等依赖齐备时才可正常 import。
适配层（forensics.model_loader）会做懒加载与 fail-gracefully，缺依赖不崩溃。
"""
