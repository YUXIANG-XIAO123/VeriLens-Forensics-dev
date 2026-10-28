# VeriLens · 明鉴

[![CI](https://github.com/YUXIANG-XIAO123/VeriLens-Forensics/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/YUXIANG-XIAO123/VeriLens-Forensics/actions/workflows/ci.yml)

> **面向不同图像域的篡改证据筛查与鉴定归档系统**
> （Domain-Aware Multi-Kernel Evidence Screening & Forensics Archiving Platform）
> 2027"挑战杯"·科技发明制作类参赛项目（开发中 · Gear 1 demo 主线）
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
| 1 | **改没改** | 筛查（UI 截图域分层口径：训练分布内 94% / 跨设备 19% / 真实 App 改图 0/5；拼接域过线 12/25） | ✅ 有能力，**不构成自动定论** |
| 2 | **改在哪** | **像素级定位掩膜**（`mask_path` = prob_map ≥ 0.5，契约 §12.3.2）+ 热力图；块级并集作对照档 | ✅ 有（像素级；仍不构成区域级定性） |
| 3 | **怎么改的** | 粗分类（拼接类 / 非拼接类）+ 置信度 | 🟡 规划中（v0 待做） |
| 4 | **改了什么后果** | 篡改区字段类型 → 争议类型提示 | 🟡 规划中（v0 待做） |

> ⚠️ **第 1 问不是"做不成"，是"有筛查能力但不构成自动定论"** —— 结果一律需人工复核。
> 全部检测结果为**辅助线索**，最终定性由人作出。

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
| `ui_unet` | **UI 截图**（手机屏幕截图） | 训练分布内 94%（⚠️ **历史数据，缺权重指纹 / 数据清单 / 口径记录，不可复跑**；复跑实测 43.5% 检出 / 3.9% 误报，见 #106）· 跨设备 19% · 真实 App 改图 0/5 |
| `traditional` | **拼接**（ELA / 噪声 / ghost / 边缘；权重 0.35 / 0.30 / 0.30 / 0.05） | 拼接过线 12/25；自然图 0/40 过线；**电商 UI 截图存在已知假阳性**（#109：17 张里 8 张超 25，最高 43.5，ELA + ghost 主导） |
| `doc_unet` | **文档 / 票据**（收据、发票文字替换） | 有条件可用，泛化未完成 |
| `open_vmunet` | 自然照片 | 由 `daily_image` 封装使用 |
| `daily_image` | 自然照片（能力包） | 等价于 `auto` 双通道，非新增能力 |
| `teacher_dfstunet` | Gear 2（老师 DFST-UNet） | **空壳**，等源码 |

> `auto` = 默认双通道（open_vmunet + traditional）。选图后系统会自动识别图像域并推荐内核（识别结果与置信度均可见），用户在「域确认」步骤确认后才进入分析，不静默替换。

## 指标引用规则（Issue #166）

凡在文档、Issue、PR、比赛材料、论文中引用**对外指标**，必须同时给出四件套：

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
| UI 截图内核 `ui_unet` | 自研轻量 UNet（1.08 M 参数）+ 块级聚合出分（tail99 + T=0.95 / K=2）；`mask_path` 输出**像素级掩膜**（prob_map ≥ 0.5，契约 §12.3.2），块级并集经 `meta.mask_block_path` 作对照档 | **域内可用**：训练分布内 94%（历史数据，不可复跑）· 跨设备 19% · 真实 App 改图 0/5 |
| 自然照片 `daily_image` | `open_vmunet` 深度 + `traditional` 传统 + 融合层 | **有条件可用**：Columbia AUC 0.869（@45 acc 79.6%）；GRIP ≈ 0.5（对本批无区分力） |
| 文档 / 票据 `doc_unet` | 独立深度内核 | **experimental**：检出 36–61%，无阈值可同时满足「误报 ≤10% + 检出 ≥85%」→ 不得声称可用 |
| 传统辅证 `traditional` | ELA / 噪声 / JPEG-ghost / 边缘 四线索（权重 0.35 / 0.30 / 0.30 / 0.05） | **作为佐证可用**：Columbia AUC 0.800；自然图像存在系统性假阳性（D12 已修 edge 主导问题）；**电商 UI 截图仍有已知假阳性**（#109：8/17 超 25，最高 43.5，ELA + ghost 主导，源于商品图多轮 JPEG 压缩史） |
| 融合决策 | `final = 0.7·deep + 0.3·trad` + 冲突覆盖规则 + D13 域门控 | **可用**：Columbia AUC 0.869；参数经 112 组扫描确认无需调整 |
| 后端 API | Flask（Python 3.12），上传 / 编排 / 案例 / 报告 | **可用** |
| 工作台（前端） | `app/static/revamp/`，原生 JS + CSS 变量 | **可用**：桌面与手机两视口已验证 |
| 经典视图（前端） | `app/templates/`，五阶段步骤条 | **可用**，与工作台共用同一批接口与权重 |
| PDF 鉴定报告 | ReportLab + SHA256 证据链 | **可用**：报告含证据指纹与结论依据 |
| 存证归档 | SHA256 固定 + 案例目录 | **可用** |
| 测试 / CI | pytest + GitHub Actions（全量） | **可用**：CI 282 passed；本地无 node 时 277 passed / 5 skipped（跳过的是前端 JS 语法校验） |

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
| 前端 | **工作台**（`app/static/revamp/`，当前版本）· 经典视图（`app/templates/`）· 原生 JS · CSS 变量 · ak-ui CSS Core |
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
工作台（当前版本）  http://127.0.0.1:5000/static/revamp/index.html
                    顶部四分区：上传图片 / 待复核 / 历史档案 / 新版本判定

经典视图            http://127.0.0.1:5000/
                    五阶段步骤条：上传原图 → 域确认 → 分析 → 证据复核 → 归档
```

两者调用**同一批接口与同一套权重**，分数与结论一致，差别只在界面。

```
权重        见 Releases（tag weights-20260926），不入库
演示样本    examples/demo/（4 组配对图 + 说明）
运行说明    docs/运行与演示指南_20260918.md
演示脚本    docs/演示脚本.md
```

环境搭建细节与排错见 `docs/运行与演示指南_20260918.md`；开发流程见 `docs/development-handbook.md`。

## 代码导览

| 想了解 | 代码位置 | 建议阅读重点 |
|---|---|---|
| 四问是怎么串起来的 | `app/services/analysis.py` · `app/app.py` | 上传 → 域识别 → 内核选择 → 融合 → 报告 的编排顺序 |
| 域识别怎么做 | `app/services/domain_guess.py` | 4 类分类器、权重加载、置信度输出 |
| 深度内核（VM-UNetV2） | `forensics/kernels/provider_open.py` | 推理、热力图生成、掩膜后处理 |
| UI 截图内核 | `forensics/kernels/provider_ui_unet.py` | 块级切分（4×4、overlap 20%）、tail99 聚合、T/K 连通判定、像素级掩膜产物（§12.3.2） |
| 传统辅证 | `forensics/traditional/`（包） | ELA / 噪声 / ghost / 边缘 四线索与归一化 |
| 融合与判据 | `forensics/fusion.py` · 契约 §6 / §12.3 | 加权、冲突覆盖、分档线、D13 域门控 |
| 报告与证据链 | `app/services/report*.py` | SHA256 固定、PDF 生成、证据字段 |
| 评测与复跑 | `scripts/eval_*.py` · `scripts/baseline_compare.py` | 指标定义、清单驱动、四件套口径 |

## 项目结构

```
├── docs/          ← 设计/契约/竞赛材料/上手指南（一切决策先进 docs）
├── app/           ← Flask 后端：上传/案例/编排/PDF 报告
├── forensics/     ← 算法包：kernels(内核适配器) / traditional(传统辅证) / fusion(融合决策)
├── scripts/       ← 跑批/评测/案例生成
├── tests/         ← pytest
├── data/          ← 测试图/案例集（不进 git）
└── outputs/       ← 运行产物（不进 git）
```

## 生命周期与协作

```
Idea/Issue → 设计(docs) → 契约(内核接口) → 实现(feature/PR) → Review → Merge(dev → main) → 答辩版本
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
  - 第 3 问 v0（篡改类型粗分类）
  - 第 4 问 v0（篡改区字段识别 → 后果提示）
  - 跨来源验证（多 App / 多字体 / 多手法）
  - 各内核能力矩阵 + 独立测试记录
- 后续：Gear 2（DFST-UNet 复现/微调，条件触发）+ 大挑校赛材料

## 当前限制

1. **训练分布外能力有限，且已量化**：UI 内核在训练分布内 94%、跨设备 holdout 19%、真实 App 改图 0/5。
   三档必须并列引用，不得单独使用其中任何一个数字。
2. **部分历史指标不可复跑**：UI 内核 94%、STFD 基线 58%、daily_image 0917 版 86/64 ——
   均因当时未留下「权重指纹 / 数据清单 / 口径参数 / 复跑命令」四件套。
   相关文档已统一标注，规范见 `docs/评测记录模板_20261026.md`。
3. **文档域未达生产标准**：检出 36–61%，不满足「误报 ≤10% + 检出 ≥85%」的同时要求，
   **不得对外声称该域可用**，引用数字须带检出率。
4. **GRIP 数据集不能用于比较**：对本批 ELA / 噪声 / 传统 / 融合均为 ≈0.5，谁高谁低都是噪声。
5. **服务器深度链路不可用**：驱动与依赖不兼容，演示一律本地运行 + 录屏兜底。
6. **仓库为 private**：公开前须过授权口径；权重与数据集均在仓库外分发，不入库。


## 参考

- 能力边界与"不声称"清单：`docs/能力声明与定位_20260917.md`
- UI 域内核与实测：`docs/UI截图域内核_20260917.md`
- 风险登记：`docs/风险评估_20260916.md`
- 演示脚本：`docs/演示脚本.md`
- 开发手册（环境 + Git 流程）：`docs/development-handbook.md`
- 决策与假设登记：`docs/decisions.md` / `docs/assumptions.md`
