# VeriLens · 明鉴

> **截图证据真伪鉴定系统**（Knowledge-Driven / Explainable Image Forensics Platform）
> 2027"挑战杯"·科技发明制作类参赛项目（开发中 · Gear 1 demo 主线）
> 状态：**private 开发中** —— 涉及未发表论文方法（DFST-UNet，Gear 2），公开前须过授权口径

---

## 一句话定位

上传一张截图，系统回答**四连问**：

> **改没改** → **改在哪**（像素级热力图）→ **怎么改的**（篡改类型：拼接/copy-move/重压缩/涂抹）→ **改了有什么后果**（涉及金额/账号/时间等敏感字段）

并输出带**证据链**（SHA256 + 时间戳）的 PDF 鉴定报告。

## 三张差异化牌

1. **自研 SOTA 内核**：DFST-UNet 家族（AUC 98.67 / F1 84.93，微调口径）——Gear 2；Gear 1 用开源/传统内核如实标注
2. **问题代差**：经典篡改保底 + AIGC 局部编辑定位（BBC-PAIR）前瞻评测
3. **场景纵深**：截图证据 → 篡改类型 + 敏感字段后果 → 证据链 PDF 鉴定文书（区别于"可疑分数"）

## 项目原则

1. **Modular Design** — 定位内核可插拔：老师权重 / 开源内核 / 传统算法兜底三选一
2. **Explainability** — 深度主证 + 传统佐证（ELA/噪声/JPEG ghost）交叉验证，输出结构化鉴定意见
3. **Fail Gracefully** — 任何模型失败，系统仍可运行并有降级路径
4. **Evidence First** — 每次分析留 SHA256 + 时间戳证据链，报告可溯源

## 团队

| 角色 | 成员 |
|---|---|
| Project Lead & Architect | 肖宇翔 |
| Backend & Inference Engineer | 周子健 |
| Forensics & Frontend Engineer | 庾杨发 |
| Competition Advisor · Test & Demo Engineer | 周健豪 |

## 项目结构

```
├── docs/          ← 设计/契约/竞赛材料/新手手册（一切决策先进 docs）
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

## 第一次贡献（新人从这里开始）

1. 读 `docs/development-handbook.md`（环境搭建 + Git 流程，约 30 分钟）
2. 认领 `Issues` 里 Assignee 是自己的任务（按 Issue 内"一步步"执行）
3. 开分支 → 写代码 → 提交 → 发 **Pull Request** → 等 review
4. 卡住 15 分钟没头绪 → 群/评论区提问，附报错截图

## 里程碑（Gear 1）

- W1-W6：工程骨架 + 传统辅证 + 内核接入 + 融合决策 + Web v1（端到端 demo）
- W7-W12：类型识别 v0 + OCR 敏感字段 + 案例集 + 评测页
- 后续：Gear 2（DFST-UNet 复现/微调，条件触发）+ 大挑校赛材料
