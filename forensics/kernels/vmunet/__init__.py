"""VM-UNetV2 模型架构（vendor 自 https://github.com/nobodyplayer1/VM-UNetV2）。

Apache-2.0 License（见本目录 LICENSE）。
注意：模型权重不入库；本包仅在 torch / einops / timm / mamba_ssm 等依赖齐备时才可正常 import。
适配层（forensics.model_loader）会做懒加载与 fail-gracefully，缺依赖不崩溃。
"""
