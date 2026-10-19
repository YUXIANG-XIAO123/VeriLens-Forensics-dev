# daily_image 指标漂移归因（Issue #156，2026-10-19）

> 关联：#149（独立评测）、#107（同批交付）｜被归因对象：[日常图片检测_能力包_20260917.md](日常图片检测_能力包_20260917.md) 第三节的指标表
> 结论一句话：**不存在运行期回归，也不存在数据/解码/抽样差异（三项均已实测排除）；0917 文档的指标与其自称口径不一致，原始出处无法逐位复原——属于记录错误，不是当前管线的指标下移。**

---

## 一、结论

### 判定：性质已定位（文档记录/口径错配），原始出处未定位

| 判定项 | 结论 |
|---|---|
| 数据副本重转码 | **排除**：Columbia 抽样 100 张，官方 TIFF 与当前 PNG 像素**逐位一致（100/100，最大差 0）** |
| 解码环境（PIL vs cv2） | **排除**：三数据集各 100 张，两种解码器像素**逐位一致（300/300）** |
| 抽样协议 | **排除**：0917 版与当前脚本选出的文件名、路径**完全一致（3/3 数据集）** |
| 同环境重跑稳定性 | **完全一致**：20 张跑两遍，逐图分数 0/20 不一致；另有两轮 100 张完整跑分完全相同 |
| 代码回归（0917 文档提交 → 当前） | **不存在**：用文档提交 `7288f6c` 的代码跑今天的数据，得到 **76.0/61.0/78.0（AUC 0.792/0.792/0.872）**，与当前 HEAD 逐项相同 |

**已查清的事实**：

1. 0917 文档自称口径是「**50 真实 + 50 篡改、阈值 45**」，但该口径下无论 0917 提交代码还是当前代码，都只能得到 76.0/61.0/78.0 —— **复现不出文档写的 86.0/75.0/86.0**。
2. 文档的「传统单通道 Columbia 75.0%」可被**精确复现**为：**重写前的传统通道、60+60 抽样、传统通道自己的门限 20** → **75.0%**（准确率）。也就是说该行不是 50+50、也不是阈值 45。
3. 传统通道在 2026-09-17 **20:41:13** 完成「局部异常」口径重写（`2bdcca6`），能力包与文档分别在 **20:41:21 / 21:01:24** 提交 —— 中间只有 20 分钟，不足以重跑三个数据集。文档数字因此沿用了重写前的临时测量。

**未能查清的部分**：文档的「深度 78.0%」「融合 86.0/74.0/2.0」（以及 AutoSplice 的 61/64）**无法在任一可检出提交上逐位复现**。尝试过 60+60 抽样、tiled 推理期代码，均只能接近、不能命中（见第二节 ④）。因此**不能**把漂移归因到某个可指认的单一变量；能确定的是：它不是数据、不是解码、不是抽样、不是当前代码。

### 影响有多大

| 数据集 | 0917 文档（不可复现） | 当前可复现口径（50+50，阈值 45） | 差 |
|---|---|---|---|
| Columbia | 86.0% / 74.0% / 2.0% / AUC 0.924 | **78.0% / 66.0% / 10.0% / 0.872** | 准确率高估 8.0 点 |
| AutoSplice | 64.0% / 40.0% / 12.0% / AUC 0.753 | **56.0% / 18.0% / 6.0% / 0.627** | 准确率高估 8.0 点 |
| GRIP | 50.0% / 6.0% / 6.0% / 0.519 | 50.0% / 6.0% / 6.0% / 0.519 | 0 |

**当前指标没有变差，是 0917 文档写高了。** 对外引用一律用 1010 复现值。

### 无法逐位复现的部分（如实声明）

文档的「深度 78.0%」「融合 86.0/74.0/2.0」两行，**无法在任一可检出提交上逐位复现**。最接近的是 60+60 抽样下的当前代码（深度 79.2%、融合 83.3/76.7/10.0），仍差 1–3 点。因此本单的结论精确到「口径 + 历史状态错配」，**不能**归因为某一个可指认的单一变量。

---

## 二、实验与数字

复现脚本：[scripts/attr_daily_image_drift.py](../scripts/attr_daily_image_drift.py)（只读数据，不改融合口径/判据线/权重）。

### ① 评测用图逐文件 SHA256

清单入库（300 个文件，每集 100 张）：

- [daily_image_columbia_20261010.json](../scripts/eval_manifests/daily_image_columbia_20261010.json)
- [daily_image_autosplice_20261010.json](../scripts/eval_manifests/daily_image_autosplice_20261010.json)
- [daily_image_grip_20261010.json](../scripts/eval_manifests/daily_image_grip_20261010.json)

```bash
python scripts/attr_daily_image_drift.py manifest
```

每条含 `id / group / label / path / bytes / sha256`，抽样为 `sample_balanced(per_class=50)`，等距、无随机种子。

### ② 同环境重跑两次

```bash
python scripts/attr_daily_image_drift.py repeat --dataset columbia --limit 20
```

```
[repeat] columbia｜抽样 20 张｜跑两遍（同环境、同文件）
  第一遍 final 分数样本：[85, 85, 67, 82, 82]
  第二遍 final 分数样本：[85, 85, 67, 82, 82]
  逐图不一致：0 / 20
  结论：完全一致（评测本身确定性，可复现）
```

另有两轮 100 张完整跑分（0917 提交代码 / 当前 HEAD），结果逐项相同：

```
深度 76.0% / 64.0% / 12.0% / AUC 0.792
传统 61.0% / 28.0% /  6.0% / AUC 0.792
融合 78.0% / 66.0% / 10.0% / AUC 0.872
```

### ③a 数据重转码（Columbia：官方 TIFF vs 当前 PNG）

```bash
python scripts/attr_daily_image_drift.py transcode
```

```
[transcode] Columbia 抽样 100 张｜TIFF 缺失 0 张
  像素逐位相同：100｜不同：0
  结论：PNG 与官方 TIFF 像素逐位一致 → 转码不是变量
```

PNG 是无损容器，当年的「TIFF → PNG」转存没有改变任何像素。

### ③b 解码环境（PIL vs cv2）

```bash
python scripts/attr_daily_image_drift.py decode --dataset columbia   # autosplice / grip 同
```

| 数据集 | 逐位相同 | 不同 |
|---|---|---|
| Columbia | 100 | 0 |
| AutoSplice | 100 | 0 |
| GRIP | 100 | 0 |

`6c08d3d`（09-19 改用 `np.fromfile + cv2.imdecode`）在 ASCII 路径上的结果与旧 `cv2.imread`、PIL 完全一致；旧代码在中文路径下的 `cv2.imread` 失败会走 PIL 兜底，两者像素也一致。

### ③c 抽样协议

```bash
python scripts/attr_daily_image_drift.py samples --old-script <0917 版脚本>
```

```
[samples] columbia: 0917 100 张 / 当前 100 张｜文件名一致 True｜路径一致 True
[samples] autosplice: 0917 100 张 / 当前 100 张｜文件名一致 True｜路径一致 True
[samples] grip: 0917 100 张 / 当前 100 张｜文件名一致 True｜路径一致 True
```

### ④ 代码状态对照（本单的关键实验）

用 git worktree 检出历史提交，**同一份数据、同一权重**重跑：

| 代码状态 | 抽样 / 阈值 | Columbia（acc / rec / FPR / AUC） | 与文档对比 |
|---|---|---|---|
| `7288f6c`（0917 文档提交） | 50+50 / 45 | 融合 **78.0 / 66.0 / 10.0 / 0.872** | 文档写 86.0/74.0/2.0 → **不符** |
| 同上（分通道） | 50+50 / 45 | 深度 76.0 / 64.0 / 12.0 / 0.792；传统 61.0 / 28.0 / 6.0 / 0.792 | 文档写 78.0 / 75.0 → **不符** |
| 当前 HEAD | 50+50 / 45 | 与 `7288f6c` **逐项相同** | 无回归 |
| 传统重写前 `41f5101` | 50+50 / 45 | 传统 51.0 / 4.0 / 2.0 / 0.749 | — |
| 传统重写前 `41f5101` | 60+60 / **20** | 传统 **75.0** / 61.7 / 11.7 / 0.760 | **精确命中文档的 75.0%** |
| 当前 HEAD | 60+60 / 45 | 深度 **79.2** / 71.7 / 13.3 / 0.850；融合 **83.3 / 76.7 / 10.0 / 0.905** | 接近文档 78.0 / 86.0，但非逐位 |
| 当前 HEAD（AutoSplice） | 60+60 / 45 | 融合 **53.3 / 18.3 / 11.7 / 0.560** | 与文档 64.0/40.0/12.0 不符 |
| tiled 推理期 `71c78c8` | 50+50 / 45 | 深度 71.0 / 76.0 / 34.0 / 0.784 | 与文档 78.0 不符（tiling 提召回但误报爆炸，故当天 12:48 已撤销） |

时间线（2026-09-17，均 +08:00）：

```
01:47  合入 tiled 推理（PR #60）
12:48  撤销 tiled 推理（PR #65）
20:41:13  传统通道重写为「局部异常」口径（2bdcca6）
20:41:21  新增 daily_image 能力包（6427675）
21:01:24  能力包文档提交（7288f6c）—— 正文仍写 86.0% / 64.0%
```

---

## 三、对既有结论的修正

1. [日常图片检测_能力包_20260917.md](日常图片检测_能力包_20260917.md) 第三节的 86.0% / 64.0% **作废**，以 [daily_image_独立评测_20261010.md](daily_image_独立评测_20261010.md) 的 78.0% / 56.0% / 50.0% 为准。
2. #149 正文与 1010 评测文档中的「数据副本重转码 + 解码环境变化」归因**作废**（本单已实测排除）。
3. 适用域结论（拼接/生成式可用、UI/文档不适用、copy-move 无效）不受影响 —— 这些结论由 AUC 与跨域对照支撑，且 GRIP 数字本就逐位一致。

## 四、复现

```bash
# 环境：.venv-gpu12（Windows / CUDA）
python scripts/attr_daily_image_drift.py manifest
python scripts/attr_daily_image_drift.py repeat   --dataset columbia --limit 20
python scripts/attr_daily_image_drift.py transcode
python scripts/attr_daily_image_drift.py decode   --dataset columbia
python scripts/attr_daily_image_drift.py samples  --old-script <0917 版 scripts/eval_daily_image.py>

# 历史代码对照（worktree）
git worktree add $env:TEMP\v0917 7288f6c
cd $env:TEMP\v0917; python scripts/eval_daily_image.py --dataset columbia --data <repo>/data/Columbia/png
```

本机日志（不入库，`outputs/`）：`attr_oldcode_columbia.log`、`attr_fullset_columbia_trad.log`、`attr_old_trad_columbia.log`、`attr_tiled_oldcode_columbia.log`、`attr_60_sample_columbia.log`、`attr_60_sample_autosplice.log`。
