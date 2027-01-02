# -*- coding: utf-8 -*-
"""`/batch`（批量送检）页面契约测试。

守六件事：
1. **自包含**：无外域资源、无站外链接、无框架字样、无 CDN / 字体、无 `<form>`、无内联脚本；
2. **体积与版本**：三件套不超预算、`batch.css?v=` == `batch.js?v=` == `20270102b`、
   `revamp.css?v=20270102c` 与 `revamp.js?v=20261231c` 在位、脚本 `defer`；
3. **结构**：六个区块 id 齐全且 id 唯一、钩子 id 全在、FAQ 恰 8 条且默认全收起、
   结果表 8 列 `c1..c8` + `caption` + `scope="col"`、无障碍角色齐；
4. **文案逐字**：PRD §5.1 的状态/错误句 + §4.3 的成稿句（HTML 可见文本或 JS 源码出现均算）；
5. **口径**：禁用词 0 命中、内部通道名 0 命中、不宣称自己是第 N 条接口；
6. **JS / CSS 纪律**：不拼 HTML 字符串、不落浏览器存储、不弹系统对话框、ES5、
   无阈值/费率常量；CSS 有移动端卡片规则与 `:focus-visible`、无 `outline:none` / 导入指令。

实现是「读文件 + 字符串/正则断言」，无浏览器依赖；路由用 `create_app().test_client()`。
"""
from __future__ import annotations

import html as html_lib
import re
from pathlib import Path

import pytest

from app.app import create_app

ROOT = Path(__file__).resolve().parents[1]
REVAMP = ROOT / "app" / "static" / "revamp"
PAGE = REVAMP / "batch.html"
CSS = REVAMP / "batch.css"
JS = REVAMP / "batch.js"
INDEX = REVAMP / "index.html"
COVER = REVAMP / "cover.html"
REPORT = REVAMP / "report.html"
REVAMP_CSS = REVAMP / "revamp.css"

# 体积预算（架构 §6.4）
HTML_BUDGET = 46 * 1024
CSS_BUDGET = 26 * 1024
JS_BUDGET = 40 * 1024

# 禁用词（架构 §6.5）
FORBIDDEN = (
    "SLA", "99.9", "100%", "实时", "秒级", "毫秒级", "不限量", "全自动", "零误报",
    "并发加速", "并行处理", "多线程推理", "提速", "更快", "秒出", "一次跑完",
    "立即购买", "免费试用", "即时", "自动判定", "自动认定",
    "断点续传", "自动重试", "整批总分", "平均分", "综合可疑度", "合并报告",
    "ZIP", "批量 API", "WorkBuddy",
)
# 内部 / 未开放通道名（页面与 JS 都不许出现）
INTERNAL_NAMES = ("dfst", "open_vmunet", "ai_generated")

# PRD §5.1 的 22 句 + §4.3 的成稿句（`{}` 是运行时填值的占位符，JS 模板里就是这个形态）
COPY_STRINGS = (
    # 首屏（2027-01-02：只留一句话副标题，长解释段已删）
    "批量送检 · 逐张出结果",
    "一次选多张，逐张给出同样的结论",
    "每批最多 10 张，逐张分析，结果与单张送检一致。",
    # 选择区
    "点击选择图片，或把多张图片拖到这里",
    "PNG / JPG / JPEG / BMP / WEBP · 每批最多 10 张 · 单张 ≤ 20MB · 整批合计 ≤ 24MB",
    "还没有选择图片（最多 10 张，整批合计不超过 24MB）。",
    "自动（按图像类型逐张选，不可用时回落默认）",
    "整批使用同一检测模式；选「自动」时按图像类型逐张选择。",
    "每张都走与单张相同的分析编排、同一套默认参数；选「自动」时也按图像类型逐张选检测模式（与工作台选图后预选模式同一口径）。",
    "关掉页面不会中断，回来打开本页即可继续。",
    "中风险及以上自动加入待复核。",
    # 页面状态 / 错误句（§5.1）
    "请先选择至少 1 张图片。",
    "每批最多 10 张，超出的 {k} 张已忽略。",
    "已忽略 {name}：超过单张 20MB 上限。",
    "已忽略 {name}：不支持的文件类型（仅支持 PNG / JPG / JPEG / BMP / WEBP）。",
    "整批合计 {size}MB，超过单次上传 24MB 上限；请减少张数，或压缩后再送检。",
    "已选 {n} / 10 张 · 合计 {size}MB（整批上限 24MB）",
    "提交中…",
    "已开始送检：共 {n} 张",
    "提交失败：{reason}。没有创建批次，请调整后重试。",
    "网络异常，请确认服务是否在运行",
    "还没有批次。选好图片点「开始送检」，进度会显示在这里。",
    "排队中 · 前面还有 {k} 个批次",
    "处理中 · 第 {i} 张：{original_name}",
    "已完成 · 共 {total} 张：{done} 张完成",
    "，{failed} 张失败",
    "，{skipped} 张跳过",
    "已中断 · 服务在批次处理中重启，未完成的张不会自动重跑",
    "剩余 {k} 张，约需 {a}–{b} 秒。",
    "已完成的张与报告页链接仍然可用；未完成的张请重新选图再提交一批。",
    "进度刷新失败：{reason}。正在重试…",
    "进度刷新已停止：{reason}。下面是最后一次读到的状态；请确认服务在运行，再点「刷新状态」。",
    "进度刷新已停止：{reason}（可能已被淘汰）。请从下面的批次历史重新选择，或重新提交一批。",
    "提交后这里会逐行出现每张的结果。",
    "已开始下载：VeriLens批量送检_{job_id}.csv",
    "导出失败：{reason}。请稍后重试。",
    "正在读取批次历史…",
    "还没有批量记录。选好图片开始第一批。",
    "批次历史读取失败：{reason}。请刷新重试。",
    "批次记录读取失败：文件损坏或不可读，原文件未被改动。",
    "批量送检需要 JavaScript；选图、进度与结果都在浏览器里调用本机接口完成。",
    # 导出 / 历史 / 常见问题
    "批次结束后可导出",
    "批次历史（最近 10 条）",
    "所有结论均为辅助线索，最终认定需人工复核。",
)

# 关键钩子 id（工程契约：测试与 JS 都按这些名）
HOOK_IDS = (
    "top", "pick", "progress", "results", "history", "faq",
    "batchFiles", "pickSummary", "pickList", "pickAlert", "batchKernel", "kernelHint",
    "pickSubmit", "jobState", "jobBar", "jobMeta", "jobCounts", "estimate", "pollMsg",
    "refreshJob", "progressEmpty", "resultWrap", "resultTable", "resultBody", "resultEmpty",
    "exportCsv", "historyList", "historyLive",
)


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _page() -> str:
    return _src(PAGE)


def _css() -> str:
    return _src(CSS)


def _js() -> str:
    return _src(JS)


def _visible_text(src: str) -> str:
    """剥掉 style/script/注释/标签后的可见文本（含实体解码）。"""
    text = re.sub(r"<style\b.*?</style>", " ", src, flags=re.S | re.I)
    text = re.sub(r"<script\b.*?</script>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return html_lib.unescape(text)


def _combined_copy() -> str:
    """HTML 可见文本 + JS 源码（前端文案分散在静态页与 JS 两处，均算在位）。"""
    return _visible_text(_page()) + "\n" + _js()


# ------------------------------------------------------------------ 1 路由与自包含
def test_batch_route_serves_page():
    """`GET /batch` → 200 text/html；标题、三个 `?v=`、defer 都在，且不用 `<base>`。"""
    resp = create_app().test_client().get("/batch")
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    body = resp.get_data(as_text=True)
    for needle in ("批量送检", "/static/revamp/batch.css?v=20270102b",
                   "/static/revamp/batch.js?v=20270102b",
                   "/static/revamp/revamp.css?v=20270102c",
                   "/static/revamp/revamp.js?v=20261231c"):
        assert needle in body, needle
    assert re.search(r"<script[^>]+defer[^>]+batch\.js\?v=", body)
    assert "<base" not in body


def test_page_no_external_resources():
    """无外域资源：无导入指令、无字体 / 图标 CDN、无外域 src / link。"""
    src = _page()
    for banned in ("@import", "fonts.googleapis", "fonts.gstatic", "jsdelivr", "unpkg",
                   "//cdn", "cdnjs"):
        assert banned not in src, banned
    assert not re.search(r'src="https?://', src)
    assert not re.search(r'<link[^>]+href="https?://', src)
    # 资源一律站点绝对路径（本页无 <base>，相对路径会解析到 /batch 下）
    for href in re.findall(r'<link[^>]+href="([^"]+)"', src):
        assert href.startswith("/static/"), href
    for ref in re.findall(r'<script[^>]+src="([^"]+)"', src):
        assert ref.startswith("/static/"), ref


def test_page_has_no_external_anchors():
    """站外 `<a>` 0 条；回工作台 / API 说明 / 批量的入口都在。"""
    src = _page()
    externals = re.findall(r'<a\b[^>]*href="(https?:)?//[^"]*"', src)
    assert externals == [], externals
    # 2027-01-02：顶栏只剩回封面的「← 返回」；首屏 CTA 只剩「选择图片」；
    # 正文里唯一回工作台的入口是 <noscript> 兜底句（无 JS 时才看得到）
    for href in ('href="/"', 'href="#pick"'):
        assert href in src, href
    assert 'href="/developers"' not in src
    body = src[src.index("</noscript>"):]
    assert 'href="/workbench"' not in body


def test_page_has_no_framework_words():
    """无框架字样（vue / react / angular / jquery），无 `<form>`、mailto、type=email。"""
    src = _page()
    assert not re.search(r"\b(vue|react|angular|jquery)\b", src, re.I)
    assert "<form" not in src
    assert "mailto:" not in src
    assert 'type="email"' not in src


def test_page_single_img_brand_mark():
    """全页最多一张 `<img>`（品牌 mark），且带 alt / 尺寸。"""
    src = _page()
    assert src.count("<img") <= 1
    if "<img" in src:
        tag = re.search(r"<img[^>]*>", src).group(0)
        assert 'alt=""' in tag and "width=" in tag and "height=" in tag


def test_page_has_no_inline_script():
    """不写内联 `<script>`（交互全在 batch.js；语法由 test_frontend_js_syntax 校验）。"""
    src = _page()
    assert not re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", src)


# ------------------------------------------------------------------ 2 版本与体积
def test_asset_versions_match():
    """`batch.css?v=` 与 `batch.js?v=` 相等且为 `20270102a`；两个共享资源版本在位。"""
    src = _page()
    css_v = re.search(r'batch\.css\?v=([^"]+)"', src).group(1)
    js_v = re.search(r'batch\.js\?v=([^"]+)"', src).group(1)
    assert css_v and js_v and css_v == js_v, (css_v, js_v)
    assert css_v == "20270102b"
    assert 'revamp.css?v=20270102c' in src
    assert 'revamp.js?v=20261231c' in src
    assert re.search(r"<script[^>]+defer[^>]+batch\.js\?v=", src)


def test_asset_sizes_within_budget():
    """三份资产都不超体积预算。"""
    assert PAGE.stat().st_size <= HTML_BUDGET, PAGE.stat().st_size
    assert CSS.stat().st_size <= CSS_BUDGET, CSS.stat().st_size
    assert JS.stat().st_size <= JS_BUDGET, JS.stat().st_size


# ------------------------------------------------------------------ 3 结构与 a11y
def test_section_ids_present_and_unique():
    """六个区块 id 齐全；全页 id 不重复。"""
    src = _page()
    ids = re.findall(r'\sid="([^"]+)"', src)
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    assert not dupes, dupes
    for slug in ("top", "pick", "progress", "results", "history", "faq"):
        assert slug in ids, slug


def test_js_hook_ids_all_present():
    """JS 依赖的钩子 id 在 HTML 里一个不少（改 id 忘改 JS 会静默失效）。"""
    ids = set(re.findall(r'\sid="([^"]+)"', _page()))
    missing = sorted(set(HOOK_IDS) - ids)
    assert not missing, missing


def test_noscript_fallback_is_present():
    """无 JS 时：不白屏，`<noscript>` 句与回工作台的链接都在。"""
    src = _page()
    assert "<noscript>" in src
    assert "批量送检需要 JavaScript" in src
    noscript = src[src.index("<noscript>") : src.index("</noscript>")]
    assert "/workbench" in noscript


def test_faq_has_eight_details_none_open():
    """FAQ 恰好 8 条 `<details class="bt-faq__q">`；2027-01-02 起默认**全部收起**。"""
    src = _page()
    tags = re.findall(r'<details class="bt-faq__q"[^>]*>', src)
    assert len(tags) == 8, len(tags)
    opened = [tag for tag in tags if re.search(r"\bopen\b", tag)]
    assert opened == [], opened


def test_hero_note_and_ctas():
    """首屏：h1 + 一句话副标题 + 主按钮 → #pick；长解释黄条与「工作台 →」入口都已删。"""
    src = _page()
    hero = src[src.index('id="top"') : src.index('id="pick"')]
    assert 'role="note"' not in hero
    assert 'href="#pick"' in hero
    assert 'href="/workbench"' not in hero
    assert ">选择图片<" in hero
    assert "工作台 →" not in hero
    assert "批量只是把单张分析逐张跑一遍" not in src
    assert "<h1" in hero


def test_topbar_back_link_only():
    """2027-01-02 全站统一：顶栏只有一个「← 返回」（回封面 /），不再有每页一套的导航。"""
    src = _page()
    header = src[src.index('<header class="rv-topbar"') : src.index("</header>")]
    assert header.count("<a ") == 1 and header.count("</a>") == 1
    assert '<a class="rv-topbar__back" href="/" aria-label="返回主页">← 返回</a>' in header
    assert "<nav" not in header and "bt-nav" not in src
    assert "批量送检" in header and "明鉴" in header


def test_result_table_head_cells_ordered():
    """结果表 8 列：thead 的 th 带 c1..c8 且顺序固定，有 caption 与 scope=col（固定布局靠它取列宽）。"""
    src = _page()
    head = src[src.index("<thead>") : src.index("</thead>")]
    classes = re.findall(r'<th scope="col" class="(c[1-8])">', head)
    assert classes == ["c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8"], classes
    assert "c1" in head and ">#<" in head
    assert '<caption class="sr-only">本批每一张的结果</caption>' in src
    for label in ("文件", "状态", "可疑度", "风险档", "证据解读", "实际内核", "SHA-256"):
        assert label in head, label
    # JS 渲染的 tbody 单元格同名同类（两边都齐，列宽与卡片 data-label 才对得上）
    for name in ("c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8"):
        assert "cell('%s')" % name in _js(), name


def test_a11y_roles_present():
    """提示区 role=alert、进度区 aria-live / role=progressbar（带 valuemin/max/now）、role=status。"""
    src = _page()
    assert 'id="pickAlert" role="alert"' in src
    assert 'role="progressbar"' in src
    assert 'aria-valuemin="0"' in src and "aria-valuemax" in src and "aria-valuenow" in src
    assert 'aria-live="polite"' in src
    assert 'role="status"' in src
    assert '<label class="bt-label" for="batchKernel">检测模式</label>' in src
    assert '<label class="bt-drop" for="batchFiles">' in src
    assert 'id="batchFiles" multiple accept=".png,.jpg,.jpeg,.bmp,.webp"' in src


# ------------------------------------------------------------------ 4 文案逐字
def test_copy_strings_present():
    """PRD §5.1 的状态/错误句与 §4.3 的成稿句逐条在位（HTML 可见文本 + JS 源码）。"""
    blob = _combined_copy()
    missing = [s for s in COPY_STRINGS if s not in blob]
    assert not missing, missing


def test_en_dash_time_copy_is_exact():
    """耗时口径的 en dash（–）逐字：3–4 秒 / 30–45 秒 / 20–25 秒 / 3–4 秒粗估。"""
    blob = _combined_copy()
    for needle in ("3–4 秒", "30–45 秒", "20–25 秒", "剩余 {k} 张，约需 {a}–{b} 秒。"):
        assert needle in blob, needle


def test_faq_answers_state_boundaries():
    """FAQ 讲清五件事：不加速 / 同口径 / 待复核规则 / 重复处理 / 非公开 API。"""
    blob = _visible_text(_page())
    for needle in ("10 张就是单张耗时的 10 倍左右", "批量不并发、不加速",
                   "与单张同一规则", "只分析第一张，其余标「已跳过」",
                   "批量送检是本机工作台能力", "不占用 API 密钥的月度额度"):
        assert needle in blob, needle


def test_batch_page_does_not_claim_api_entry_number():
    """不宣称自己是第 N 条接口，也不出现接口条数（22 条 / 23 条）。"""
    blob = _combined_copy()
    assert "22 条" not in blob
    assert "23 条" not in blob


# ------------------------------------------------------------------ 5 禁用词与内部名
def test_forbidden_words_absent_in_visible_text():
    """可见文本 0 禁用词（不承诺加速 / 无限量 / 自动认定 / 司法效力，也不写工具名）。"""
    text = _visible_text(_page())
    hits = [w for w in FORBIDDEN if w in text]
    assert not hits, hits


def test_forbidden_words_absent_in_js_source():
    """JS 源码（含注释）同样 0 禁用词 —— 注释也算页面文案的一部分。"""
    js = _js()
    hits = [w for w in FORBIDDEN if w in js]
    assert not hits, hits


def test_internal_channel_names_absent():
    """内部 / 未开放通道名 0 命中（页面与 JS 都不出现）。"""
    blob = _combined_copy()
    hits = [w for w in INTERNAL_NAMES if w in blob]
    assert not hits, hits


# ------------------------------------------------------------------ 6 JS 纪律
def test_js_has_no_html_injection():
    """不拼 HTML 字符串：不出现注入类 API 名（动态文本一律 textContent）。"""
    js = _js()
    for banned in ("innerHTML", "insertAdjacentHTML", "document.write", "outerHTML"):
        assert banned not in js, banned
    assert "textContent" in js and "createElement" in js


def test_js_does_not_persist_to_browser_storage():
    """不落浏览器存储（cookie / 本地存储都不碰）；批次号只用地址栏 `?job=` 写回。"""
    js = _js()
    for banned in ("localStorage", "sessionStorage", "document.cookie", "indexedDB"):
        assert banned not in js, banned
    assert "replaceState" in js


def test_js_has_no_system_dialogs():
    """一律行内提示：不弹系统对话框（不弹确认框、不弹阻塞式提示）。"""
    js = _js()
    assert "confirm(" not in js
    assert "prompt(" not in js
    assert re.search(r"(?<![A-Za-z])alert\(", js) is None


def test_js_is_es5():
    """ES5：无箭头函数、无模板字符串、无 let / const（老浏览器也能跑）。"""
    js = _js()
    assert "=>" not in js
    assert "`" not in js
    assert not re.findall(r"\b(?:const|let)\s", js)
    assert "function (" in js


def test_js_uses_required_needles():
    """轮询 / 深链 / 报告页链接 / CSV 下载 / 复用 RV 的关键实现都在。"""
    js = _js()
    for needle in ("textContent", "1500", "visibilitychange", "replaceState",
                   "/report?case_id=", "_blank", "noopener", "credentials",
                   "same-origin", "FormData", "blob", "createObjectURL", "RV.loadKernels",
                   "kernelLabel", "scrollIntoView"):
        assert needle in js, needle


def test_js_has_no_score_band_constants():
    """前端不判阈值：不出现分数→档位的常量或分档函数（data-label 的 c4 是列类名，不是阈值）。"""
    js = _js()
    for banned in ("<=45", "<=12", "risk_band", "0.35", "0.25", "bandOf", "threshold"):
        assert banned not in js, banned


def test_js_renders_every_item_column_from_backend_fields():
    """结果表 8 列都读后端字段（score / risk_level / usability_text / kernel_used / sha256）。"""
    js = _js()
    for field in ("item.score", "item.risk_level", "item.usability_text", "item.kernel_used",
                  "item.sha256", "item.reason", "item.state", "item.index"):
        assert field in js, field


def test_auto_option_copy_explains_domain_follow():
    """QA I-01 文案（2027-01-02 精简）：下拉项仍说清「逐张按图像类型选、不可用回落」。

    - HTML 的 `<option value="auto">` 文字 = JS `AUTO_LABEL`（两处同文，避免加载后闪一下）；
    - `#kernelHint` 压成一句话：「整批使用同一检测模式；选「自动」时按图像类型逐张选择。」；
    - 不许再出现旧的误导句（「不确定时先用自动（默认）」）。
    """
    src = _page()
    label = re.search(r'<option value="auto">([^<]+)</option>', src).group(1)
    assert label == "自动（按图像类型逐张选，不可用时回落默认）", label
    assert "var AUTO_LABEL = '%s';" % label in _js()
    hint = re.search(r'id="kernelHint">([^<]+)</p>', src).group(1)
    assert hint == "整批使用同一检测模式；选「自动」时按图像类型逐张选择。", hint
    assert "不确定这批图是什么类型时先用" not in src
    assert "自动（默认）" not in src
    # 进度区的短标签：既是 auto 的显示名，也不能退回旧文案
    assert "var AUTO_TAG = '自动（按图像类型）';" in _js()
    assert "if (key === 'auto') { return AUTO_TAG; }" in _js()


def test_js_stops_polling_on_missing_job_with_terminal_sentence():
    """QA I-02：`?job=<不存在/已被淘汰>` 时必须有终态句，不能停在「正在重试…」。

    两处都要在：① `schedulePoll` 不再因「还没渲染过 job」而早退（否则首查失败就连重试都不发）；
    ② `onPollFail` 对 404/410 直接停表并写 `pollGone` 终态句；网络类失败仍走 3 次上限。
    """
    js = _js()
    assert "进度刷新已停止：{reason}（可能已被淘汰）。" in js
    assert "pollGone" in js
    assert "status === 404 || status === 410" in js
    # schedulePoll：有 jobId 就排下一拍；只有「已读到 job 且已终态」才不排
    assert "if (!state.jobId || state.hidden) { return; }" in js
    assert "if (state.job && !isActive(state.job)) { return; }" in js
    assert "if (!isActive(state.job) || state.hidden) { return; }" not in js
    # 404 分支必须在自己返回前停表（不能落到后面的 schedulePoll）
    block = js[js.index("function onPollFail"): js.index("function pollOnce")]
    gone = block[block.index("status === 404 || status === 410"): block.index("state.fails >= POLL_MAX_FAILS")]
    assert "stopPoll();" in gone and "return;" in gone
    assert "schedulePoll()" not in gone


# ------------------------------------------------------------------ 7 CSS 规矩
def test_css_table_layout_and_focus():
    """固定列宽布局 + 焦点可见；不出现 outline:none、导入指令、外域地址。"""
    css = _css()
    assert "table-layout:fixed" in css
    assert ":focus-visible" in css
    assert "outline:none" not in css.replace(" ", "")
    assert "@import" not in css
    assert "http://" not in css and "https://" not in css


def test_css_mobile_card_rules():
    """移动端（≤860）：表头隐藏、行成卡片（grid）、控件最小 44px、单列选择区。"""
    css = _css()
    assert "@media (max-width:860px)" in css
    mobile = css[css.index("@media (max-width:860px)") :]
    assert "thead{display:none}" in mobile
    assert "min-height:44px" in mobile
    assert "grid-template-columns" in mobile
    assert ".bt-table tr{display:grid" in mobile
    assert "@media (max-width:1024px)" in css          # 选择区收单列


def test_css_fixed_columns_fit_content_width():
    """8 列固定宽合计 596px，其余给「文件」列（1440 下不横滚）；容器 1200 居中。"""
    css = _css()
    widths = {name: int(px) for name, px in re.findall(r"\.bt-table \.(c[1-8])\{width:(\d+)px[;}]", css)}
    assert set(widths) == {"c1", "c3", "c4", "c5", "c6", "c7", "c8"}, widths
    assert sum(widths.values()) == 596, widths
    assert re.search(r"\.bt-table \.c2\{width:auto\}", css)
    assert ".bt-main{width:min(1200px,100%)" in css


# ------------------------------------------------------------------ 8 入口（跨文件）
def test_cover_has_single_batch_entry():
    """2027-01-02：封面顶部不再有链接，批量送检只在下方 CTA 里出现一次。"""
    src = _src(COVER)
    assert src.count('href="/batch"') == 1
    cta = src[src.index('<div class="cta"') : src.index("</div>", src.index('<div class="cta"'))]
    assert 'href="/batch"' in cta and "批量送检" in cta
    assert '<nav' not in src and "<header class=" in src


def test_index_topbar_has_batch_link_and_nav_untouched():
    """工作台：顶栏加入口；`rv-nav` 四分区里**不得**加入口（四分区契约不变）。"""
    src = _src(INDEX)
    header = src[src.index('<header class="rv-topbar"') : src.index("</header>")]
    assert 'href="/batch"' in header
    assert 'class="rv-topbar__link" href="/batch"' in header
    nav = src[src.index('<nav class="rv-nav"') : src.index("</nav>", src.index('<nav class="rv-nav"'))]
    assert 'href="/batch"' not in nav
    assert re.findall(r'<button[^>]*data-section="(\w+)"', nav) == \
        ["upload", "pending", "source", "archive"]


def test_index_upload_panel_has_batch_link_in_same_paragraph():
    """上传面板说明行末尾追加批量入口，仍在同一个 `<p>` 内。"""
    src = _src(INDEX)
    found = re.search(r"<p>支持 PNG / JPG / JPEG / BMP / WEBP，单文件 ≤ 20MB[^<]*"
                      r"(?:<a href=\"/batch\">[^<]*</a>)?[^<]*</p>", src)
    assert found, "上传面板说明行没找到"
    para = found.group(0)
    assert 'href="/batch"' in para
    assert para.startswith("<p>支持 PNG / JPG / JPEG / BMP / WEBP，单文件 ≤ 20MB")


def test_revamp_css_has_topbar_link_and_versions_align():
    """`revamp.css` 末尾追加 `.rv-topbar__link`；index / report 的 revamp.css 版本号一致。"""
    css = _src(REVAMP_CSS)
    assert ".rv-topbar__link" in css
    tail = css[css.index(".rv-topbar__link") :]
    assert "@media (max-width: 860px)" in tail
    for page in (INDEX, REPORT):
        assert 'revamp.css?v=20270102c' in _src(page), page.name
        assert "revamp.css?v=20261231c" not in _src(page), page.name
    # report 只改版本号，不加额外交互
    assert 'href="/batch"' not in _src(REPORT)


def test_revamp_js_version_untouched_on_batch_page():
    """批量页引用的是**未改动**的 revamp.js（版本号仍是 20261231c）；页面不内联它的逻辑。"""
    assert 'revamp.js?v=20261231c' in _page()
    assert "window.RV" not in _page()
