# Reference Demos（早期参考 demo）

> 来源：2026-09 方向评估阶段的原理讲解型 demo（本地合成数据、可复现）。
> 用途：**学习实现思路用**（Issue #4 / #14 的教材），不参与生产代码路径。

| 文件 | 主题 | 给谁参考 |
|---|---|---|
| demo1_copy_move_sift.py | Copy-Move：SIFT 特征匹配 + 位移直方图定位 | #14 生成器（copy-move 变体思路） |
| demo2_ela_splice.py | Splice：ELA / 亮度 / 色度 三线索对比 | #4（ELA 原理与失效边界） |
| demo3_noise_residual_localize.py | 噪声残差定位（与 DFST-UNet HFEM 同源思想） | #4（噪声线索） |

注意：demo 是"教学演示"级代码，工程化版本在 `forensics/`（见内核契约）。
