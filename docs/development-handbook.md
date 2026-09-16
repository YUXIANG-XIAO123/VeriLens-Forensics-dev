# Development Handbook v2（上手指南）

> 版本：v2（2026-09-10 增补） ｜ 面向：周子健、庾杨发、周健豪（第一次参与这类项目的队友）
> v2 变更：新增附录 A · PyCharm 用户指引（含「必须 clone 不要 git init」真实教训）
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

**概念一句话**：Git 是"存档 + 平行世界"工具。`commit`=存档，`branch`=平行世界，`PR`=申请把你的平行世界合并回去（Owner review 后才合）。

**日常四连（每天重复）**：

```bash
git pull                      # ① 拉取队友最新代码（开工前必做）
git checkout -b feature/你的活  # ② 开一个自己的分支（只开一次）
# ...写代码...
git add .                     # ③ 把改动放进暂存区
git commit -m "模块: 做了什么"  # ④ 存档（写清楚！）
git push origin feature/你的活  # ⑤ 推到 GitHub
```

**提交信息格式**（重要，Owner review 靠它）：

```
后端: 新增上传文件 SHA256 记录
取证: 修复 ELA 热力图在灰度图上的报错
```

**完成一个功能后 → 发起 PR**：GitHub 网页上点 Compare & pull request → 标题写功能名 → 描述写"做了什么 + 怎么验证"→ 等 Owner review。**Owner merge 前不要自己合。**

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

## 6. 你的第一个任务（Owner 确认分工后开始）

**周子健（后端）**：跑通最小闭环——写一个上传接口，接收图片 → 计算 SHA256 → 保存到 `uploads/` → 返回"文件名+哈希"给前端。（验收：浏览器上传一张图能看到哈希）

**庾杨发（取证+前端）**：读本地参考代码 `篡改vsAI检测评估_20260905/demo/demo2_ela_splice.py` 和 `demo3_noise_residual_localize.py`（团队自己人写的，有详细注释）→ 把 ELA 函数整理成独立模块，输入图片输出热力图文件。（验收：一张图出一个 ELA 热力图 PNG）

---

## 7. 遇到问题怎么办（按顺序）

1. 看报错第一行（红色字里找"哪行代码"）
2. 复制报错 → 在群里发 → **附上：你执行了什么命令 / 期望结果 / 实际结果**
3. 15 分钟没头绪 → 直接问 Owner（这是比赛项目，时间宝贵）
4. 本手册没写到的 → 看 `docs/architecture/` 或问

---

## 8. 学习资源（按需看，别焦虑）

- 本地 demo（团队自己的代码，最贴合本项目）：`篡改vsAI检测评估_20260905/demo/` 五个脚本从易到难
- 概念速查：ELA（误差级别分析）、噪声不一致取证、JPEG 重压缩痕迹——Owner 答辩时都会讲，先会用再懂原理
- 遇到 Python/Flask 语法问题：直接搜索引擎/问 Owner，别啃大部头书

---

> **记住**：这个项目 3 个月后要上台给评委演示。你现在写的每一行能跑的代码，都是到时候的底气。加油 ✌️


---

## 附录 A · PyCharm 用户指引（针对用 PyCharm 的队友）

### A.0 先看一个真实教训（2026-09-10，重要）

有成员第一次拿代码时**没有 clone 团队仓库**，而是用 PyCharm 新建了空项目 + `git init` 从零写，最后把代码推到了 `master` 分支——结果他的代码和团队 `main` 完全脱节（两套不相干的历史），还要返工整合。

**记住三条铁律：**
1. 仓库里**已有全部代码**，你的第一步永远是 **CLONE（复制团队代码）**；
2. ❌ **永远不要 File → New Project 空建** 来写团队项目；
3. ❌ **永远不要 `git init`**——我们不是从零开始的项目。

### A.1 第一次拿代码（Clone）

1. 打开 PyCharm → 欢迎页点 **Get from VCS**（或 File → New → Project from Version Control）
2. Version control 选 **Git**；URL 填：`https://github.com/YUXIANG-XIAO123/VeriLens-Forensics.git`
3. 目录选你找得到的位置 → **Clone** → 等待下载
4. 若提示登录：用户名 = 你的 GitHub 用户名；密码 = **Personal Access Token**（生成方法见 A.7）
5. 完成后项目自动打开（能看到 README.md、app/、docs/、forensics/ 等——说明拿对了）

### A.2 配置 Python 环境（PyCharm 内）

1. File → Settings → Project → Python Interpreter → Add Interpreter → **Virtualenv Environment → New** → 确定
2. 打开 PyCharm 底部 **Terminal**，粘贴执行：
```
venv\Scripts\activate
pip install -i https://pypi.tuna.tsinghua.edu.cn/simple flask opencv-python pillow numpy reportlab pytest
```
3. 验证：`python -c "import flask, cv2, numpy, PIL, reportlab; print('OK')"` → 看到 OK

### A.3 分支（别直接在 main 上写）

- PyCharm **右下角**显示当前分支（如 main）→ 点击 → **New Branch** → 输入 `feature/你的任务名`（如 `feature/demo-cases`）→ Create
- 切换分支：点右下角分支名 → 选其他分支
- 每天开工先 **Update Project**（Ctrl+T）拉最新团队代码

### A.4 提交（commit）

1. 改完代码 → 右上角绿色对勾 **Commit**（或 Ctrl+K）
2. 勾选要提交的文件 ⚠️ **不要勾 `.idea/` 和 `venv/`**（本机配置/环境，仓库 .gitignore 已忽略；若出现在列表里说明被误跟踪，见 A.6）
3. 写提交说明：`模块: 做了什么`（如 `feat(cases): make_cases 拼接功能第一版`）
4. 点 **Commit**（仅本地存档）或 **Commit and Push**（存档并推送）

### A.5 推送 + 发 PR（Pull Request）

1. 推送：**Ctrl+Shift+K** → Push
2. 发 PR：浏览器打开仓库页面 `https://github.com/YUXIANG-XIAO123/VeriLens-Forensics` → 若你刚推送过会出现黄色横幅 **Compare & pull request** → 点它 → 按模板填「改了什么 / 怎么自测」→ Create pull request
3. 等 Owner review；有修改意见在 PR 评论区改完再推送（自动更新 PR）

### A.6 出错了怎么办（常见自救）

| 情况 | 处理 |
|---|---|
| 不小心提交了 `.idea/` | 本地文件别删，只取消跟踪：`git rm -r --cached .idea` → commit |
| 推错到 master 分支 | **停下别继续推**，群里问 Owner（保留现场，请 Owner 协助合并/转移） |
| 提交信息写错 | `git commit --amend -m "正确说明"`（仅限还没 push 时） |
| 改了文件想放弃 | PyCharm 右键文件 → Git → Rollback（谨慎用，会丢改动） |

### A.7 Personal Access Token（clone/push 登录用）

GitHub 网页 → 右上头像 → **Settings** → **Developer settings** → **Personal access tokens** → Tokens(classic) → **Generate new token** → 勾 `repo` → Generate → **复制保存**（只显示一次）→ 登录时当密码粘贴。
不会操作 → 私聊 Owner，视频带一遍。


---

## 附录 B · PR 与评论格式（参考手册，非自动模板）


> 🔒 **Issue 创建权限（2026-09-14 起）**：**Issue 只能由 Owner 创建/派发**。队友如需新任务，请在本 Issue / PR 评论中提出（说明需求与理由），由 Owner 按模板建 Issue（目标 / 交付物 / DoD / 回报格式 / 边界）并打标签放行后，方可开工。
> ⚠️ **开工门禁（2026-09-14 起）**：Issue 必须带 `状态:已批准` 标签才能开工；`状态:待整改` 可直接改（无需重新申请）；**同一 PR 不得追加未讨论的新功能**（新功能先开 Issue）；PR 提出后等 Owner review 结论；交付后等验收，**不得自行关闭 Issue / 合并 PR**。例外：整改项、修阻塞（CI/环境/语法）、提问与讨论。


> 仓库**不设自动填充的 PR 模板**：PR 正文请自行撰写（体现你的思考），以下格式供参考，按需取用。
> 分支命名统一 `feature/<模块>-<简述>`（例：`feature/traditional-lines`、`feature/upload-case-mgr`）；禁止 `W2`、`test`、`temp` 这类随意命名。

### B.1 PR 正文建议结构

- 关联：`Refs #<编号>`（**不要用 `Closes`**——PR 合并会自动关闭 Issue，绕过验收；Issue 由 Owner 统一关闭）
- 本版内容（`v_ — YYYY-MM-DD`）
- 本次修正（基于 `<reviewer>` 对 `<commit>` 的意见）——迭代 PR 必填；首次提交可写「首次提交」
- 变更清单（表格），状态分级严格：
  - ② 完成并自测（附验证命令与结果）
  - ① 已实现、待依赖（注明依赖 Issue / PR）
  - ③ 未开始（仅记录）
  - 真实缺口（双方均未提供）：单独列出
- 验证结果：完整命令 → 结果（例：`python -m pytest tests/ -q` → `25 passed`）
- 状态：`Draft（不合并，待 review）` / `Ready for review`；未修改声明（冻结流程 / 契约 / 他人模块）
- 完成回报：分支名 + PR 链接 + HEAD + 测试结果 + CI 结果 + 文件 checksum
  - **checksum 口径**：用**仓库内字节**（LF 行尾）计算。Windows 工作区默认 CRLF，同一文件算出的值会不同；
    若用本地文件计算，请注明「Windows 工作区 CRLF 口径」，不要与仓库值混用

### B.2 复审意见格式（复审人发在 PR 评论）

```
# PR #<n> 复审意见 — <复审人>（<角色>）

> 审查对象：<分支 / commit / 主要文件>
> 审查结论：发现 N 项阻塞 + M 项建议，暂不合并
> 日期：YYYY-MM-DD

@<作者>
<总体判断：哪部分已通过；哪类问题必须处理；是否可合并>

## 阻塞项（N）
### BLOCK-01｜<一句话概括>
- 文件：
- 依据：<契约条款 / Issue 要求 / 行号>
- 问题：<具体，附证据>
- 要求：<怎么改 + 验收标准>
- 判定：阻塞合并

## 建议项（M，不阻塞）
### SUG-01｜<一句话概括>
- 文件：
- 问题：
- 要求：
- 判定：不阻塞
```

### B.3 整改反馈格式（作者发在 PR 评论）

```
@<复审人> 已按复审意见完成整改（N 阻塞 + M 建议），请复检。

## 整改明细
BLOCK-01｜<对应复审编号>
- 改动：<文件 + 具体改动>
- 验证：<命令 → 结果>

## 验证结果
<完整命令>
结果：<…>

## 当前状态
HEAD：<sha>　CI：<结论>　未修改：<声明>
```

### B.4 约定

- 编号一一对应：复审用 `BLOCK-n` / `SUG-n`，整改按同一编号逐条回填
- 结论先行；每条必须含「文件 / 问题 / 要求 / 是否阻塞」
- 验证结果一律写「命令 → 结果」，不写「应该没问题」
- 评审不代替整改：复审人只提要求与验收标准，修改由作者完成


---

## 附录 C · 代码评审检查项（预审用，2026-09-11）

> 来自近期四轮代码评审的实际问题归纳；预审人（Owner / AI）与作者自查均按此表核对。

1. **断言可证伪**：任何测试断言都必须能被某个错误实现弄红。恒真断言视为假测试
   （例：值已 clip 到 [0,1] 后再断言其落在 [0,1]；应改断真实约束，如权重和 = 1）。
2. **自证要求**：修正"假测试"类改动时，须给出反证——故意改错实现，测试必须失败。
3. **禁止静默失败**：异常必须记录并透传 `status` / `message`（契约 §7.2），不得静默返回默认值
   （例：线索失败返回零图却不标记 → 分数被静默稀释）。
4. **契约一致性**：不得自创口径（聚合公式、判据、权重），须引用契约章节；确需偏离先提 Issue 由 Owner 裁定。
5. **证据完备**：数值结论必须附「命令 → 结果」+ 原始产物（截图 / 输出文件）；不得只有转述分数。
6. **对照设计**：实验须控制变量——比较组与对照组的**格式 / 压缩历史 / 尺寸**等前提应一致，
   否则结论不成立（例：JPEG 篡改图 vs PNG 干净图测 ELA）。
7. **无过期文案**：docstring / message 不得残留「骨架版」「待接入」等已过时描述
   （会出现在界面与报告里）。
8. **同步双写**：文档 / 契约更新必须本地源稿 ↔ 仓库双写，改前先拉最新版。


### C.2 协作流程检查项（高发易错 · 2026-09-12 补）

> 来源：本项目实际发生的问题（每一条都有对应案例）。Owner 巡检与预审时逐项扫。

1. **不使用 fork**：协作者直接在主仓建分支。案例：fork 的 main 落后主仓 20 个提交（同步滞后）
2. **动手前对齐基线**：`git fetch origin && git merge origin/main`。判据：PR 的 `mergeable` 非 clean 或 `behind > 0` → 先对齐再谈其他
3. **不推本地实验代码**：本地试手的原型目录 / 实验接口不得混进 PR；提交前逐文件确认（禁止 `git add .`）
4. **不误改他人文件**：禁止全局替换 / 批量改。案例：把全仓 `app.py` 替换为 `W1app.py`，导致测试文档与探测脚本失效
5. **分支命名**：`feature/<模块>-<简述>`。禁 `W2` / `your-change` / `feat-xxx` 这类随意名
6. **PR 方向**：base = `main`，head = 自己的分支；反向（main → 自己的分支）等于没提交成果
7. **不自行关闭 / 合并**：Issue 由 Owner 关闭、PR 由 Owner 合并；PR 正文关联用 `Refs #n`，不用 `Closes #n`
8. **Draft 用法**：Draft 用于早期评审，可正常跑 CI；**待合并前必须转 Ready**（Draft 无法合并）
9. **不做无讨论的功能扩张**：新增功能先开 Issue 讨论；不在任务 PR 里夹带（案例：任务 PR 中夹带 AI 接口）
10. **不提交环境物与敏感数据**：`.idea/`、`venv/`、`uploads/`、`outputs/`、密钥、隐私素材

### C.3 评审问题的处置分级（2026-09-15 补）

> 预审发现问题后先定级，再决定「谁改、要不要返工」。两个方向都要防：
> 把小事退回去返工（浪费往返），或把实质问题当小事放过（验收放水）。

**两个判定维度**

| 问题性质 | 属于队友的产出（代码 / 测试 / 数据） | 属于 Owner 的领地（契约 / 文档 / CI / handbook / decisions） |
|---|---|---|
| **影响正确性 / 验收** | **B · 返工** | **A · Owner 出手** |
| **不影响正确性** | **C · 仅提示** | **A · Owner 顺手改** |

**三档定义**

- **A · Owner 出手**：契约 / 文档 / CI / 仓库配置；纯措辞格式（错别字、称谓、失效链接）；验证性补充（如 checksum）。
  判据：**改动不改变队友产出的语义**。Owner 侧改动走 PR（分支 `fix/owner-<简述>`），不直推 `main`。
- **B · 打回返工**：断言无效 / 逻辑错误 / 数据与结论不符 / 契约不一致；**DoD 明确要求项缺失**（不因「只差一点」放水）。
  判据：**只有作者能改，改了才算他的交付**。对应 B.2 复审格式的**阻塞项（BLOCK）**。
- **C · 仅提示**：不影响本次验收的改进（命名、注释、冗余 import / 参数）；超出本次范围的发现。
  判据：**提出来是为下次注意，本次直接放行**。对应 B.2 复审格式的**建议项（SUG）**。

**实操约定**

1. **一次列全**：决定返工就把阻塞项一次写完，不挤牙膏
2. **建议项须写明「不阻塞」**，避免作者误以为要改
3. **返工可并入下一批**：作者若还有后续任务，整改并入下次提交即可，不必为一个小改动单独开一轮
4. **CI 绿 ≠ 验收通过**：CI 只证明「测试通过」，不证明「测试有效」
   （案例：PR #31 新增用例在测试内重写一遍归一化再断言和为 1——数学恒等式，CI 绿但无鉴别力）
5. **结论必须附证据**：写「命令 → 结果」，不写「应该没问题」
