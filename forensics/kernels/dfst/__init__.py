"""DFST-UNet 模型架构（vendor 自老师提供的 Swin_Unet_Eloise/networks）。

文件对应关系：
    swin_transformer_sys.py  <- networks/fusion_su_modify_ori_latest.py（网络本体）
    swin_unet.py             <- networks/fusion_vit_modify_ori_latest.py（yacs 外壳，推理侧不用）

未发表论文代码，不得外传；不参与团队评审、不改内部逻辑。
权重不入库，加载见 `forensics/kernels/provider_dfst.py`。
"""
