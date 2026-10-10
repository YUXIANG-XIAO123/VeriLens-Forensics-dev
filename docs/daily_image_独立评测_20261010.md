# daily_image 独立评测（2026-10-10，Issue #107）

> 关联：#107（任务 2）｜前序文档：[日常图片检测_能力包_20260917.md](日常图片检测_能力包_20260917.md)
> 背景：#66/#69 能力包（`daily_image` = `open_vmunet` + `traditional`，融合 0.7/0.3）的指标是 2026-09-17 一次性跑的，Owner 侧无法复现。本文档以**与 UI 完全相同的口径**（`analysis.run_analysis(kernel="daily_image")`，即前端选「日常图片检测」走的路径）重新评测，并补**耗时**维度。指标如实记录，不凑数。

---

## 一、评测口径（与 UI 内核一致）

| 项 | 值 |
|---|---|
| 入口 | `app.services.analysis.run_analysis(path, kernel="daily_image")`（`run_profile()` 分支，与 HTTP `/api/analyze` 同一代码路径） |
| 内核 | `daily_image`（deep=`open_vmunet` + trad=`traditional`，融合 `round(0.7·deep + 0.3·trad)`，契约 §6，未改动） |
| 判读阈值 | 45（能力包标定值） |
| 抽样 | 每集真实 50 + 篡改 50，`sample_balanced()` 等距抽样（与 0917 同一协议、同一脚本，无随机种子 → 同数据同结果） |
| 脚本 | `scripts/eval_daily_image.py`（PR #72 既有；本次 Issue #107 仅新增耗时统计与预热隔离，不改判读逻辑） |
| 环境 | Windows + `.venv-gpu12`（torch 2.8.0+cu129，CUDA GPU）；权重 `weights/vmunet_v2.pth`（2026-09-12，0917 以来未变） |

耗时口径说明：
- **首图（冷）**：进程内首次分析，承担 torch import + CUDA 初始化 + open_vmunet 权重加载（171.6MB）+ 首次推理；**不计入单张耗时**。
- **单张（热态）**：预热完成后的 100 张，n=100，mean / p95 / min / max。
- 本环境深度通道正常可用（无 `mamba_ssm` 缺失问题，0917 文档「已知短板」第 3 条不适用）。

## 二、实测指标（2026-10-10）

| 数据集 | 篡改类型 | 融合准确率 | 融合检出率 | 融合误报率 | 融合 AUC |
|---|---|---|---|---|---|
| Columbia | 自然照片 · 拼接 | 78.0% | 66.0% | 10.0% | 0.872 |
| AutoSplice | 自然照片 · 扩散重绘（JPEG75） | 56.0% | 18.0% | 6.0% | 0.627 |
| GRIP CMFD | 自然照片 · 同图复制 | 50.0% | 6.0% | 6.0% | 0.519 |

分通道对照：

| 数据集 | 深度单通道（acc/recall/FPR/AUC） | 传统单通道 | 融合 |
|---|---|---|---|
| Columbia | 76.0% / 64.0% / 12.0% / 0.792 | 61.0% / 28.0% / 6.0% / 0.792 | **78.0% / 66.0% / 10.0% / 0.872** |
| AutoSplice | 59.0% / 26.0% / 8.0% / 0.597 | 51.0% / 2.0% / 0.0% / 0.550 | **56.0% / 18.0% / 6.0% / 0.627** |
| GRIP | 51.0% / 6.0% / 4.0% / 0.519 | 50.0% / 2.0% / 2.0% / 0.500 | **50.0% / 6.0% / 6.0% / 0.519**（两通道均无信号） |

## 三、实测耗时（单张）

| 数据集 | 首图（冷） | 热态 mean | 热态 p95 | 热态 min / max | 100 张合计 |
|---|---|---|---|---|---|
| Columbia | 2.56s | 4.08s | 6.33s | 0.25s / 7.51s | 408.1s |
| AutoSplice | 8.03s | 3.67s | 4.01s | 0.12s / 4.16s | 367.2s |
| GRIP | 3.03s | 5.19s | 7.75s | 0.41s / 7.93s | 519.4s |

说明：
- 热态单张约 3.7–5.2s，其中深度通道（open_vmunet 256×256 整图推理）占大头；热态 min 0.12s 为极少数小图快速路径。
- 首图（冷）2.6–8.0s 与数据集首张图尺寸/解码成本相关。**App 常驻服务**在启动时已由 #107 任务 1 的后台预热消除 torch/CUDA 冷启动部分，但 `open_vmunet` 权重（171.6MB）刻意不预热（见 `app/services/warmup.py` 注释），故 UI 上 daily_image 首图仍会有一次 ~2–4s 的权重加载，属预期。
- 对比 UI 主内核（`ui_unet`，见 `scripts/bench_first_load.py` 实测）：热态 ~0.35s。daily_image 比 UI 主线慢一个量级，前端文案已按实测口径修正（#107 任务 1④）。

## 四、与 2026-09-17 文档数字的差异（如实记录）

| 数据集 | 0917（acc/recall/FPR/AUC） | 1010（acc/recall/FPR/AUC） | 变化 |
|---|---|---|---|
| Columbia | 86.0% / 74.0% / 2.0% / 0.924 | 78.0% / 66.0% / 10.0% / 0.872 | **下移** |
| AutoSplice | 64.0% / 40.0% / 12.0% / 0.753 | 56.0% / 18.0% / 6.0% / 0.627 | **明显下移** |
| GRIP | 50.0% / 6.0% / 6.0% / 0.519 | 50.0% / 6.0% / 6.0% / 0.519 | **完全一致** |

### 归因分析（基于可查证的事实）

已排除：
- **权重**：`weights/vmunet_v2.pth` 时间戳 2026-09-12，0917 以来未变。
- **评测脚本/抽样**：`scripts/eval_daily_image.py` 在 0917 后唯一一次提交是「补数据来源与复现脚本」；抽样为等距确定性（无随机种子），同数据必同子集。
- **融合口径/阈值**：契约 §6 0.7/0.3 与阈值 45 均未改动（#107 边界要求）。

可查证的变化：
- **输入数据**：Columbia（官方 TIFF → 本地 PNG 转存）与 AutoSplice（官方 zip 解压 + JPEG 配对）的本地副本在 0917 之后**重新获取/重转过**（本地 `data/` 不在 git 内，无法逐字节比对）；解码器（OpenCV/libjpeg）随 `.venv-gpu12` 环境升级亦有变化。解码路径差异会改变输入像素 → 指标随之变化。
- **佐证**：GRIP 数据未重新处理（原始 PNG，一次解压即用），本次数字与 0917 **逐位一致** —— 恰好印证「权重/脚本/口径未变时结果可完全复现」。

**结论**：Columbia / AutoSplice 的数字下移大概率来自**本地数据副本重新转码 + 解码环境变化**，而非内核或口径回归。0917 文档中的 86%/64% 不再作为当前口径下的承诺值，**以本文档（1010）为准**。如需精确归因，需固定数据副本（登记逐文件 SHA256）后重跑，列为后续工作（见 Remaining Blockers）。

## 五、适用域（与 0917 文档一致，本次复核未推翻）

- ✅ **适用**：自然拍摄照片的拼接 / 生成式局部篡改（Columbia、AutoSplice 场景）。仍是本包主场，但按当前口径实测 Columbia 准确率 78%、AutoSplice 56%，**低于 0917 宣称值**，对外引用须用本文档数字。
- ❌ **不适用**：UI 截图、文档票据（走 `ui_unet` / `doc_unet`）。
- ⚠️ **同图复制（copy-move）**：GRIP AUC 0.519 ≈ 随机，能力缺失而非权重问题，与 0917 结论一致。

## 六、已知失效边界（沿用 0917，仍有效）

1. 无分块推理：长边 >1024 整图缩到 256×256，局部篡改被稀释。
2. >1600 万像素输入被编排层拒绝。
3. 误报取舍：阈值 45 取谨慎侧；阈值降到 1 可提检出但误报同步上升（本次三集阈值扫描见日志）。

## 七、复现命令（仓库根目录，数据获取见 0917 文档第四节）

```bash
# 环境：.venv-gpu12（Windows，CUDA）
.venv-gpu12\Scripts\python.exe scripts\eval_daily_image.py --dataset columbia   --data data/Columbia/png
.venv-gpu12\Scripts\python.exe scripts\eval_daily_image.py --dataset autosplice --data data/AutoSplice/extracted/AutoSplice
.venv-gpu12\Scripts\python.exe scripts\eval_daily_image.py --dataset grip       --data data/GRIP_CMFD/extracted/CMFDdb_grip
```

原始日志（不入库，本机 `outputs/` 下留档）：
`eval_daily_image_{columbia,autosplice,grip}_20261010.log`

## 八、本次变更清单（Issue #107 任务 2）

| 文件 | 变更 |
|---|---|
| `scripts/eval_daily_image.py` | 新增预热隔离（首图冷加载单独计时）+ 单张耗时统计（mean/p95/min/max/合计）；判读逻辑零改动 |
| `docs/daily_image_独立评测_20261010.md` | 本文档 |
