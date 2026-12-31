# VeriLens 明鉴 · API 接入指南（内测）

> 适用版本：2026-12 内测版（单一部署、单一口令、无配额与计费）。
> 本指南与页面 `/developers` 同源同文：页面写的 22 条接口、限额与口径，这里逐条展开。
> 页面地址：`/developers`（站点根路径即工作台，`/api` 会 302 到本页）。

**一句话**：把一张图片交给 `POST /api/analyze`，拿回可疑度、风险档、可疑区域与证据解读；
结论是**技术线索**，不是结论，也不是司法鉴定意见。

---

## 1. 适用范围与阶段

| 项 | 现状 |
|---|---|
| 阶段 | 内测。口令由维护者单人发放，名额有限；没有注册页、没有控制台、没有在线支付 |
| 部署 | 单一部署、单一口令；未提供容器镜像，Windows 本地运行为主 |
| 输入 | **单张图片**（`.png` `.jpg` `.jpeg` `.bmp` `.webp`）；无批量、无异步、无回调、无视频与音频，PDF 不能直接送检 |
| 输出 | 0–100 可疑度与风险档、可疑区域（框／掩膜／热力图）、手法说明与判定依据、证据解读；可另存 PDF 报告 |
| 不提供 | 多租户密钥与配额、限流与并发承诺、跨域响应头、版本前缀与 SDK／回调、数据删除接口 |
| 口径 | 不承诺可用性、并发与响应时间；不承诺任何单一检出率 |

推理耗时（实测，非承诺）：**冷启动 20–25 秒**（首次加载权重），之后单张 **3–4 秒**。

---

## 2. 认证

- 只有一个机制：**HTTP Basic**。服务端环境变量 `VERILENS_AUTH=用户名:口令`。
- 口令由维护者设置后单独告知（与发放演示口令同一渠道）。本仓库不含任何口令。
- 未配置 `VERILENS_AUTH` 的环境**完全不鉴权**，只应在本机或可信内网使用。
- 401 响应带 `WWW-Authenticate: Basic realm="VeriLens"`，正文一句话：「需要口令才能访问。」
- 当前不下发任何跨域响应头：**浏览器端直连不可用**，请同源调用或改用服务端（Node / Python / 后端）调用。

```bash
# 用户名与口令都是占位符，请换成维护者发给你的那一对
curl "__BASE__/api/health" -u 用户名:口令
```

---

## 3. 快速开始

先确认服务在线，再送一张你自己的图（不要用样例图，用你每天真正会收到的那种）。

### 3.1 curl

```bash
# 1) 健康检查：确认服务在线并拿到接口清单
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
| 并发 / 限流 | **无**（没有限流中间件，也没有配额） | 请自行串行调用，不要打并发 |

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
| GET | `/api/health` | 无 | `service` / `status` / `api[]`（本服务当前的路由清单，含本接口自身） | — |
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

- 多租户密钥与配额（只有一对 HTTP Basic 口令；没有密钥轮换）
- 限流与并发承诺（没有限流中间件，也没有 QPS / 并发数）
- 跨域响应头（浏览器端请同源或改用服务端调用）
- 版本前缀与 SDK／回调（没有 `/v1`、没有 SDK、没有 Webhook）
- 批量接口、异步任务与轮询（一次请求一张图，同步返回）
- 数据删除 / 保留策略接口（存证只增不减；`POST /api/cache/clear` 只清结果缓存）
- 控制台、用量账单、发票、在线支付
- 整图 AI 生成鉴别不计入用户入口（以 `GET /api/kernels` 的实际返回为准）

另有若干实测口径（详见页面 `#limits` 与 `README.md`）：训练分布内 94%（历史数据，当前权重下
不可复跑）、跨设备 holdout 19%、真实手工改图 11/12（n=12，不外推）。引用时请连同适用域与
样本量一起引用，不要单说一个数字。

---

## 11. 口径与版本

- 当前**没有**版本前缀，也没有版本协商；以本文件的日期为准。
- 页面 `/developers` 上的价格、套餐与同行对照均为**示意**，未含税、未含折扣，最终以商务报价为准，
  不构成收益承诺。
- 计费口径（示意）：一次成功返回结论的 `POST /api/analyze` 记 1 次；`final.status=failed` 的 503 不计；
  缓存命中（`final.source=cached`）示意不计。对账以商务台账为准。

---

## 12. 免责

- 结论是**技术线索**，不构成法律意见，不能替代司法鉴定；PDF 报告不具司法鉴定文书效力。
- 送检文件与报告会在服务端落盘存证（原文件 + SHA-256 + 报告），**不是**「用完即删」；
  保留与删除策略以正式条款为准。请勿上传你不希望被留存的内容。
- 内测阶段单一部署：可能随时停机维护，不承诺可用性、并发与响应时间。
