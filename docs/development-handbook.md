# Development Handbook v1（新人上手指南）

> 2026-09-09 ｜ 面向：周子健、庾杨发（第一次参与这类项目的队友）
> 配套《项目执行计划_Gear1主线_v1》与《GitHub框架与团队分工》
> 原则：**先跑起来，再求理解**。遇到卡点 15 分钟解决不了就问，不要硬扛。

---

## 1. 这个项目是做什么的？

一句话：**上传一张截图，系统回答四个问题**——

> 改没改？→ 改在哪（红色热力图）？→ 怎么改的（拼接/抠图/重压缩…）？→ 改了有什么后果（涉及金额/账号？）

最终输出一份带"证据指纹"的 PDF 鉴定报告。目标赛事：2027 挑战杯·科技发明制作类。

**技术栈一览（Gear 1 阶段）**

| 用途 | 技术 | 说明 |
|---|---|---|
| Web 后端 | Python + Flask | 轻量、入门友好 |
| 图像算法 | OpenCV + Pillow + numpy | 传统取证线索全靠它 |
| 报告 | reportlab | 生成 PDF |
| 前端 | HTML + JS（先不引框架） | 上传页 + 结果展示 |
| 版本控制 | Git + GitHub | 团队协作 |

---

## 2. 第一步：装好本地环境（约 20 分钟）

要求：Windows + 已装 Python 3.10+。**不要用系统 Python 直接装包**，先建独立环境：

```bash
# 1) 建虚拟环境（名字随意，建议 venv）
python -m venv venv

# 2) 激活（Windows）
venv\Scripts\activate

# 3) 装依赖（仓库初始化后会有 requirements.txt）
pip install flask opencv-python pillow numpy reportlab
```

> 装 opencv 若网速慢，可加国内镜像：`pip install -i https://pypi.tuna.tsinghua.edu.cn/simple opencv-python`

验证：

```bash
python -c "import flask, cv2, numpy, PIL, reportlab; print('OK')"
```

看到 `OK` 就说明环境好了。

---

## 3. 仓库与分支（Git 从零速成）

**概念一句话**：Git 是"存档 + 平行世界"工具。`commit`=存档，`branch`=平行世界，`PR`=申请把你的平行世界合并回去（Owner Review 后才合）。

**日常四连（每天重复）**：

```bash
git pull                      # ① 拉取队友最新代码（开工前必做）
git checkout -b feature/你的活  # ② 开一个自己的分支（只开一次）
# ...写代码...
git add .                     # ③ 把改动放进暂存区
git commit -m "模块: 做了什么"  # ④ 存档（写清楚！）
git push origin feature/你的活  # ⑤ 推到 GitHub
```

**提交信息格式**（重要，Owner Review 靠它）：

```
后端: 新增上传文件 SHA256 记录
取证: 修复 ELA 热力图在灰度图上的报错
```

**完成一个功能后 → 发起 PR**：GitHub 网页上点 Compare & pull request → 标题写功能名 → 描述写"做了什么 + 怎么验证"→ 等Owner Review。**项目负责人 merge 前不要自己合。**

**常见坑**

| 情况 | 处理 |
|---|---|
| `git pull` 冲突 | 别慌，别乱删。把报错截图发群里 |
| 忘了开分支直接改 main | 没 push 就 `git stash` 再重来；已 push 立刻说 |
| `pip` 装包报错 | 先确认 venv 激活了（命令行开头有 `(venv)`） |
| 文件传不上去（大文件/权重） | 正常的，`.gitignore` 已排除，权重/数据集不进仓库 |

---

## 4. 代码目录导览（初始化后对照看）

```
├── docs/            所有文档（先读 handbook 和架构）
├── app/             Flask 后端：路由、上传、案例、报告
├── forensics/       算法包 ★核心
│   ├── kernels/     深度内核适配器（base 抽象 + 具体实现）
│   └── traditional/ 传统线索：ELA / 噪声 / JPEG ghost / 边缘
├── scripts/         跑批 / 评测 / 生成案例
├── tests/           自动化测试
├── data/            测试图片（不进 git）
└── outputs/         运行结果（不进 git）
```

---

## 5. 代码规范（先遵守这些，别自由发挥）

1. **命名**：函数/变量小写加下划线（`calculate_heatmap`），类用驼峰（`ElaAnalyzer`），一眼看懂
2. **注释**：函数写一句"干什么 + 参数/返回值"，复杂逻辑写"为什么"
3. **不提交**：权重文件（*.pth/*.pt）、图片素材、`outputs/`、`__pycache__/`——`.gitignore` 已处理，别用 `git add -f` 强行提交
4. **报错处理**：文件不存在/路径中文等要给用户看得懂的中文提示，不能裸奔 traceback
5. **中文界面**：页面文案用中文（比赛展示）

---

## 6. 你的第一个任务（项目负责人确认分工后开始）

**周子健（后端）**：跑通最小闭环——写一个上传接口，接收图片 → 计算 SHA256 → 保存到 `uploads/` → 返回"文件名+哈希"给前端。（验收：浏览器上传一张图能看到哈希）

**庾杨发（取证+前端）**：读本地参考代码 `篡改vsAI检测评估_20260905/demo/demo2_ela_splice.py` 和 `demo3_noise_residual_localize.py`（团队自己人写的，有详细注释）→ 把 ELA 函数整理成独立模块，输入图片输出热力图文件。（验收：一张图出一个 ELA 热力图 PNG）

---

## 7. 遇到问题怎么办（按顺序）

1. 看报错第一行（红色字里找"哪行代码"）
2. 复制报错 → 在群里发 → **附上：你执行了什么命令 / 期望结果 / 实际结果**
3. 15 分钟没头绪 → 直接问项目负责人，别不好意思（这是比赛项目，时间宝贵）
4. 本手册没写到的 → 看 `docs/architecture/` 或问

---

## 8. 学习资源（按需看，别焦虑）

- 本地 demo（团队自己的代码，最贴合本项目）：`examples/reference-demos/`（团队早期原理讲解型 demo）
- 概念速查：ELA（误差级别分析）、噪声不一致取证、JPEG 重压缩痕迹——项目负责人答辩时都会讲，先会用再懂原理
- 遇到 Python/Flask 语法问题：直接搜索引擎/问项目负责人，别啃大部头书

---

> **记住**：这个项目 3 个月后要上台给评委演示。你现在写的每一行能跑的代码，都是到时候的底气。加油 ✌️
