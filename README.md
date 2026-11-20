<p align="center">
  <img src="app/static/revamp/assets/mark_d1_on_dark.svg" width="88" height="88" alt="明鉴 图形标">
</p>

<h1 align="center">VeriLens · 明鉴</h1>

[![CI](https://github.com/YUXIANG-XIAO123/VeriLens-Forensics/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/YUXIANG-XIAO123/VeriLens-Forensics/actions/workflows/ci.yml)

中文 | [English](./README_EN.md)

> **面向不同图像域的篡改证据筛查与鉴定归档系统**
> （Domain-Aware Multi-Kernel Evidence Screening & Forensics Archiving Platform）
> 图像篡改证据筛查与归档系统（开发中 · Gear 1 demo 主线）
> 状态：**private 开发中** —— 公开前须过授权口径

---

## 概述

**不同图像域上的篡改痕迹差别很大，单一模型无法通吃。** 我们构建了一个**域感知的多内核证据鉴定框架**：
根据输入类型选择对应内核，输出疑似区域与证据，并如实给出**适用范围与失效边界**，最终生成带 SHA256 证据链的归档报告。

```
上传图片 → 判定/选择适用域 → 调用对应内核 → 输出疑似区域 + 分通道证据
        → 标注适用范围与风险提示 → 生成 SHA256 + PDF 鉴定报告
```


## 系统回答的问题

| # | 问题 | 当前能力 | 状态 |
|---|---|---|---|
| 1 | **改没改** | 筛查（UI 截图域分层口径：训练分布内 94% / 跨设备 19% / 真实 App 改图 **11/12**（#183 后；深度通道自身 0/12，判分来自传统通道）；STFD 全量 3932 张实测：深度 16.0%、传统过 45 线 59.4%；拼接域过线 12/25） | ✅ 有能力，**不构成自动定论** |
| 2 | **改在哪** | **像素级定位掩膜**（`mask_path` = prob_map ≥ 0.5，契约 §12.3.2）+ 热力图；块级并集作对照档。真实改图上深度掩膜未验证有效（#186：与改动区 IoU 0.0003，11/12 张恰为 0），定位已改取传统热图（IoU 0.2109） | ✅ 有（像素级；仍不构成区域级定性） |
| 3 | **怎么改的** | 手法说明（描述性）：主导线索 / 命中方位（4×4 网格粒度）/ 是否连片 / 压缩历史；类别判别未达成（线上 0.206，五类随机基线 0.200，`OPEN_TYPES` 为空） | 🟡 说明可用；类别判别未达成 |
| 4 | **改了什么后果** | 证据解读（Q4 v0）：分数 / 通道 / 域 → 能不能用 / 下一步 / 不能推出什么；不推定损失与责任 | ✅ v0 已落地（11 分支） |

> ⚠️ 全部检测结果为**辅助线索**，结果一律需人工复核，最终定性由人作出。

## 与同类系统的区别

1. **域感知多内核框架** —— 不同图像域用不同内核（UI 截图 / 文档票据 / 自然照片 / 拼接），**各自声明适用域与失效边界**，而非一个模型硬吃所有场景
2. **证据可复现** —— 分通道原始分 + 定位掩码 + SHA256 存证；每次分析可回溯
3. **边界透明** —— 能力声明入仓（`docs/能力声明与定位_20260917.md`），**明确写出"不声称什么"**
4. **归档可追溯** —— PDF 鉴定文书（送检原图 + SHA256 + 证据图 + 结论 + 复核提示），区别于只给一个"可疑分数"
5. **方法可迁移** —— 自研**配对退化**增广（clean 与 forged 共享同一处理史），堵死"靠压缩历史区分"的捷径，迫使模型学局部改动本身

## 项目原则

1. **Modular Design** — 定位内核可插拔（当前 6 个注册内核，见下）
2. **Explainability** — 深度主证 + 传统佐证（ELA/噪声/JPEG-ghost/边缘）交叉验证
3. **Fail Gracefully** — 任何内核失败，系统仍可运行并有降级路径
4. **Evidence First** — 每次分析留 SHA256 + 时间戳证据链
5. **Honest Boundary** — **不夸大、不隐藏失效边界**；能力声明随进展更新

## 内核清单（6 个注册 · 4 个具备检测能力）

| provider | 适用域 | 实测状态 |
|---|---|---|
| `ui_unet` | **UI 截图**（手机屏幕截图） | 训练分布内 94%（⚠️ **历史数据，缺权重指纹 / 数据清单 / 口径记录，不可复跑**；复跑实测 43.5% 检出 / 3.9% 误报，见 #106）· 跨设备 19% · 真实 App 改图 0/12（#159）；**域门控保留同向性保护后有效检出 11/12**（#159 裁定，2026-10-28；12/12 过线中另有 1 张为原图自带假阳性，不计入）· **STFD 全量 3932 张检出 16.0%，掩膜与改动区 IoU 0.0058**（#217） |
| `traditional` | **拼接**（ELA / 噪声 / ghost / 边缘；权重 0.35 / 0.30 / 0.30 / 0.05） | 拼接过线 12/25；自然图 0/40 过线；**电商 UI 截图存在已知假阳性**（#109：17 张里 8 张超 25，最高 43.5，ELA + ghost 主导）· **STFD 全量过 45 线 59.4%，61 张干净图 0 张过线、最高 44.0**（#217，余量 1.0 分） |
| `doc_unet` | **文档 / 票据**（收据、发票文字替换） | 有条件可用，泛化未完成 |
| `dfst` | 自然照片（能力包深度通道，**内部**） | Columbia 留出集 24 拼接 + 24 真实：阈值 0.7 时 F1 0.842 / IoU 0.816 / 误报 1/24；权重与模型定义不入库，未配置时自动跳过 |
| `open_vmunet` | 自然照片（`dfst` 未就绪时的回退，**内部**） | 由 `daily_image` 封装使用 |
| `daily_image` | 自然照片（能力包） | 等价于 `auto` 双通道，非新增能力；深度通道 dfst 优先 |

> `auto` = 默认双通道（深度 dfst 优先、open_vmunet 回退 + traditional）。选图后系统会自动识别图像域并推荐内核（识别结果与置信度均可见），用户在「域确认」步骤确认后才进入分析，不静默替换。

## 指标引用规则（Issue #166）

凡在文档、Issue、PR、对外材料、论文中引用**对外指标**，必须同时给出四件套：

```
① 权重指纹：文件 SHA256（前 12 位）+ 来源
② 数据清单：manifest 路径（含逐文件 SHA256），或「未入库」的明确声明
③ 口径参数：阈值 / 权重 / 抽样方式 / 判据线（凡影响结果的一项不可省）
④ 复跑命令：可直接复制执行的一行命令
```

三条硬约束：

```
· 不得单独引用某一个漂亮的数字（如「UI 域 94%」）
· 不得把「训练分布内」的数字当作泛化能力
· 历史数据缺四件套的，一律标注「缺 X，不可复跑；引用须注明」
```

模板与示例：[docs/评测记录模板_20261026.md](docs/评测记录模板_20261026.md)

## 模块状态

> 内核清单只覆盖算法内核；下表按工程模块列。

| 模块 | 已有实现 | 当前状态 |
|---|---|---|
| 域识别 | MobileNetV3-small，4 类（ui / doc / photo / splice） | **可用**：真实截图实测 5/5 判对（95–98%）；跨设备未测 |
| UI 截图内核 `ui_unet` | 自研轻量 UNet（1.08 M 参数）+ 块级聚合出分（tail99 + T=0.95 / K=2）；`mask_path` 输出**像素级掩膜**（prob_map ≥ 0.5，契约 §12.3.2），块级并集经 `meta.mask_block_path` 作对照档 | **域内可用**：训练分布内 94%（历史数据，不可复跑）· 跨设备 19% · 真实 App 改图 11/12（#183 后；深度通道自身 0/12）· STFD 全量 16.0%、掩膜 IoU 0.0058（#217） |
| 自然照片 `daily_image` | `dfst`（就绪时）/ `open_vmunet`（回退）深度 + `traditional` 传统 + 融合层 | **有条件可用**：Columbia 24 拼接 + 24 真实、DFST 阈值 0.7 时 F1 0.842 / IoU 0.816 / 误报 1/24（该 1 张为整片误报 41%，与大面积真改动不可区分）；叠加传统后 AUC 0.869（@45 acc 79.6%）；GRIP ≈ 0.5（对本批无区分力） |
| 文档 / 票据 `doc_unet` | 独立深度内核 | **experimental**：检出 36–61%，无阈值可同时满足「误报 ≤10% + 检出 ≥85%」→ 不得声称可用 |
| 传统辅证 `traditional` | ELA / 噪声 / JPEG-ghost / 边缘 四线索（权重 0.35 / 0.30 / 0.30 / 0.05） | **作为佐证可用**：Columbia AUC 0.800；自然图像存在系统性假阳性（D12 已修 edge 主导问题）；**电商 UI 截图仍有已知假阳性**（#109：8/17 超 25，最高 43.5，ELA + ghost 主导，源于商品图多轮 JPEG 压缩史） |
| 融合决策 | `final = 0.7·deep + 0.3·trad` + 冲突覆盖规则 + D13 域门控 | **可用**：Columbia AUC 0.869；参数经 112 组扫描确认无需调整 |
| 后端 API | Flask（Python 3.12），上传 / 编排 / 案例 / 报告 | **可用** |
| 工作台（前端） | `app/static/revamp/`，原生 JS + CSS 变量 | **可用（默认入口 `/`）**：启动脚本设 `VERILENS_FRONTEND=revamp`；桌面与手机两视口已验证 |
| 经典视图（前端） | `app/templates/`，五阶段步骤条 | **可用（`/main`）**，与工作台共用同一批接口与权重 |
| PDF 鉴定报告 | ReportLab + SHA256 证据链 | **可用**：报告含证据指纹、分通道依据与结论适用范围 |
| 存证归档 | SHA256 固定 + 案例目录 | **可用** |
| 测试 / CI | pytest + GitHub Actions（全量） | **可用**：pytest 326 条全过；CI 全绿（2026-11-05） |

## 评测结论（2026-11 更新）

三份记录合起来，构成当前对「这个系统能做什么」的完整依据。数字都可复跑，口径见各文档。

| 记录 | 数据 | 结论 |
|---|---|---|
| [STFD 全域评测](docs/STFD全域评测_深度vs传统_20261103.md) | 3932 张篡改 + 61 张干净，深度 / 传统同口径 | 深度 16.0% · 传统过 45 线 59.4%；干净图传统最高 44.0、0 张过线。**UI 截图域的判别力在传统通道**，余量只有 1.0 分 |
| [训练线相位 1](docs/训练线相位1_结论_20261103.md) | pos_weight 五组 + 混入 19% 干净负样本 | 检出从 15.8% 推到 55.0%，误报从 3.3% 涨到 32.8%；补干净负样本后回到 24.2% / 9.8%，等误报预算下未超过旧权重。**曲线没抬起，只是沿同一条线收回来** |
| [外部基线跨域探针](docs/Cross_Domain_Probe_External_Baseline_20261105.md) | 外部扩散取证模型，14 张（含 4 张原件） | 14/14 全饱和（0.9962–1.0000），原件与篡改件无法区分。**跨域失效是普遍现象，域感知是必需设计** |

合起来是一句话：深度内核的失效在**特征层**（它响应文字边缘与色块交界，不响应局部像素不一致），调参、加数据、换更强骨干都改不动；因此产品主张放在**检测不可靠时结论仍然可用**——三档边界、分通道证据链、人工复核入口。

## 团队

| 角色 | 成员 |
|---|---|
| Project Lead & Architect | 肖宇翔 |
| Backend & Inference Engineer | 周子健 |
| Forensics & Frontend Engineer | 庾杨发 |
| Competition Advisor · Test & Demo Engineer | 周健豪 |

## 技术栈

| 层 | 技术 |
|----|------|
| 深度内核 | VM-UNetV2（PyTorch 2.8 + mamba_ssm 2.2.5，GPU 推理） |
| 传统辅证 | OpenCV（ELA / 噪声 / JPEG-ghost / 边缘） |
| 融合决策 | 自研融合层（深度主证 + 传统佐证 + 冲突规则） |
| 域识别 | 自训练图像域分类器（4 类） |
| 后端 | Flask（Python 3.12） |
| 前端 | **工作台**（`app/static/revamp/`，默认入口 `/`）· 经典视图（`app/templates/`，`/main`）· 原生 JS · CSS 变量 · ak-ui CSS Core |
| 报告 | ReportLab（PDF 鉴定文书） |
| 存证 | SHA256 + 案例归档 |
| 测试 / CI | pytest · GitHub Actions |

## 快速开始

```
pip install -r requirements.txt            # 基础环境（CPU 可跑）
pip install -r requirements-gpu.txt        # GPU 深度内核（可选，Windows + Python 3.12）

python -m app.app                          # 启动
（Windows 也可双击 scripts/ 下的启动脚本）
```

启动后有两个入口：

```
工作台（默认）      http://127.0.0.1:5000/
                    顶部四分区：上传图片 / 待复核 / 历史档案 / 同源对比

经典视图            http://127.0.0.1:5000/main
                    五阶段步骤条：上传原图 → 域确认 → 分析 → 证据复核 → 归档

报告页              /report（工作台）· /main/report（经典）
```

两者调用**同一批接口与同一套权重**，分数与结论一致，差别只在界面。

入口由 `VERILENS_FRONTEND` 决定：`scripts/` 下的启动脚本默认设 `revamp`，所以双击脚本开的就是工作台；直接 `python -m app.app` 且未设该变量时，`/` 走经典视图。`/main` 与 `/main/report` 不受开关影响，随时可回。

```
权重        见 Releases（tag weights-20260926），不入库
            实验室 DFST-UNet 的权重与模型定义都不入本仓库：
            权重放 weights/dfst_natural.pth，模型定义路径写 forensics/config_local.py
演示样本    examples/demo/（4 组配对图 + 说明）
运行说明    docs/运行与演示指南_20260918.md
演示脚本    docs/演示脚本.md
```

**提交纪律（CI 硬拦）**：`scripts/check_no_private_assets.py` 会在 CI 里检查本次改动的文件，
命中「权重文件 / `weights/` 目录 / `config_local.py` / 实验室模型定义 / 单文件 >50 MB」直接 fail。
`.gitignore` 只防手滑，拦不住 `fusion_su_modify.py` 这类实验室代码，所以这道检查放在提交环节。

环境搭建细节与排错见 `docs/运行与演示指南_20260918.md`；开发流程见 `docs/development-handbook.md`。

## 系统架构

下图按 `main` 当前代码的执行顺序画，只画已实现的组件，规划中的部分不在图上。

```mermaid
flowchart TD
    UI[检测页 / 报告页] --> UP[POST /api/upload<br/>SHA256 存证]
    UI --> GD[POST /api/guess_domain<br/>MobileNetV3-small · 4 类]
    GD --> CF{域确认}
    UP --> AN[POST /api/analyze]
    CF --> AN
    AN --> OR[run_analysis<br/>app/services/analysis.py]
    OR --> TR[传统通道 traditional<br/>ELA / 噪声 / ghost / 边缘]
    OR --> DP[深度通道 · 选定内核<br/>60s 超时]
    DP -. 超时或异常 .-> DF[status = failed]
    TR --> FU[fuse<br/>forensics/fusion.py]
    DP --> FU
    DF --> FU
    FU --> LC{final_channel}
    LC -->|deep / fused| LD[定位取深度掩膜]
    LC -->|traditional| LT[定位取传统热图]
    LD --> RD[解释状态 / 手法说明 / 证据解读]
    LT --> RD
    RD --> RP[报告页 / PDF<br/>同源证据图 + SHA256]
```

读代码时容易看反的六处：

1. **域识别是独立接口，不在分析链路里**。前端先调 `/api/guess_domain`，用户在域确认步骤点过之后，才把 `guess_domain` 和 `kernel` 一起提交给 `/api/analyze`。改 `analysis.py` 不会让域识别自动生效，改 `guess_domain.py` 也不会。
2. **传统通道每次都会跑**。`run_analysis` 先跑传统再跑深度，跑之前先用像素上限（4000×4000）挡一次。深度超时或异常时 `fuse` 走 `traditional_fallback`，`source="fallback"`，页面照样出结论。
3. **`final` 有三种算法**。`kernel="auto"` 走加权 `round(0.7×深度 + 0.3×传统)`；显式选内核时 `domain_gate=True`，`final = round(0.7×深度)`，传统降为佐证；选 `traditional` 时根本不跑深度，`final` 就是传统分。
4. **冲突标记不等于改用传统分**。`evidence_conflict` 只在深度 < 15 且传统 ≥ 40 时成立，还要 `TRAD_OVERRIDE_ON_CONFLICT` 开着、内核在 `CONFLICT_OVERRIDE_KERNELS`（当前只有 `ui_unet`）里。门控下其他内核触发冲突时，`final` 仍按深度出，只在结论里挂人工复核提示。
5. **定位跟判分同源**。`select_localization` 读 `final.final_channel`，`fused` 也归深度（像素级掩膜只有深度通道产出）。报告页与 PDF 都读 `final.localization`，不要按 `evidence_conflict` 反推该用哪张图。
6. **注册 6 个内核，不等于 6 个能出分**。`dfst` / `open_vmunet` 是 `daily_image` 内部的深度通道（`selectable=False`，不进下拉）；`daily_image` 是把「深度 + traditional」包成一个内核的能力包，不新增能力。各内核的实测状态见上面的「内核清单」。

接口字段与约束以 [`docs/architecture/内核接口契约_v1.md`](docs/architecture/内核接口契约_v1.md) 为准。

## 代码导览

| 想了解 | 代码位置 | 建议阅读重点 |
|---|---|---|
| 四问是怎么串起来的 | `app/routes/analyze.py` · `app/services/analysis.py` | 请求入口 → 双通道 → 融合 → 定位 → 解读 的编排顺序 |
| 域识别怎么做 | `app/services/domain_guess.py` | 4 类分类器、权重加载、置信度输出 |
| 深度内核（VM-UNetV2） | `forensics/kernels/provider_open.py` | 推理、热力图生成、掩膜后处理 |
| UI 截图内核 | `forensics/kernels/provider_ui_unet.py` | 块级切分（4×4、overlap 20%）、tail99 聚合、T/K 连通判定、像素级掩膜产物（§12.3.2） |
| 传统辅证 | `forensics/traditional/`（包） | ELA / 噪声 / ghost / 边缘 四线索与归一化 |
| 融合与判据 | `forensics/fusion.py` · 契约 §6 / §12.3 | 加权、冲突覆盖、分档线、D13 域门控 |
| 报告与证据链 | `app/services/report*.py` | SHA256 固定、PDF 生成、证据字段 |
| 评测与复跑 | `scripts/eval_*.py` · `scripts/baseline_compare.py` | 指标定义、清单驱动、四件套口径 |

## 项目结构

```
├── docs/          ← 设计/契约/对外材料/上手指南（一切决策先进 docs）
├── app/           ← Flask 后端：上传/案例/编排/PDF 报告
├── forensics/     ← 算法包：kernels(内核适配器) / traditional(传统辅证) / fusion(融合决策)
├── scripts/       ← 跑批/评测/案例生成
├── tests/         ← pytest
├── data/          ← 测试图/案例集（不进 git）
└── outputs/       ← 运行产物（不进 git）
```

## 生命周期与协作

```
Idea/Issue → 设计(docs) → 契约(内核接口) → 实现(feature/PR) → Review → Merge(dev → main) → 发布版本
```

- 分支：`main`（可演示，受保护）← `dev`（集成）← `feature/*`
- 文档与开发细则见 `docs/`（handbook 先读）
- 发 PR 前自行撰写正文（格式见 `docs/development-handbook.md` 附录 B）

## 第一次贡献

1. 读 `docs/development-handbook.md`（环境搭建 + Git 流程，约 30 分钟）
2. 认领 `Issues` 里 Assignee 是自己的任务（按 Issue 内"一步步"执行）
3. 开分支 → 写代码 → 提交 → 发 **Pull Request** → 等 review
4. 卡住 15 分钟没头绪 → 群/评论区提问，附报错截图

## 里程碑（Gear 1）

- ~~W1-W6：工程骨架 + 传统辅证 + 内核接入 + 融合决策 + Web v1（端到端 demo）~~ **已完成**
- **近期已完成**：域自动识别（PR #86）· 聚合参数优化 72%→94%（PR #85）· 能力边界实测（PR #100）· 五阶段前端流程（PR #101）
- **W7-W12**：
  - 第 3 问 v0（篡改类型粗分类）——已落地为描述性手法说明（`forensics/method_note.py`）；类别判别线上 0.206，未达成
  - 第 4 问 v0（篡改区字段识别 → 后果提示）——已落地为「证据解读」（`forensics/evidence_reading.py`）
  - 跨来源验证（多 App / 多字体 / 多手法）
  - 各内核能力矩阵 + 独立测试记录
- 后续：Gear 2（DFST-UNet 复现/微调，条件触发）+ 演示与对外材料

## 当前限制

1. **训练分布外能力有限，且已量化**：UI 内核三档为 训练分布内 94% / 跨设备 holdout 19% /
   真实 App 改图 **11/12**（#183 后：深度通道自身 0/12，判分经传统通道同向性保护产生，
   12/12 过线中 1 张为原图自带假阳性，不计入）。
   三档必须并列引用，不得单独使用其中任何一个数字。
   2026-11-03 用 STFD 全量 3932 张复核，深度检出 16.0%，与 120 张测试集的 15.8% 一致——
   小样本没有失真，深度通道确实只有这个水平。

   > 依据：同一批 12 对样本上，原图的 `final` 均分是 **5.8**，篡改后的 `final` 均分**也**是 **5.8**，
   > 完全相同。阈值调低不会让两者分开，因为两者本来就没有差。
2. **部分历史指标不可复跑**：UI 内核 94%、STFD 基线 58%、daily_image 0917 版 86/64 ——
   均因当时未留下「权重指纹 / 数据清单 / 口径参数 / 复跑命令」四件套。
   相关文档已统一标注，规范见 `docs/评测记录模板_20261026.md`。
3. **文档域未达生产标准**：检出 36–61%，不满足「误报 ≤10% + 检出 ≥85%」的同时要求，
   **不得对外声称该域可用**，引用数字须带检出率。
4. **GRIP 数据集不能用于比较**：对本批 ELA / 噪声 / 传统 / 融合均为 ≈0.5，谁高谁低都是噪声。
5. **服务器深度链路不可用**：驱动与依赖不兼容，演示一律本地运行 + 录屏兜底。
6. **仓库为 private**：公开前须过授权口径；权重与数据集均在仓库外分发，不入库。
7. **哈希能证明什么、不能证明什么**：报告里的 SHA256 只能证明「从计算那一刻起，文件未再改动」；
   **不能证明图片在采集之前就是真实的**，也不解决原始来源、采集过程或证据效力问题。
   报告由此只声称「本次分析记录的完整性」，不声称「这张图必然是原件」。


## 参考

- 能力边界与"不声称"清单：`docs/能力声明与定位_20260917.md`
- UI 域内核与实测：`docs/UI截图域内核_20260917.md`
- 评测口径：`docs/数字出处对照表_U8_20261105.md`（19 条数字逐条标来源与可复跑性：可复跑 12 / 缺条件 3 / 不可复跑 4）
- 冻结与回归：`docs/冻结回归清单_20261105.md`
- 样例报告（PDF）：`docs/assets/bu6_samples_20261103/`
- 对外素材（300 dpi 图 + 口径页）：`docs/assets/bu9_20261103/`
- 风险登记：`docs/风险评估_20260916.md`
- 演示脚本：`docs/演示脚本.md`
- 开发手册（环境 + Git 流程）：`docs/development-handbook.md`
- 决策与假设登记：`docs/decisions.md` / `docs/assumptions.md`
