<p align="center">
  <img src="docs/assets/readme/cover.jpg" width="100%" alt="VeriLens · 明鉴 — 一张截图改没改过，给出可复核的答案">
</p>

<p align="center">
  <a href="https://github.com/YUXIANG-XIAO123/VeriLens-Forensics-dev/actions/workflows/ci.yml"><img src="https://github.com/YUXIANG-XIAO123/VeriLens-Forensics-dev/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/%E5%86%85%E6%A0%B8-7-6E40C9" alt="7 个内核">
  <img src="https://img.shields.io/badge/tests-430%20passed-1F883D" alt="430 项测试通过">
  <img src="https://img.shields.io/badge/status-public-2EA44F" alt="public">
</p>

<p align="center">中文 · <a href="./README_EN.md">English</a></p>

<p align="center">
  线上演示：<a href="https://constantly-competitions-recall-treatments.trycloudflare.com/">constantly-competitions-recall-treatments.trycloudflare.com</a><br>
  <sub>访问口令单独发放，不在仓库中出现</sub>
</p>

<p align="center">
  <img src="docs/assets/readme/hero.jpg" alt="专业视图：结论卡、判读参数台与判定依据">
</p>

## 它解决什么问题

同一张截图，换一台设备、换一条压缩链路，同一个模型的判断就可能翻面。通用检测工具给出的
「84% 是篡改」这类数字，在这种波动下没法拿来定责。VeriLens 把「判得准不准」换成三个可以
交付的东西：

- **按域挂内核**：UI 截图、文档票据、自然照片、拼接各有适配内核，各自声明适用域与失效条件
- **证据留得住**：分通道原始分、定位掩膜、SHA256 存证，报告里的每句话都能对着原图核对
- **边界写在产品里**：检出率按域分层展示，做不到的说做不到，不做单一数字的承诺

## 系统回答的四件事

| 问题 | 输出 |
|---|---|
| 改没改 | 可疑度 0–100 与风险档（低 / 轻度 / 中 / 高 / 严重） |
| 改在哪 | 原图区域标注 + 掩膜 + 热力图，三者同一坐标系 |
| 怎么改的 | 手法说明（拼接、局部重绘、文字替换等）与判定依据 |
| 结果能不能用 | 证据解读：可用（仅供辅助筛查）/ 受限（需人工复核）/ 不可用，附解读理由 |

## 两种读法

<p align="center">
  <img src="docs/assets/readme/general.jpg" alt="通用视图" width="49%">
  <img src="docs/assets/readme/hero.jpg" alt="专业视图" width="49%">
</p>

<p align="center">通用：结论、位置、建议 · 专业：判定依据、通道明细、判读参数台</p>

通用视图回答「结论是什么」，结论卡下方按需展开三个问题，检测模式下方有内核可用状态灯。
专业视图把判定链路摊开：融合权重、两条通道各自的分数、定位来源、可拖动的判读参数，右侧
另有运行状态与自检面板。工作台顶部是四个分区：上传图片、待复核、版本对比、历史档案；
后三页以统计条、搜索筛选与缩略图卡片呈现，点图可放大。

## 能力与边界

| 口径 | 检出率 | 说明 |
|---|---|---|
| 训练分布内 | 94% | 历史数据，当前权重下不可复跑 |
| 跨设备 holdout | 19% | 换设备或重压缩之后 |
| 真实手工改图 | 11 / 12 | 真机改图样本，报告期内 |

误报预算：128 张未篡改手机截图中，「中」及以上 12 张（9.4%）；干净图传统分最高 44.0，
真实改图最低 45.6，余量 1.6 分。

不声称的内容：

- 不承诺单一检出率数字，引用必须带适用范围
- 不声称覆盖所有篡改类型；未训练的手法与域按「未知」处理
- 不把哈希当作真实性证明：SHA256 只证明从计算那一刻起未再改动，不能证明采集前为真

## 内核

送检下拉可选 4 个：`ui_unet`、`doc_unet`、`traditional`、`daily_image`。另 3 个不单独出现在下拉：`dfst`、`open_vmunet` 是 `daily_image` 内部的深度通道，`ai_generated` 做整图 AI 生成鉴别。

| provider | 适用域 | 状态 |
|---|---|---|
| `ui_unet` | UI 截图 | 主力内核，三档口径见上 |
| `doc_unet` | 文档 / 票据 | 实验性，引用须带检出率 |
| `traditional` | 拼接与合成 | 四线索加权，截图域承担主要判别 |
| `daily_image` | 自然照片 | 能力包：实验室深度 `dfst` 优先，开源深度 `open_vmunet` 回退，加传统通道 |
| `dfst` | 自然照片 | 实验室 DFST-UNet 深度通道，`daily_image` 内部优先；权重与模型定义不入库 |
| `open_vmunet` | 自然照片 | 开源基线，`daily_image` 内部回退用 |
| `ai_generated` | 整图 | AI 生成鉴别，Swin-B 整图分类；只给图像级概率，不定位 |

## 快速开始

**直接看**：打开上面的线上地址，输入口令即可，不需要本地环境。

**本机跑**：

```bat
git clone https://github.com/YUXIANG-XIAO123/VeriLens-Forensics-dev.git
cd VeriLens-Forensics-dev
pip install -r requirements.txt
scripts\启动_仅本机.bat
```

权重、示例数据与本机配置不入库。仓库随附评测指标、报告与可复现脚本；运行所需权重可按文档
自行构建或向维护者申请，获取后放到仓库根目录的 `weights/` 下再启动。

浏览器打开 `http://127.0.0.1:5000`。首次分析要加载权重，冷启动 20–25 秒，之后 3–4 秒。

`scripts\` 下两个脚本的区别：

| 脚本 | 监听地址 | 用途 |
|---|---|---|
| `启动_仅本机.bat` | `127.0.0.1:5000` | 只有本机能访问，调试与自测 |
| `启动_局域网.bat` | `0.0.0.0:5000` | 同一网段的其它设备可访问，现场演示 |

两者都会先打开封面页（`/`），工作台在 `/workbench`；要接入？看 `/developers`（API 开放平台 · 内测）。

脚本优先使用 `VERILENS_PYTHON` 指定的解释器；未设置时依次使用当前 conda 环境、仓库内 `.venv` 与 `PATH` 上的 `python`。换环境时可先 `set VERILENS_PYTHON=C:\path\to\python.exe`。

## 项目结构

```
app/                  Flask 应用、路由与服务编排
app/static/revamp/    工作台前端（通用 / 专业双视图）
forensics/            取证内核、融合决策、证据解读
tests/                430 项测试与样本清单
docs/                 验收记录、评测、决策与协作规范
scripts/              启动与运维脚本
```

## 文档

| 文档 | 内容 |
|---|---|
| [docs/development-handbook.md](docs/development-handbook.md) | 开发与协作规范 |
| [docs/API接入指南.md](docs/API接入指南.md) | API 接入指南（认证 / 限额 / 错误码 / 22 条接口） |
| [docs/测试记录_20261230.md](docs/测试记录_20261230.md) | 自动化测试记录（430 通过、1 跳过，2026-12-30） |
| [docs/PhaseA验收记录_20261030.md](docs/PhaseA验收记录_20261030.md) | Phase A 验收记录 |
| [docs/STFD全域评测_深度vs传统_20261103.md](docs/STFD全域评测_深度vs传统_20261103.md) | 深度与传统通道对比 |
| [docs/四内核能力矩阵_20260918.md](docs/四内核能力矩阵_20260918.md) | 内核能力矩阵 |
| [docs/README_详细版_20261121.md](docs/README_详细版_20261121.md) | 旧版 README（完整技术说明） |

## 限制

- 文档域内核仍是实验性，检出率 36–61%，不作为可用能力对外
- 深度内核在 UI 截图域响应饱和，定位主要依赖传统通道
- 当前只支持单张图片，未做批量与视频
- Windows 本地运行为主，未提供容器镜像

## 团队

| 成员 | 负责 |
|---|---|
| 肖宇翔 | 契约、文档、CI、联调与验收 |
| 周子健 | 后端与推理链路 |
| 庾杨发 | 取证算法与前端 |
| 周健豪 | 测试与演示 |

## 声明

- 本仓当前仅作项目展示与评审用途，作者保留全部权利，未授予开源许可；未经许可不得复制、转载或用于其他用途
- 报告中所有分数与档位来自 `POST /api/analyze`，前端不参与判分；专业视图的参数台只做本地复算，不改变归档结论
- 第三方模型与数据集的使用遵循各自许可，权重不入库
