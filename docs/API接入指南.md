# VeriLens 明鉴 · API 接入指南（内测）

> 适用版本：2027-01 内测版（单一部署；内测 API 密钥与按月计量，不产生费用）。
> 本指南与页面 `/developers` 同源同文：页面写的 22 条接口、限额与口径，这里逐条展开。
> 页面地址：`/developers`（站点根路径即工作台，`/api` 会 302 到本页）。

**一句话**：把一张图片交给 `POST /api/analyze`，拿回可疑度、风险档、可疑区域与证据解读；
结论是**技术线索**，不是结论，也不是司法鉴定意见。

---

## 1. 适用范围与阶段

| 项 | 现状 |
|---|---|
| 阶段 | 内测。页面口令由维护者发放，内测 API 密钥可在控制台 `/console` 自助签发；没有注册页、没有在线支付 |
| 部署 | 单一部署；未提供容器镜像，Windows 本地运行为主。另有内测 API 密钥 + 按密钥的月度计量（只计量，不收费） |
| 输入 | **单张图片**（`.png` `.jpg` `.jpeg` `.bmp` `.webp`）；无批量、无异步、无回调、无视频与音频，PDF 不能直接送检 |
| 输出 | 0–100 可疑度与风险档、可疑区域（框／掩膜／热力图）、手法说明与判定依据、证据解读；可另存 PDF 报告 |
| 不提供 | 多租户隔离与账号体系、QPS 限流与并发承诺、跨域响应头、版本前缀与 SDK／回调、数据删除接口 |
| 口径 | 不承诺可用性、并发与响应时间；不承诺任何单一检出率 |

推理耗时（实测，非承诺）：**冷启动 20–25 秒**（首次加载权重），之后单张 **3–4 秒**。

---

## 2. 认证

### 2.1 HTTP Basic 口令（页面与接口）

- 页面与接口沿用 **HTTP Basic**。服务端环境变量 `VERILENS_AUTH=用户名:口令`。
- 口令由维护者设置后单独告知（与发放演示口令同一渠道）。本仓库不含任何口令。
- 未配置 `VERILENS_AUTH` 的环境**完全不鉴权**，只应在本机或可信内网使用。
- 401 响应带 `WWW-Authenticate: Basic realm="VeriLens"`，正文一句话：「需要口令才能访问。」
- 当前不下发任何跨域响应头：**浏览器端直连不可用**，请同源调用或改用服务端（Node / Python / 后端）调用。

```bash
# 用户名与口令都是占位符，请换成维护者发给你的那一对
curl "__BASE__/api/health" -u 用户名:口令
```

### 2.2 内测 API 密钥（调用 `/api/*`、`/media/*`）

- 请求头放 `X-API-Key: vlk_…`（明文只在创建成功时显示一次，服务端只存哈希）。
- 在控制台 `/console` 自助创建与撤销：选一个套餐 → 复制明文 → 调用。内测阶段不产生费用。
- 带了**有效**密钥调 `/api/*`、`/media/*` 时**不必再带 Basic**；两个都带时按密钥裁决并计入该密钥。
- **管理接口 `/api/console/*` 不接受密钥**：只要请求带 `X-API-Key` 访问管理接口，一律 `403`。
- 密钥无效或已撤销 → `401` + 中文 JSON（`{"success": false, "message": "密钥无效。"}` / `"密钥已撤销，请到控制台重新创建。"`），**不带** `WWW-Authenticate`（与口令类 401 的区别就在这里）。
- 该密钥本月额度用尽 → `429` + 中文 `message`（含套餐名、额度、已用、账期），不扣次、不改已用数。
- 页面路由（`/`、`/workbench`、`/developers`、`/console`）仍归口令门禁，密钥不打开页面。

---

## 3. 快速开始

先确认服务在线，再送一张你自己的图（不要用样例图，用你每天真正会收到的那种）。

### 3.1 curl

```bash
# 1) 健康检查：确认服务在线并拿到接口清单
#    也可把 -u 用户名:口令 换成 -H "X-API-Key: <密钥>"
curl "__BASE__/api/health" -u 用户名:口令

# 2) 送检一张图（multipart，字段名必须是 file）
curl -X POST "__BASE__/api/analyze" -u 用户名:口令 \
  -F "file=@./截图.png" -F "case_id=demo" -F "kernel=auto"
```

### 3.2 Python（仅需 `pip install requests`）

```python
import requests  # 仅依赖 requests

BASE = "__BASE__"
AUTH = ("用户名", "口令")          # HTTP Basic，口令由维护者发放
# 也可不用 Basic：headers={"X-API-Key": "<密钥>"}（内测密钥在 /console 创建）

with open("截图.png", "rb") as fp:
    r = requests.post(
        BASE + "/api/analyze",
        auth=AUTH,
        files={"file": ("截图.png", fp, "image/png")},
        data={"case_id": "demo", "kernel": "auto"},
        timeout=120,               # 单图同步分析；深度通道可能较慢
    )

body = r.json()                    # 4xx 时同样返回 JSON，看 body["message"]
if not body["success"]:
    raise SystemExit(body["message"])
final = body["data"]["final"]
print(final["score"], final["risk_level"], final["conclusion"])
```

### 3.3 Node（Node 18+ 内置 fetch / FormData / Blob）

```js
// 浏览器端直连需要 CORS —— 当前版本未下发跨域头，请用 Node / 服务端调用
import { readFile } from "node:fs/promises";

const BASE = "__BASE__";
const auth = "Basic " + Buffer.from("用户名:口令").toString("base64");
// 也可把上面的 Authorization 换成 {"X-API-Key": process.env.VERILENS_API_KEY}

const form = new FormData();
form.append("file", new Blob([await readFile("截图.png")], { type: "image/png" }), "截图.png");
form.append("case_id", "demo");

const res = await fetch(BASE + "/api/analyze", { method: "POST", headers: { Authorization: auth }, body: form });
const body = await res.json();
if (!body.success) throw new Error(body.message);   // 中文原因
console.log(body.data.final.score, body.data.final.risk_level, body.data.final.conclusion);
```

> 上面的 `__BASE__` 请替换成部署地址（页面会把该占位符自动注入为当前站点）。

---

## 4. 通用约定

| 项 | 约定 |
|---|---|
| 成功信封 | `{"success": true, "data": {...}}` |
| 失败信封 | `{"success": false, "message": "中文原因"}`（**没有** `code` 字段） |
| 503 | 深度与传统两路都没出结果：`{"success": false, "message": ..., "data": {...}}`，仍带 `data` |
| 路径前缀 | **没有版本前缀**（不存在 `/v1` 这类写法）；接口路径即 `/api/...` |
| 时间 | 服务器本地时间字符串 `2026-12-08 19:46:42`，**不带时区**，不是 ISO 8601 |
| 编码 | UTF-8；JSON 一律 `application/json` |
| `case_id` | 只保留字母、数字、`_`、`-`，≤64 字符；非法或为空时回退为 `default` |
| `filename` | 只接受**裸文件名**（不接受路径）；`/api/analyze` 的 JSON 模式会校验 |
| 格式白名单 | `.png` `.jpg` `.jpeg` `.bmp` `.webp` |
| 落盘 | 本地文件系统：`uploads/<case_id>/`（含 `case.json`）、`outputs/`、审计 JSONL、待复核队列 JSON。**没有数据库、没有对象存储** |
| 缓存目录 | `/api/cache` 返回的 `cache_dir` 为**脱敏后的相对路径**（形如 `outputs/cache`），不含部署绝对路径 |
| 4xx/404 语义 | `/api/*` 的 404 返回 JSON `{"success": false, "message": "接口不存在：<path>"}`；`/media/*` 不存在按 HTTP 404 |

---

## 5. 限额

| 项 | 值 | 说明 |
|---|---|---|
| 单张图片 | **20MB** | 超过按类型/大小不合返回 400 |
| 单次请求体 | **24MB** | 超过返回 **413** + 中文 JSON（`单次请求不超过 24MB；图片本身不超过 20MB`） |
| 像素上限 | **4000×4000** | 超限消息由图片尺寸检查给出 |
| 审计条数 | `GET /api/audit?limit=` 取 **1..200**（默认 50，非法值回默认） | |
| 并发 / 限流 | **无**（没有限流中间件） | 请自行串行调用，不要打并发 |
| 月度额度（按密钥） | 内测邀请 500 / 按量演示护栏 1,000 / 团队版 5,000（超出放行至 10,000）/ 业务版 30,000（超出放行至 60,000） | 自然月（服务器本地时间）重置；用尽 `429`；未带密钥的调用不占额度 |

---

## 6. 接口总表（22 条：20 条 `/api/*` + 2 条 `/media/*`）

> 页面 `/developers` 的 `data-path` 与 `GET /api/health` 的 `api[]` 与本表三方一致。
> 另有一条真实路由 `GET /api/report/download?report_id=`（查询串写法），与路径写法同一实现，
> 不单列为 23 条；`GET /report` 是报告页面，不是接口。

### 6.1 分析与识别

| 方法 | 路径 | 入参 | 返回 | 常见错误 |
|---|---|---|---|---|
| POST | `/api/analyze` | multipart：`file`（必填）+ `case_id?` `kernel?` `params?`；或 JSON：`case_id` + `filename` + `kernel?` `params?` | `data`：`image` / `kernel` / `kernel_used` / `interpretation` / `notices` / `final` / `traditional` / `deep` | 400 缺参或 `params` 非对象；404 案例或文件不存在；413 请求体过大；503 两路皆失败（仍带 `data`） |
| POST | `/api/guess_domain` | multipart：`file` | `available` / `domain` / `kernel` / `name` / `confidence` / `confidence_text` / `probs` / `note`；分类器未就绪也 200（`available=false`） | 400 空文件或超 20MB |
| GET | `/api/kernels` | 无 | `kernels[]`：`provider` / `label` / `available` / `scope_note` / `note` / `selectable` / `accepts_params` | — |

### 6.2 存证与案例

| 方法 | 路径 | 入参 | 返回 | 常见错误 |
|---|---|---|---|---|
| POST | `/api/upload` | multipart：`file`（必填）+ `case_id?`（缺省 `default`） | `case_id` / `filename` / `sha256` / `size` 等存证信息 | 400 类型/大小不合；413；500 落盘异常 |
| POST | `/api/cases` | JSON 或表单：`case_id`（必填）+ `label?` | 201 + 案例信息 | 400 缺 `case_id` |
| GET | `/api/cases` | 无 | `cases[]`（含文件数） | — |
| GET | `/api/cases/<case_id>` | 路径参数 | `files[]`（含 `analysis` 摘要：`score` / `risk_level` / `kernel_used` / `status` 等） | 404 |
| GET | `/api/cases/<case_id>/same-source` | 路径参数 | 同源版本归组结果；**尺寸 + pHash + 像素差异率**三个条件同时满足才归组 | 404 |

### 6.3 鉴定报告

| 方法 | 路径 | 入参 | 返回 | 常见错误 |
|---|---|---|---|---|
| POST | `/api/report/generate` | JSON：`/api/analyze` 的 `data`（或裸 `final`）；带 `image` 才附原图，否则编号带 `noimg` 并在报告内标注降级 | 201：`report_id` / `download_url` / `filename` / `generated_at` / `sha256` / `size`；另有 `path`＝服务端相对路径（已脱敏，形如 `outputs/reports/<id>.pdf`）——**下载请用 `download_url`**，不要依赖 `path` | 400 空请求体；500 生成失败 |
| GET | `/api/report/download/<report_id>` | 路径参数；`?inline=1` 改为浏览器内联预览 | `application/pdf` 文件流（附件下载） | 400 缺编号；404 不存在（返回 JSON） |

### 6.4 待复核队列

| 方法 | 路径 | 入参 | 返回 | 常见错误 |
|---|---|---|---|---|
| GET | `/api/review/queue` | 无 | `items[]`（按更新时间倒序） | — |
| POST | `/api/review/queue` | JSON：`case_id` `filename` `risk_level`（必填）+ `score?` `conclusion?` `sha256?` `original_name?`；**仅风险档 中/高/严重 收录**，按 `case_id` + `sha256` 去重 | 新增 201 / 已存在则更新 200 | 400 非对象或缺必填 |
| POST | `/api/review/queue/sync` | JSON 同上（按最新一次结论同步队列，降档自动移除或标失效） | `action`：`added` / `updated` / `retired` / `stale` / `noop` | 400 |
| POST | `/api/review/queue/<item_id>/review` | JSON：`decision` `note?` `reviewer?`（维持／推翻／无法判断 + 理由 + 复核人） | 更新后的条目 | 400 / 404 |
| DELETE | `/api/review/queue/<item_id>` | 路径参数 | 200 / 404 | 404 |

### 6.5 运维与自检

| 方法 | 路径 | 入参 | 返回 | 常见错误 |
|---|---|---|---|---|
| GET | `/api/health` | 无 | `service` / `status` / `api[]`（对外接口清单，含本接口自身，不含控制台管理接口） | — |
| GET | `/api/status` | 无 | `version` / `checked_at` / `kernels[]` / `summary`（`overall` / `passed` / `warn` / `fail`）；另有 `checks[]` 逐项明细（`key` `label` `state` `level` `detail`），不逐条列 | — |
| GET | `/api/audit` | `?limit=`（默认 50，夹 1..200） | `items[]` / `count`；**只是操作记录，不是账单**（无汇总、无计费字段） | — |
| GET | `/api/cache` | 无 | `entries` / `bytes` / `latest_write`（另有 `cache_dir`，脱敏后的相对路径） | — |
| POST | `/api/cache/clear` | JSON `{"case_id": "..."}`（缺省清全部）；`case_id` 非字符串 400 | `scope` / `case_id` / `removed` / `freed_bytes`（另有 `cache_dir` 同上） | 400 / 404 无命中 |

> `/api/cache/clear` 只清结果缓存（`outputs/cache/*.json`），**不删**证据图与报告——删了会让旧报告失效。
> 清完再分析同一张图会走真推理（`final.source=live`）。

### 6.6 媒体取回

| 方法 | 路径 | 入参 | 返回 | 常见错误 |
|---|---|---|---|---|
| GET | `/media/uploads/<case_id>/<filename>` | 路径参数 | 送检原图 | 400 非法文件名；404 |
| GET | `/media/artifacts/<kind>/<filename>` | `kind` = `masks` / `heatmaps` | 分析产物图 | 400；404 |

---

## 7. 错误码与中文 message 对照

| 状态码 | 触发场景 | 正文形态 |
|---|---|---|
| 200 | 成功 | `{"success": true, "data": ...}` |
| 201 | 已创建（案例、报告） | `{"success": true, "data": ...}` |
| 400 | 缺文件 / 类型或大小不合 / `case_id` 非法 / `params` 非对象 / 缺 `case_id` | `{"success": false, "message": "…"}` |
| 401 | 未带口令或口令不符 | 正文一句话「需要口令才能访问。」+ `WWW-Authenticate` |
| 401 | API 密钥无效（`{"success": false, "message": "密钥无效。"}`）或已撤销（`"密钥已撤销，请到控制台重新创建。"`） | 中文 JSON，**不带** `WWW-Authenticate` |
| 403 | 用 API 密钥访问控制台管理接口 | `{"success": false, "message": "密钥不能用于管理接口；请在控制台用页面口令操作。"}` |
| 429 | 该密钥本月分析额度已用尽 | `{"success": false, "message": "本月分析额度已用尽：{套餐} 月度额度 N 次，已用 N 次。账期 YYYY-MM，下月 1 日（服务器本地时间）自动重置。"}` |
| 404 | 路径不存在，或案例 / 文件 / 报告 / 队列条目不存在 | `/api/*`：`{"success": false, "message": "接口不存在：/api/xxx"}` |
| 413 | 单次请求体超过 24MB | `{"success": false, "message": "上传内容过大（单次请求不超过 24MB；图片本身不超过 20MB）"}` |
| 500 | 服务内部异常（落盘、生成失败等） | `{"success": false, "message": "…"}` |
| 503 | `/api/analyze` 深度与传统两路都没出结果 | `{"success": false, "message": "…", "data": {...}}` |

> 建议：任何非 2xx 都先看 `message`（中文原因，可直接给业务方看），不要依赖没写的错误码枚举。

---

## 8. 判读参数 `params`

`kernel` 的对外可选值：`auto`（缺省，由系统建议）/ `ui_unet` / `doc_unet` / `traditional` / `daily_image`；
传了不认识的 `kernel` 时 `400` 的 `message` 只会列这 5 个。`GET /api/kernels` 另外返回 3 条内部通道
（`selectable=false`），不对外选用。

判读参数 4 项，走 `/api/analyze` 的 JSON `params` 对象或 multipart 的字符串化 JSON：

| 参数 | 区间 | 含义 | 越界/非法处理 |
|---|---|---|---|
| `w_deep` | [0.5, 1.0] | 深度通道在融合中的权重 | 越界取边界；非数字丢弃回默认 |
| `conflict_deep_max` | [5, 30] | 判「深度过低」的阈值 | 同上 |
| `conflict_trad_min` | [30, 70] | 判「传统过高」的阈值 | 同上 |
| `deep_timeout` | [10, 120]（秒） | 深度通道超时 | 同上 |

**留痕三处**：`final.params_used` / `final.params_nondefault`；`case.json`（`params_used`、
`params_nondefault`、`analyzed_at`）；审计 detail 里只有布尔 `params_nondefault`（不含具体值）。

**报告侧**：PDF 报告只在参数**偏离默认**时才出现「判读参数」行；默认参数下不出现该行。
`accepts_params` 为 `false` 的内核（例如自然照片）不吃判读参数。

---

## 9. 结果字段速查

`POST /api/analyze` 的 `data`：

| 字段 | 说明 |
|---|---|
| `image` | 存证元数据：`case_id` / `filename` / `original_name` / `sha256` / `size` / `width` / `height` |
| `kernel` / `kernel_used` | 请求时选择的内核 / 实际执行的内核 |
| `interpretation` | `domain_match` / `kernel_maturity` / `selection_source` / `status`（另有域识别结果） |
| `notices[]` | 状态提示：`kind` / `label` / `message` / `level` |
| `final` | 融合结论，见下表 |
| `traditional` / `deep` | 两条通道各自的原始输出（分通道原始分即在这里） |

`final` 常用字段：

| 分组 | 字段 |
|---|---|
| 结论与档位 | `score`（0–100，失败为 null）/ `status`（ok / degraded / failed）/ `risk_level`（低 / 轻度 / 中 / 高 / 严重 / 未知）/ `risk_text` / `conclusion` / `advice` |
| 定位与解读 | `final_channel`（deep / fused / traditional）/ `mode`（deep / traditional_fallback / none）/ `evidence_conflict` / `source`（live / cached / fallback）/ `type` / `localization`（`source` `boxes` `boxes_from` `mask_path` `heatmap_path` `overlay_path` `basis`）/ `reading` |
| 过程与留痕 | `detail` / `params_used` / `params_nondefault` / `deep_attempted` / `method_note` |

`final.reading` = `{available, usability, headline, next_step, limits[], basis[], tech{}}`。

**`usability` 只有三档**（页面与报告同一套中文）：

| 枚举 | 中文 | 含义 |
|---|---|---|
| `usable` | 可用 · 仅供辅助筛查 | 结论可作为线索使用，仍需按流程复核 |
| `limited` | 受限 · 需人工复核 | 有信息但不足以单独判断 |
| `unusable` | 不可用 | 本次结果不能据此判断 |

未知取值一律按「受限 · 需人工复核」兜底。

**内核清单**（`GET /api/kernels`）返回 7 条，其中 `selectable=true` 的 4 条可选：

| provider | label | 适用 / 不适用 | 状态 |
|---|---|---|---|
| `ui_unet` | 手机截图 | 适用：转账 / 订单 / 账单 / 聊天记录类手机截图；不适用：拍摄件、扫描件、自然照片 | 主力内核 |
| `traditional` | 拼接与合成 | 适用：拼接类篡改（不同来源图块压缩历史不一致）；不适用：UI 截图、同图复制（copy-move） | 可用；截图域承担主要判别 |
| `doc_unet` | 文档与票据 | 适用：手机拍摄的文档 / 收据；不适用：UI 截图 | 实验性，不对外售卖，只接评测合作 |
| `daily_image` | 自然照片 | 适用：自然拍摄照片的局部篡改；不适用：UI 截图、手机拍摄的文档 / 票据、同图复制 | 能力包；实测波动，需专项评估 |

其余 3 条为内部通道（`selectable=false`），不对外选用。

---

## 10. 当前未提供（不要按「应该有」来设计集成）

- 多租户隔离、账号体系、成员权限（只有一份内测密钥表；密钥可在控制台 `/console` 自助签发与撤销）
- 限流与并发承诺（没有限流中间件，也没有 QPS / 并发数）
- 跨域响应头（浏览器端请同源或改用服务端调用）
- 版本前缀与 SDK／回调（没有 `/v1`、没有 SDK、没有 Webhook）
- 批量接口、异步任务与轮询（一次请求一张图，同步返回）
- 数据删除 / 保留策略接口（存证只增不减；`POST /api/cache/clear` 只清结果缓存）
- 正式账单、发票、在线支付（控制台只提供内测密钥与月度计量，不收费）
- 整图 AI 生成鉴别不计入用户入口（以 `GET /api/kernels` 的实际返回为准）

另有若干实测口径（详见页面 `#limits` 与 `README.md`）：训练分布内 94%（历史数据，当前权重下
不可复跑）、跨设备 holdout 19%、真实手工改图 11/12（n=12，不外推）。引用时请连同适用域与
样本量一起引用，不要单说一个数字。

---

## 11. 口径与版本

- 当前**没有**版本前缀，也没有版本协商；以本文件的日期为准。
- 页面 `/developers` 上的价格、套餐与同行对照均为**示意**，未含税、未含折扣，最终以商务报价为准，
  不构成收益承诺。
- 计量口径（真实规则）：一次成功的分析（带有效密钥的 `POST /api/analyze` 返回 200）计 1 次；失败、
  4xx 与 5xx（含 `final.status=failed` 的 503）不计；缓存命中（`final.source=cached`）不计次；
  未带密钥的调用不计；其它接口不计。按密钥累计，自然月（服务器本地时间）重置；内测阶段只计量，
  不扣款、不出账，对账以商务确认为准。

---

## 12. 免责

- 结论是**技术线索**，不构成法律意见，不能替代司法鉴定；PDF 报告不具司法鉴定文书效力。
- 送检文件与报告会在服务端落盘存证（原文件 + SHA-256 + 报告），**不是**「用完即删」；
  保留与删除策略以正式条款为准。请勿上传你不希望被留存的内容。
- 内测阶段单一部署：可能随时停机维护，不承诺可用性、并发与响应时间。

---

## 13. 控制台与密钥（内测）

| 项 | 说明 |
|---|---|
| 控制台 | `GET /console`（内测）：创建 / 撤销 / 删除密钥、看本月计次与预估费用（示意）。与工作台、`/developers` 同一套口令门禁 |
| 明文格式 | `vlk_` + 32 位小写十六进制（16 字节随机）；只显示一次，页面与列表里只剩前缀 `vlk_xxxx…`（前 8 位） |
| 存储 | `uploads/_api_keys.json`（本机文件，单文件 JSON，双层锁 + 原子写）。只存 SHA-256 哈希 + 前缀；不存明文、不存可逆密文；明文与哈希都不进日志、不进 `/api/audit` |
| 撤销 | 立即生效、不可恢复；撤销后下一次调用返回 `401`（`密钥已撤销，请到控制台重新创建。`）；记录与历史用量**先保留**在列表与概览里，之后可按下表的「删除」整条移除 |
| 删除 | 只有**已撤销**的记录可以删（启用中的密钥需先撤销）：`DELETE /api/console/keys/<key_id>`。启用中 → `409`（`只有已撤销的密钥才能删除；请先撤销再删除。`）；不存在 / 已被删除（重复删除同理）→ `404`（`密钥不存在（可能已被删除）。`）；存储损坏 → `503`（原文件不动）；写失败 → `500`；成功 → `200` `{"success": true, "data": {"deleted": "<key_id>"}}`。删除会把该条记录从 `uploads/_api_keys.json` 整条移除，它的当月用量与预估费用也不再计入概览合计（`total_keys` / `revoked_keys` / `total_used` / `total_est_cost` 同步减少）；**不可恢复** |
| 限制 | 启用中最多 10 把；启用中不可同名（已撤销的名字可复用）；名称 1–32 字符；用途 ≤60 字符；内测不支持改套餐（换档 = 撤销后按新套餐重建） |
| 版式 | 内测邀请 ¥0 / 500 次；按量付费 ¥0 月费、演示护栏 1,000 次（无含内次数，¥0.50/次 示意）；团队版 ¥1,500 / 5,000 次（超出 ¥0.35/次 示意，内测期放行至 10,000）；业务版 ¥6,000 / 30,000 次（超出 ¥0.25/次 示意，内测期放行至 60,000）。私有化不参与自助签发 |
| 计量 | 见 §11；额度用尽 `429`，本次不计次。账期按服务器本地时间自然月，跨月自动归零、不结转 |
| 管理接口 | `/api/console/keys`（GET/POST）、`/api/console/keys/<key_id>/revoke`（POST）、`/api/console/keys/<key_id>`（DELETE，删除已撤销记录）。**不列入** §6 的 22 条，也不进 `/api/health` 的 `api[]`；只认页面口令，带 `X-API-Key` 一律 403（DELETE 也是）；响应 `Cache-Control: no-store` |
| `VERILENS_KEY_PEPPER` | 可选环境变量：给哈希加一段胡椒。**改动或移除它会让已签发的密钥全部失效**（不做双哈希兼容），改动前请先撤销旧密钥 |
| 部署提示 | 不设 `VERILENS_AUTH` 时控制台与管理接口不做校验（与既有行为一致），仅限本机或可信内网 |
