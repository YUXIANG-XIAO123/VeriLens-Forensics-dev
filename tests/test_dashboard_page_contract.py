# -*- coding: utf-8 -*-
"""`/dashboard`（全站运营看板）页面契约 + 入口跨文件测试。

守六件事：
1. **自包含**：无外域资源 / 站外链接 / 框架字样 / `<form>` / `mailto:` / 内联脚本与样式；
2. **体积与版本**：三件套不超预算、`dashboard.css?v=` == `dashboard.js?v=` == `20270102a`、`defer`；
3. **结构**：8 区块 + 27 钩子 + `trendTotal` + 7 标题 id 齐全且全页唯一、无 `data-path`；
4. **文案逐字**：PRD §5 成稿（HTML 可见文本 + JS 源码）、零态 / 加载 / 失败句、禁用词 0 命中；
5. **纪律**：ES5、无注入 API、无浏览器存储、无系统对话框、无计时器、无 `X-API-Key`、无字面 `100%`；
   CSS 令牌 / `:focus-visible` / `[hidden]` / 两档断点 / 无 `outline:none`；
6. **动态渲染防投毒（Node 真跑）**：喂 `SECRET_*` 污染字段 → 0 泄露且合法值确实渲染；
   `ok:false` 块只降级该块；全零夹具 → 零态句逐字。
实现是「读文件 + 字符串 / 正则断言」；路由用 `create_app().test_client()`；Node 用例无 Node 时跳过。
"""
from __future__ import annotations

import html as html_lib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.app import create_app

ROOT = Path(__file__).resolve().parents[1]
REVAMP = ROOT / "app" / "static" / "revamp"
PAGE = REVAMP / "dashboard.html"
CSS = REVAMP / "dashboard.css"
JS = REVAMP / "dashboard.js"
COVER = REVAMP / "cover.html"
README = ROOT / "README.md"
README_EN = ROOT / "README_EN.md"

HTML_BUDGET = 28 * 1024
CSS_BUDGET = 14 * 1024
JS_BUDGET = 22 * 1024

BLOCK_IDS = ("main", "top", "risk", "trend", "kernels", "status", "recent", "notes")
TITLE_IDS = ("dbTitle", "riskTitle", "trendTitle", "kernelsTitle", "statusTitle",
             "recentTitle", "notesTitle")
HOOK_IDS = (
    "dbRefresh", "dbStamp", "dbLive", "dbAlert", "dbKpis", "dbKpisEmpty",
    "riskBars", "riskBarsEmpty", "riskUnrated",
    "trendBars", "trendBarsEmpty", "trendRange",
    "kernelBars", "kernelBarsEmpty",
    "cardReview", "cardReviewErr", "cardReports", "cardReportsErr",
    "cardApi", "cardApiErr", "cardBatch", "cardBatchErr",
    "cardRuntime", "cardRuntimeErr",
    "recentRows", "recentEmpty", "recentErr",
)
AUX_IDS = ("trendTotal",)
REGISTERED_IDS = set(BLOCK_IDS) | set(TITLE_IDS) | set(HOOK_IDS) | set(AUX_IDS)
# 渲染容器（其余空态 / 错误位是纯文本容器）
RENDER_HOSTS = ("dbKpis", "riskBars", "trendBars", "kernelBars", "recentRows",
                "cardReview", "cardReports", "cardApi", "cardBatch", "cardRuntime",
                "dbKpisEmpty", "riskBarsEmpty", "trendBarsEmpty", "kernelBarsEmpty",
                "recentEmpty", "recentErr", "trendRange", "trendTotal", "riskUnrated") + tuple(
    hook for hook in HOOK_IDS if hook.endswith("Err"))

# 禁用词（PRD §12 全表 + 内部 / 比赛口径）
FORBIDDEN = (
    "防伪", "防篡改", "验真", "真伪鉴定", "司法认可", "法庭采信", "法律效力", "公证",
    "权威认证", "数字签名", "可信时间戳", "电子签章", "区块链", "上链", "100%", "零误报",
    "全自动", "自动认定", "自动判定", "不限量", "立即购买", "免费试用", "SLA", "99.9",
    "实时", "秒级", "毫秒级", "并发", "并行处理", "加速", "全网", "行业", "预测", "预计",
    "赛道", "比赛", "答辩", "评委", "WorkBuddy", "实验室", "侧写", "检出率", "准确率",
    "误报率", "监控大屏", "实时大盘", "结算", "实际扣费", "已收费", "开票", "自动刷新",
    "定时刷新", "公开 API",
)
INTERNAL_NAMES = ("ui_unet", "doc_unet", "daily_image", "dfst", "open_vmunet",
                  "ai_generated", "traditional")

# ---------------------------------------------------------------- HTML 成稿（可见文本）
COPY_HTML = (
    # 顶栏与品牌
    "明鉴", "运营看板", "工作台", "批量送检", "存证核验", "API 控制台", "API 说明",
    # §5.1 首屏
    "运营看板 · 本机快照",
    "一屏看清这台机器上跑了什么",
    "把散在各页的数据汇总到一屏：档案与文件、风险档分布、近 14 天分析量、内核使用、待复核积压、"
    "报告与存证记录、API 密钥本月用量、批量任务与最近操作。所有数字都从本机现有存储与日志现读，"
    "不重算结论、不跑推理。",
    "这是运营参考页：数字只反映这台机器当前保存的数据，不对外、不做承诺，也不替代各功能页与报告里的结论。",
    "刷新", "工作台 →", "数据时点：—",
    "页面打开时读一次快照；数据不会自动更新，点「刷新」重新读取。",
    "正在读取本机数据…", "读取中…",
    # §5.3 风险
    "01 / 风险分布", "风险档分布",
    "口径：按每个存证文件在档案里「最近一次分析」的风险档计数（五档：低、轻度、中、高、严重）；"
    "同一文件重复分析只算最近一次。",
    # §5.4 趋势
    "02 / 分析量", "近 14 天分析量",
    "口径：按日统计本机审计日志里 analyze 事件的条数（成功与失败都算）；日期取事件时间的本地日期。"
    "审计日志单文件超过 2MB 会轮转、只保留当前文件，更早的记录不在本图内；本图只描述已发生的事，不外推趋势。",
    # §5.5 内核
    "03 / 内核使用", "内核使用分布",
    "口径：按每个存证文件在档案里「最近一次分析」实际使用的内核计数；标签与报告、批量导出里的"
    "「实际内核」同一套显示名。",
    # §5.6 状态卡
    "04 / 运行与接入", "运行与接入状态",
    "口径：以下五块分别读自待复核队列、报告目录、密钥存储、批次记录与内核清单；任一块读不到只影响该卡。",
    "待复核", "报告与存证", "API 密钥", "批量送检", "内核就绪",
    "去工作台待复核 →", "去核验 →", "打开控制台 →", "打开批量送检 →", "查看运行状态 →",
    # §5.7 最近操作
    "05 / 最近操作", "最近操作",
    "口径：最近 8 条审计事件（新→旧）。文件名只显示归档名的尾段（时间戳与指纹后缀），"
    "不显示原始文件名、来源地址与详细参数。",
    # §5.8 口径与边界 + 页脚
    "口径与边界",
    "数据只来自这台机器上已有的记录：档案里每个文件的最近一次分析、操作审计日志、待复核队列、"
    "报告目录、密钥存储与批次记录；不联网、不跑推理、不重算任何结论。",
    "风险档、内核使用按「每个文件最近一次分析」计数；近 14 天分析量按审计事件计数——两套口径不同，不可相加对比。",
    "API 预估费用沿用控制台的套餐公式结果，只是示意、不是账单；内测阶段不收费。",
    "看板只是一张只读快照：数字会随后续操作变化，需要最新数字请点「刷新」。",
    "统计仅反映这台机器当前保存的数据；API 预估费用为示意值，不构成账单；风险档与分数是辅助线索，最终认定需人工复核。",
)

# ---------------------------------------------------------------- JS 源码里的文案（含动态句的固定片段）
COPY_JS = (
    "该数据暂不可用。可点「刷新」重试。",
    "该数据暂不可用",
    "正在读取本机数据…",
    "读取中…",
    "数据时点：",
    "（服务器本地时间）",
    "数据已更新（",
    "）。",
    "刷新失败：",
    "。请确认服务是否在运行，再点「刷新」。",
    "读取看板数据失败：",
    "网络错误",
    "接口返回失败",
    "区间：",
    " 至 ",
    " 天，含今天）",
    "区间：—",
    "区间内共 ",
    " 条 analyze 事件。",
    "另有 ",
    " 条未落档（不在五档内），不计入本图。",
    "案例",
    "存证文件 ",
    " 个",
    "已分析文件",
    "同一文件重复分析只算最近一次",
    "严重 ",
    " 条 · 已人工复核 ",
    " 条",
    "报告",
    "含存证记录 ",
    " 份",
    "本月带密钥分析",
    "账期 ",
    "API 预估费用（示意）",
    "示意，非账单",
    " 共 ",
    " 条",
    "已就绪 ",
    " / ",
    "完整运行环境自检（目录、权重、PyTorch / CUDA、缓存）见工作台「运行状态」分区。",
    " · 已撤销 ",
    " · 已完成 ",
    " · 已中断 ",
    " 个批次记录 · 单张失败 ",
    " 张",
    " 份 · 旧报告（无存证记录）",
    " 次（账期 ",
    "预估费用 ",
    "（示意，非账单）",
    " 份报告",
    " 条 · 已标失效 ",
)

ZERO_COPY = (
    "还没有可汇总的数据：分析、复核、报告或密钥用量产生后会在这里出现。",
    "还没有已记录风险档的分析：先在工作台分析一张图片，这里才会出现分布。",
    "近 14 天没有 analyze 事件记录（审计日志可能尚未生成，或事件已随轮转移出）。",
    "还没有带内核记录的分析：分析过图片后这里会按实际使用的内核计数。",
    "还没有操作记录：上传、分析、复核或生成报告后，这里会列出最近 8 条。",
    "待复核队列为空。",
    "还没有生成过报告。",
    "还没有 API 密钥记录。",
    "还没有批量送检记录。",
    "暂未读到内核清单。",
)

NODE_FALLBACKS = (r"F:\node\node.exe", r"C:\Program Files\nodejs\node.exe",
                  "/usr/bin/node", "/usr/local/bin/node")


# ---------------------------------------------------------------- 读取与清洗
def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _css() -> str:
    return CSS.read_text(encoding="utf-8")


def _js() -> str:
    return JS.read_text(encoding="utf-8")


def _visible_text(src: str) -> str:
    text = re.sub(r"<style\b.*?</style>", " ", src, flags=re.S | re.I)
    text = re.sub(r"<script\b.*?</script>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return html_lib.unescape(text)


def _slice(src: str, start_marker: str, end_marker: str) -> str:
    start = src.index(start_marker)
    return src[start: src.index(end_marker, start)]


RENDER_START = "var API = '/dashboard/api/overview';"
RENDER_END = "/* ── 请求与事件 ── */"


def _render_slice() -> str:
    return _slice(_js(), RENDER_START, RENDER_END)


# ------------------------------------------------------------------ 路由与自包含
def test_dashboard_route_serves_page():
    resp = create_app().test_client().get("/dashboard")
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    body = resp.get_data(as_text=True)
    assert "<title>VeriLens · 明鉴 — 运营看板</title>" in body
    for needle in ("/static/vendor/ak-ui.min.css",
                   "/static/revamp/revamp.css?v=20270101a",
                   "/static/revamp/dashboard.css?v=20270102a",
                   "/static/revamp/dashboard.js?v=20270102a"):
        assert needle in body, needle
    assert re.search(r'<script[^>]+defer[^>]+dashboard\.js\?v=', body)
    assert "<base" not in body


def test_no_external_resources_or_offsite_links():
    src = _page()
    for banned in ("@import", "fonts.googleapis", "jsdelivr", "unpkg", "//cdn", "cdnjs"):
        assert banned not in src, banned
    assert not re.search(r'src="https?://', src)
    assert not re.search(r'<link[^>]+href="(?:https?:)?//', src)
    assert not re.findall(r'<a\b[^>]*href="(?:https?:)?//', src)
    for href in re.findall(r'<link[^>]+href="([^"]+)"', src):
        assert href.startswith("/static/"), href
    assert re.search(r'<script[^>]+src="/static/revamp/dashboard\.js\?v=', src)
    assert "<form" not in src
    assert "mailto:" not in src
    assert 'type="email"' not in src


def test_no_external_tokens_in_js_and_css():
    for text in (_js(), _css()):
        assert "http://" not in text and "https://" not in text
        assert "//cdn" not in text and "@import" not in text


def test_no_framework_words():
    src = _page()
    for word in ("vue", "react", "angular", "jquery"):
        assert not re.search(r"\b%s\b" % word, src, flags=re.I), word


def test_single_brand_image_only():
    src = _page()
    assert src.count("<img") == 1
    tag = re.search(r"<img\b[^>]*>", src).group(0)
    assert 'alt=""' in tag and 'width="34"' in tag and 'height="34"' in tag
    assert "/static/revamp/assets/mark_d1.svg" in tag


def test_no_inline_script_or_style():
    src = _page()
    assert not re.search(r"<script(?![^>]*\bsrc=)", src)
    assert "<style" not in src
    assert "style=" not in src


# ------------------------------------------------------------------ 版本与体积
def test_asset_versions_align_and_revamp_js_not_loaded():
    src = _page()
    css_v = re.search(r'dashboard\.css\?v=([^"]+)"', src).group(1)
    js_v = re.search(r'dashboard\.js\?v=([^"]+)"', src).group(1)
    assert css_v == js_v == "20270102a", (css_v, js_v)
    assert "revamp.css?v=20270101a" in src
    assert "revamp.js" not in src
    assert re.search(r"<script[^>]+defer[^>]+dashboard\.js\?v=", src)


def test_html_budget():
    assert PAGE.stat().st_size <= HTML_BUDGET, PAGE.stat().st_size


def test_css_budget():
    assert CSS.stat().st_size <= CSS_BUDGET, CSS.stat().st_size


def test_js_budget():
    assert JS.stat().st_size <= JS_BUDGET, JS.stat().st_size


def test_css_tokens():
    css = _css()
    for token in ("--db-blue:#4AABEA", "--db-teal:#35E0C8", "--db-warn:#F5B355",
                  "--db-err:#FF8A8A", "--db-ink:#EDEEF2", "--db-dim:#9AA3B5",
                  "--db-line:rgba(255,255,255,.10)", "--db-line2:rgba(255,255,255,.18)",
                  "--db-card:rgba(13,16,23,.72)", "--db-panel:rgba(16,19,27,.78)",
                  "--db-orange:#FFA26B"):
        assert token in css, token
    for level, var in (("l1", "--db-teal"), ("l2", "--db-blue"), ("l3", "--db-warn"),
                       ("l4", "--db-orange"), ("l5", "--db-err")):
        assert ".db-row__fill--%s{background:var(%s)}" % (level, var) in css, level


# ------------------------------------------------------------------ 结构与 a11y
def test_sections_and_ids_unique():
    src = _page()
    ids = re.findall(r'\sid="([^"]+)"', src)
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    assert not dupes, dupes
    for block in BLOCK_IDS:
        assert block in ids, block
    assert set(ids) <= REGISTERED_IDS, sorted(set(ids) - REGISTERED_IDS)
    assert 'class="db-nav"' in src


def test_hook_ids_present():
    src = _page()
    for hook in HOOK_IDS:
        assert 'id="%s"' % hook in src, hook
    for aux in AUX_IDS:
        assert 'id="%s"' % aux in src, aux
    for title in TITLE_IDS:
        assert 'id="%s"' % title in src, title
    assert "data-path" not in src


def test_title_ids_are_referenced_by_aria_labelledby():
    src = _page()
    for title in TITLE_IDS:
        assert 'aria-labelledby="%s"' % title in src, title


def test_noscript_and_workbench_link():
    src = _page()
    block = _slice(src, "<noscript>", "</noscript>")
    text = _visible_text(block)
    assert "运营看板需要 JavaScript；数据由浏览器调用本机接口读取。也可以直接去" in text
    assert 'href="/workbench"' in block and ">工作台</a>" in block


def test_topbar_nav_five_links_no_self():
    src = _page()
    nav = _slice(src, '<nav class="db-nav"', "</nav>")
    assert 'aria-label="站点导航"' in nav
    hrefs = re.findall(r'href="([^"]+)"', nav)
    assert hrefs == ["/workbench", "/batch", "/verify", "/console", "/developers"]
    assert "/dashboard" not in nav
    for label in ("工作台", "批量送检", "存证核验", "API 控制台", "API 说明"):
        assert ">%s</a>" % label in nav, label


def test_hero_cta_and_roles():
    src = _page()
    hero = _slice(src, 'id="top"', "</section>")
    assert 'role="note"' in hero and "<h1" in hero
    assert '<button type="button"' in hero and 'id="dbRefresh"' in hero
    assert ">刷新</button>" in hero
    assert 'href="/workbench"' in hero and ">工作台 →</a>" in hero
    assert 'id="dbAlert" role="alert"' in src
    live = re.search(r'<p[^>]*id="dbLive"[^>]*>', src).group(0)
    assert 'role="status"' in live and 'aria-live="polite"' in live
    assert '<span class="db-stamp" id="dbStamp">数据时点：—</span>' in src
    assert "页面打开时读一次快照；数据不会自动更新，点「刷新」重新读取。" in src


def test_cards_static_titles_links_and_error_slots():
    src = _page()
    for body_id, err_id, link, label in (
            ("cardReview", "cardReviewErr", "/workbench", "去工作台待复核 →"),
            ("cardReports", "cardReportsErr", "/verify", "去核验 →"),
            ("cardApi", "cardApiErr", "/console", "打开控制台 →"),
            ("cardBatch", "cardBatchErr", "/batch", "打开批量送检 →"),
            ("cardRuntime", "cardRuntimeErr", "/workbench", "查看运行状态 →")):
        assert 'id="%s"' % body_id in src
        assert 'id="%s" role="alert"' % err_id in src
        assert 'class="db-card__link" href="%s">%s</a>' % (link, label) in src
    assert src.count('<article class="db-card">') == 5
    for title in ("待复核", "报告与存证", "API 密钥", "批量送检", "内核就绪"):
        assert 'class="db-card__t">%s</h3>' % title in src, title


# ------------------------------------------------------------------ 文案逐字
def test_copy_strings_html():
    visible = _visible_text(_page())
    missing = [s for s in COPY_HTML if s not in visible]
    assert not missing, "缺少 HTML 成稿：%s" % missing


def test_copy_strings_js():
    js = _js()
    missing = [s for s in COPY_JS if s not in js]
    assert not missing, "缺少 JS 成稿片段：%s" % missing


def test_zero_and_error_copy_in_js():
    js = _js()
    missing = [s for s in ZERO_COPY if s not in js]
    assert not missing, "缺少零态句：%s" % missing
    assert "该数据暂不可用。可点「刷新」重试。" in js
    assert "读取中…" in js
    assert "正在读取本机数据…" in js


def test_no_forbidden_words_visible_and_js():
    visible = _visible_text(_page())
    js = _js()
    hits_visible = [w for w in FORBIDDEN if w in visible]
    hits_js = [w for w in FORBIDDEN if w in js]
    assert not hits_visible, "页面出现禁用词：%s" % hits_visible
    assert not hits_js, "JS 出现禁用词：%s" % hits_js


def test_internal_kernel_names_absent():
    hay = _visible_text(_page()) + "\n" + _js()
    hits = [name for name in INTERNAL_NAMES if name in hay]
    assert not hits, hits


def test_no_api_count_claims_and_no_data_path():
    visible = _visible_text(_page())
    for claim in ("22 条", "23 条"):
        assert claim not in visible, claim
    assert "data-path" not in _page()
    assert "data-path" not in _js()


def test_js_has_no_literal_hundred_percent():
    assert "100%" not in _js()


def test_js_has_no_cost_or_threshold_constants():
    js = _js()
    for banned in ("0.50", "0.35", "0.25", "1500", "6000", "quota", "hard_cap"):
        assert banned not in js, banned


# ------------------------------------------------------------------ JS 纪律
def test_js_required_tokens():
    js = _js()
    for needle in ("fetch(", "credentials", "same-origin", "/dashboard/api/overview",
                   "textContent", "createElement", "正在读取本机数据…", "数据已更新（",
                   "刷新失败：", "读取看板数据失败：", "数据时点：",
                   "该数据暂不可用。可点「刷新」重试。", "读取中…", "区间：",
                   "区间内共 ", "条 analyze 事件。", "另有 ",
                   " 条未落档（不在五档内），不计入本图。",
                   "Accept", "application/json", "addEventListener", "click",
                   "disabled", "firstChild", "removeChild", "appendChild"):
        assert needle in js, needle


def test_js_no_html_injection():
    js = _js()
    for banned in ("innerHTML", "insertAdjacentHTML", "document.write", "outerHTML",
                   "createContextualFragment", "srcdoc"):
        assert banned not in js, banned
    assert "textContent" in js
    assert "createElement" in js


def test_js_no_browser_storage():
    js = _js()
    for banned in ("localStorage", "sessionStorage", "document.cookie", "indexedDB",
                   "replaceState", "pushState"):
        assert banned not in js, banned


def test_js_no_system_dialogs():
    js = _js()
    for pat in (r"(?<![A-Za-z])alert\s*\(", r"(?<![A-Za-z])confirm\s*\(",
                r"(?<![A-Za-z])prompt\s*\("):
        assert not re.search(pat, js), pat


def test_js_is_es5():
    js = _js()
    assert "=>" not in js
    assert "`" not in js
    assert not re.search(r"\b(const|let)\s+[A-Za-z_$]", js)
    assert not re.search(r"\b(class|async|await|yield)\b", js)


def test_js_no_timers_no_api_key_no_formdata():
    js = _js()
    for banned in ("setInterval", "setTimeout", "requestAnimationFrame", "X-API-Key",
                   "FormData", "classList", "querySelector", "Array.from", "Object.keys",
                   "Object.entries", "Object.assign", ".includes("):
        assert banned not in js, banned


def test_js_is_single_iife_with_anchors():
    js = _js()
    assert "\n(function () {\n'use strict';" in js
    assert js.count("'use strict';") == 1
    assert "/* ── 文案与固定定义 ── */" in js
    assert "/* ── 工具 ── */" in js
    assert "/* ── 渲染（只按白名单字段取值） ── */" in js
    assert "/* ── 请求与事件 ── */" in js
    assert js.rstrip().endswith("})();")


# ------------------------------------------------------------------ 渲染白名单（静态）
DATA_WHITELIST = {
    "archive": {"cases", "files", "analyzed"},
    "risk": {"total", "unrated", "buckets"},
    "kernels": {"total", "buckets"},
    "trend": {"window_days", "start", "end", "total", "buckets"},
    "review": {"total", "severe", "high", "medium", "reviewed", "stale"},
    "reports": {"pdfs", "attested", "legacy"},
    "api": {"period", "active", "revoked", "used", "est_cost"},
    "batch": {"jobs", "active", "done", "interrupted", "failed_items"},
    "runtime": {"ready", "total"},
    "recent": {"items"},
}


def test_js_render_only_touches_whitelisted_fields_static():
    render = _render_slice()
    # data.<块> 只允许 10 个块键
    data_props = set(re.findall(r"\bdata\.([A-Za-z_][A-Za-z0-9_]*)", render))
    assert data_props <= set(DATA_WHITELIST), sorted(data_props - set(DATA_WHITELIST))
    # isOk 只读 ok
    assert set(re.findall(r"\bblock\.([A-Za-z_][A-Za-z0-9_]*)", render)) == {"ok"}
    # 每个块对象只读它自己的白名单字段
    for name, allowed in DATA_WHITELIST.items():
        used = set(re.findall(r"\b%s\.([A-Za-z_][A-Za-z0-9_]*)" % name, render))
        assert used <= allowed, (name, sorted(used - allowed))
    # 桶 / 事件条目只读这几个字段
    assert set(re.findall(r"\bb\.([A-Za-z_][A-Za-z0-9_]*)", render)) <= {
        "level", "count", "label", "date"}
    assert set(re.findall(r"\bit\.([A-Za-z_][A-Za-z0-9_]*)", render)) <= {
        "ts", "event", "result", "target", "case"}
    # 禁止动态遍历 / 动态下标
    assert not re.search(r"for\s*\([^)]*\bin\b", render)
    for banned in ("Object.keys", "Object.entries", "Object.assign", "innerHTML",
                   "kernel_used", "actor", "detail=", "original_name", "key_hash",
                   "prefix", "saved_path", "uploads/", "outputs/", "reports/",
                   "C:/", "F:/", "document.", "fetch(", "addEventListener"):
        assert banned not in render, banned
    # 渲染区不碰 window / 计时器
    assert "window." not in render
    for banned in ("setInterval", "setTimeout"):
        assert banned not in render


# ------------------------------------------------------------------ CSS 规矩
def test_css_discipline():
    css = _css()
    assert ":focus-visible" in css
    assert "outline:none" not in css.replace(" ", "")
    assert "@import" not in css
    assert "http://" not in css and "https://" not in css
    assert not re.search(r"(?:^|[\s,{}])(?:html|body)[^{}]*\{[^}]*overflow\s*:\s*hidden", css)
    assert "[hidden]{display:none !important}" in css
    for banned in ("animation", "transition", "@keyframes"):
        assert banned not in css, banned
    assert ".db-main{width:min(1200px,100%);margin:0 auto;padding:0 0 48px}" in css
    assert "repeat(6,minmax(0,1fr))" in css
    assert "repeat(3,minmax(0,1fr))" in css


def test_css_responsive_breakpoints():
    css = _css()
    assert "@media (max-width:1024px)" in css
    assert "@media (max-width:860px)" in css
    mid = css[css.index("@media (max-width:1024px)"):css.index("@media (max-width:860px)")]
    assert "repeat(3,minmax(0,1fr))" in mid      # KPI 3 列
    assert "repeat(2,minmax(0,1fr))" in mid      # 状态卡 2 列
    small = css[css.index("@media (max-width:860px)"):]
    assert "min-height:44px" in small
    assert "grid-template-columns:1fr" in small
    assert "overflow-wrap:anywhere" in small
    assert "repeat(2,minmax(0,1fr))" in small    # KPI 2 列
    assert "min-width:0" in css


# ------------------------------------------------------------------ 入口（跨文件）
def test_cover_nav_has_dashboard():
    src = COVER.read_text(encoding="utf-8")
    nav = _slice(src, '<nav class="nav">', "</nav>")
    assert '<a href="/dashboard">运营看板</a>' in nav
    assert nav.index('href="/verify"') < nav.index('href="/dashboard"')
    assert src.count('href="/dashboard"') == 1
    assert src.count('href="/verify"') == 2
    assert src.count('href="/batch"') >= 2
    assert '<base href="/static/revamp/">' in src


def test_readme_sentences_present():
    zh = README.read_text(encoding="utf-8")
    assert ("- 运营看板（/dashboard）：只读汇总本机档案、风险分布、近 14 天分析量、内核使用、待复核、"
            "报告与存证、API 密钥用量与批量任务；数据只来自本机现有存储与日志，API 预估费用为示意、"
            "不构成账单。") in zh
    assert "docs/测试记录_20270102_运营看板.md" in zh
    en = README_EN.read_text(encoding="utf-8")
    assert "/dashboard" in en and "not a bill" in en
    assert "docs/测试记录_20270102_运营看板.md" in en


# ------------------------------------------------------------------ Node：动态渲染
def _node_bin():
    for name in ("node", "node.exe"):
        found = shutil.which(name)
        if found:
            return found
    for cand in NODE_FALLBACKS:
        if os.path.isfile(cand):
            return cand
    return None


_SHIM = r"""
function FakeNode(tag) {
  this.tagName = String(tag || '').toUpperCase();
  this.className = '';
  this.textContent = '';
  this.children = [];
  this.parentNode = null;
  this.hidden = false;
  this.disabled = false;
  this.attrs = {};
  this.style = {};
}
FakeNode.prototype.appendChild = function (c) {
  c.parentNode = this; this.children.push(c); return c;
};
FakeNode.prototype.removeChild = function (c) {
  var i = this.children.indexOf(c);
  if (i >= 0) { this.children.splice(i, 1); }
  return c;
};
FakeNode.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
FakeNode.prototype.getAttribute = function (k) { return this.attrs[k]; };
Object.defineProperty(FakeNode.prototype, 'firstChild', {
  get: function () { return this.children[0] || null; }
});
var HOOK_IDS = __HOOK_IDS__;
var __nodes = {};
function resetNodes() {
  for (var i = 0; i < HOOK_IDS.length; i++) { __nodes[HOOK_IDS[i]] = new FakeNode('div'); }
}
resetNodes();
var D = {
  createElement: function (tag) { return new FakeNode(tag); },
  getElementById: function (key) { return __nodes[key] || null; }
};
var __problems = [];
function allText(node) {
  var out = [];
  if (!node) { return ''; }
  if (node.textContent) { out.push(String(node.textContent)); }
  if (node.attrs) {
    var attrs = JSON.stringify(node.attrs);
    if (attrs !== '{}') { out.push(attrs); }
  }
  if (node.className) { out.push(String(node.className)); }
  for (var i = 0; i < node.children.length; i++) { out.push(allText(node.children[i])); }
  return out.join('\n');
}
function plainText(node) {
  var out = [];
  if (!node) { return ''; }
  if (node.textContent) { out.push(String(node.textContent)); }
  for (var i = 0; i < node.children.length; i++) { out.push(plainText(node.children[i])); }
  return out.join('');
}
function plainOf(id) { return plainText(__nodes[id]); }
function textOf(id) { return allText(__nodes[id]); }
function allOutput() {
  var out = '';
  for (var i = 0; i < HOOK_IDS.length; i++) { out += '\n' + textOf(HOOK_IDS[i]); }
  return out;
}
function fail(msg) { __problems.push(msg); }
function expect(cond, msg) { if (!cond) { fail(msg); } }
function expectIn(hay, needle) {
  if (hay.indexOf(needle) < 0) { fail('MISSING [' + needle + ']'); }
}
function expectNotIn(hay, needle) {
  if (hay.indexOf(needle) >= 0) { fail('LEAK [' + needle + ']'); }
}
function finish() {
  if (__problems.length) {
    console.error(__problems.join('\n'));
    console.error('OUT :: ' + allOutput().slice(0, 1500));
    process.exit(3);
  }
  console.log('OK');
}
"""

_FIXTURE_DATA = r"""
function baseData() {
  var buckets = [];
  var riskLevels = ['低', '轻度', '中', '高', '严重'];
  var riskCounts = [3, 0, 8, 2, 17];
  for (var i = 0; i < 5; i++) { buckets.push({ level: riskLevels[i], count: riskCounts[i] }); }
  var labels = ['手机截图', '文档与票据', '自然照片', '自然照片（深度模型）', '拼接与合成', '其他'];
  var kCounts = [14, 0, 9, 5, 2, 0];
  var kb = [];
  for (var j = 0; j < 6; j++) { kb.push({ label: labels[j], count: kCounts[j] }); }
  var tb = [];
  var start = Date.UTC(2026, 11, 20);
  for (var k = 0; k < 14; k++) {
    var d = new Date(start + k * 86400000);
    var iso = d.toISOString().slice(0, 10);
    tb.push({ date: iso, count: (k === 11 ? 6 : (k === 12 ? 7 : 0)) });
  }
  return {
    generated_at: '2027-01-02 18:20:05',
    archive: { ok: true, error: '', cases: 3, files: 32, analyzed: 30,
               key_hash: 'SECRET_KH', prefix: 'SECRET_PREFIX' },
    risk: { ok: true, error: '', total: 30, unrated: 0, buckets: buckets,
            detail: 'SECRET_RISK_DETAIL', actor: 'SECRET_ACTOR' },
    kernels: { ok: true, error: '', total: 30, buckets: kb,
               provider: 'SECRET_PROVIDER', kernel_used: 'SECRET_KERNEL' },
    trend: { ok: true, error: '', window_days: 14, start: '2026-12-20', end: '2027-01-02',
             total: 13, buckets: tb, saved_path: 'C:/SECRET/trend' },
    review: { ok: true, error: '', total: 7, severe: 3, high: 2, medium: 2, reviewed: 0,
              stale: 0, original_name: 'SECRET_ORIGINAL.png' },
    reports: { ok: true, error: '', pdfs: 10, attested: 0, legacy: 10,
               paths: ['outputs/SECRET'] },
    api: { ok: true, error: '', period: '2027-01', active: 0, revoked: 1, used: 0,
           est_cost: 0.0, key_hash: 'SECRET_API_HASH' },
    batch: { ok: true, error: '', jobs: 1, active: 0, done: 1, interrupted: 0,
             failed_items: 0, detail: 'SECRET_BATCH_DETAIL' },
    runtime: { ok: true, error: '', ready: 7, total: 7, note: 'SECRET_NOTE',
               provider: 'SECRET_PROVIDER' },
    recent: { ok: true, error: '', items: [
      { ts: '2027-01-01 23:00:32', event: '分析', result: '成功',
        target: '…_20270101_230021_cc3fc7de.png', case: 'default',
        detail: 'SECRET_DETAIL', actor: '127.0.0.1', original_name: 'SECRET_NAME.png' }
    ] },
    evil: { ok: true, payload: 'SECRET_EVIL_BLOCK' }
  };
}
"""

_POISON_BODY = _FIXTURE_DATA + r"""
var data = baseData();
renderOverview(data);
var out = allOutput();
var leaks = ['SECRET', 'key_hash', 'prefix', 'original_name', 'kernel_used',
             'uploads/', 'outputs/', 'reports/', 'C:/', 'F:/', 'evil', 'saved_path'];
for (var i = 0; i < leaks.length; i++) { expectNotIn(out, leaks[i]); }

var need = [
  '存证文件 32 个', '同一文件重复分析只算最近一次', '严重 3 条 · 已人工复核 0 条',
  '含存证记录 0 份', '账期 2027-01', '示意，非账单', '¥0.00',
  '低', '轻度', '中', '高', '严重', '17 条', '14 条', '8 条',
  '自然照片（深度模型）', '手机截图',
  '区间：2026-12-20 至 2027-01-02（14 天，含今天）',
  '区间内共 13 条 analyze 事件。', '01-02', '2027-01-02 共 0 条',
  '7 条', '严重 3 · 高 2 · 中 2', '已人工复核 0 条 · 已标失效 0 条',
  '10 份报告', '含存证记录 0 份 · 旧报告（无存证记录）10 份',
  '启用 0 · 已撤销 1', '本月已计分析 0 次（账期 2027-01）',
  '预估费用 ¥0.00（示意，非账单）',
  '进行中 0 · 已完成 1 · 已中断 0', '最近 1 个批次记录 · 单张失败 0 张',
  '已就绪 7 / 7',
  '01-01 23:00:32', '分析', '成功', '…_20270101_230021_cc3fc7de.png · 案例 default'
];
for (var j = 0; j < need.length; j++) { expectIn(out, need[j]); }

// 零态容器在数据正常时必须被隐藏（文本仍为零态句，但不可见）
expect(__nodes.dbKpisEmpty.hidden === true, 'dbKpisEmpty 应隐藏');
expect(__nodes.riskBarsEmpty.hidden === true, 'riskBarsEmpty 应隐藏');
expect(__nodes.trendBarsEmpty.hidden === true, 'trendBarsEmpty 应隐藏');
expect(__nodes.kernelBarsEmpty.hidden === true, 'kernelBarsEmpty 应隐藏');
expect(__nodes.recentEmpty.hidden === true, 'recentEmpty 应隐藏');
expect(__nodes.cardReviewErr.textContent === '', 'cardReviewErr 应为空');
// 5 张卡 + KPI 6 格 + 14 柱 + 风险 5 行 + 内核 5 行（count>0）
expect(__nodes.dbKpis.children.length === 6, 'KPI 应为 6 格：' + __nodes.dbKpis.children.length);
expect(__nodes.riskBars.children.length === 5, '风险应为 5 行');
expect(__nodes.trendBars.children.length === 14, '趋势应为 14 柱');
expect(__nodes.kernelBars.children.length === 4, '内核应只渲染 count>0 的 4 桶');
expect(__nodes.recentRows.children.length === 1, '最近操作应为 1 条');
finish();
"""

_DEGRADED_BODY = _FIXTURE_DATA + r"""
var cases = [
  ['archive', ['dbKpis']],
  ['risk', ['riskBarsEmpty']],
  ['kernels', ['kernelBarsEmpty']],
  ['trend', ['trendBarsEmpty']],
  ['review', ['cardReviewErr']],
  ['reports', ['cardReportsErr']],
  ['api', ['cardApiErr']],
  ['batch', ['cardBatchErr']],
  ['runtime', ['cardRuntimeErr']],
  ['recent', ['recentEmpty']]
];
var ERR = '该数据暂不可用。可点「刷新」重试。';
for (var i = 0; i < cases.length; i++) {
  resetNodes();
  var data = baseData();
  data[cases[i][0]] = { ok: false, error: '该数据暂不可用' };
  renderOverview(data);
  var out = allOutput();
  if (cases[i][0] === 'archive') {
    // KPI 两格降级：主值「—」+ 小字「该数据暂不可用」（不是整句错误文案）
    expectIn(textOf('dbKpis'), '该数据暂不可用');
    expectIn(plainOf('dbKpis'), '—');
  } else {
    expectIn(out, ERR);
  }
  // 只降级该块：其它块仍渲染出数字
  var others = ['已就绪 7 / 7', '区间内共 13 条 analyze 事件。', '…_20270101_230021_cc3fc7de.png'];
  if (cases[i][0] !== 'runtime') { expectIn(out, '已就绪 7 / 7'); }
  if (cases[i][0] !== 'trend') { expectIn(out, '区间内共 13 条 analyze 事件。'); }
  if (cases[i][0] !== 'recent') { expectIn(out, '…_20270101_230021_cc3fc7de.png'); }
  if (cases[i][0] === 'api') {
    expectIn(textOf('cardApi'), '—');
    expectIn(textOf('cardApiErr'), ERR);
    expectIn(textOf('cardReview'), '7 条');
  }
  if (cases[i][0] === 'trend') {
    expect(plainOf('trendRange') === '区间：—', 'trendRange 应为「区间：—」');
    expect(plainOf('trendTotal') === '', 'trendTotal 应清空');
  }
  if (cases[i][0] === 'archive') {
    expectIn(textOf('dbKpis'), '该数据暂不可用');
  }
}
finish();
"""

_ZERO_BODY = _FIXTURE_DATA + r"""
resetNodes();
var zero = baseData();
zero.archive = { ok: true, error: '', cases: 0, files: 0, analyzed: 0 };
zero.risk = { ok: true, error: '', total: 0, unrated: 0, buckets: [
  { level: '低', count: 0 }, { level: '轻度', count: 0 }, { level: '中', count: 0 },
  { level: '高', count: 0 }, { level: '严重', count: 0 }] };
zero.kernels = { ok: true, error: '', total: 0, buckets: [
  { label: '手机截图', count: 0 }, { label: '文档与票据', count: 0 },
  { label: '自然照片', count: 0 }, { label: '自然照片（深度模型）', count: 0 },
  { label: '拼接与合成', count: 0 }, { label: '其他', count: 0 }] };
zero.trend = { ok: true, error: '', window_days: 14, start: '2026-12-20', end: '2027-01-02',
               total: 0, buckets: zero.trend.buckets.map(function (b) {
                 return { date: b.date, count: 0 };
               }) };
zero.review = { ok: true, error: '', total: 0, severe: 0, high: 0, medium: 0, reviewed: 0, stale: 0 };
zero.reports = { ok: true, error: '', pdfs: 0, attested: 0, legacy: 0 };
zero.api = { ok: true, error: '', period: '2027-01', active: 0, revoked: 0, used: 0, est_cost: 0.0 };
zero.batch = { ok: true, error: '', jobs: 0, active: 0, done: 0, interrupted: 0, failed_items: 0 };
zero.runtime = { ok: true, error: '', ready: 0, total: 0 };
zero.recent = { ok: true, error: '', items: [] };
renderOverview(zero);

expect(plainOf('dbKpisEmpty') === '还没有可汇总的数据：分析、复核、报告或密钥用量产生后会在这里出现。',
       'KPI 零态句：' + textOf('dbKpisEmpty'));
expect(__nodes.dbKpisEmpty.hidden === false, 'dbKpisEmpty 应显示');
expect(textOf('riskBarsEmpty').indexOf('还没有已记录风险档的分析：先在工作台分析一张图片，这里才会出现分布。') >= 0, '风险零态');
expect(__nodes.riskBarsEmpty.hidden === false, 'riskBarsEmpty 应显示');
expect(plainOf('trendBarsEmpty') === '近 14 天没有 analyze 事件记录（审计日志可能尚未生成，或事件已随轮转移出）。', '趋势零态');
expect(__nodes.trendBarsEmpty.hidden === false, 'trendBarsEmpty 应显示');
expect(plainOf('kernelBarsEmpty') === '还没有带内核记录的分析：分析过图片后这里会按实际使用的内核计数。', '内核零态');
expect(__nodes.kernelBarsEmpty.hidden === false, 'kernelBarsEmpty 应显示');
expect(plainOf('recentEmpty') === '还没有操作记录：上传、分析、复核或生成报告后，这里会列出最近 8 条。', '最近操作零态');
expect(__nodes.recentEmpty.hidden === false, 'recentEmpty 应显示');
expect(plainOf('cardReview') === '待复核队列为空。', '待复核卡零态：' + plainOf('cardReview'));
expect(plainOf('cardReports') === '还没有生成过报告。', '报告卡零态：' + plainOf('cardReports'));
expect(plainOf('cardApi') === '还没有 API 密钥记录。', '密钥卡零态：' + plainOf('cardApi'));
expect(plainOf('cardBatch') === '还没有批量送检记录。', '批次卡零态：' + plainOf('cardBatch'));
expect(plainOf('cardRuntime') === '暂未读到内核清单。', '内核就绪卡零态：' + plainOf('cardRuntime'));
expect(plainOf('cardReviewErr') === '', '零态不写错误位');
// KPI 6 格主值：0 或 ¥0.00
var cells = __nodes.dbKpis.children;
expect(cells.length === 6, 'KPI 应仍为 6 格');
var mains = [];
for (var k = 0; k < cells.length; k++) {
  var mainNode = cells[k].children[1];
  mains.push(mainNode.textContent);
}
expect(mains.join('|') === '0|0|0|0|0|¥0.00', 'KPI 主值应为 0 / ¥0.00：' + mains.join('|'));
finish();
"""


def _script(body: str) -> str:
    hooks = "[" + ", ".join("'%s'" % hook for hook in sorted(RENDER_HOSTS)) + "]"
    shim = _SHIM.replace("__HOOK_IDS__", hooks)
    return shim + "\n" + _render_slice() + "\n" + body


def test_node_render_ignores_poisoned_fields():
    node = _node_bin()
    if not node:
        pytest.skip("本机没有 Node，跳过渲染过滤可执行断言（静态白名单用例已过）")
    proc = subprocess.run([node], input=_script(_POISON_BODY), text=True,
                          capture_output=True, timeout=60)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert "OK" in proc.stdout


def test_node_render_degraded_block_only_affects_itself():
    node = _node_bin()
    if not node:
        pytest.skip("本机没有 Node，跳过降级渲染可执行断言（静态白名单用例已过）")
    proc = subprocess.run([node], input=_script(_DEGRADED_BODY), text=True,
                          capture_output=True, timeout=60)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert "OK" in proc.stdout


def test_node_render_zero_states():
    node = _node_bin()
    if not node:
        pytest.skip("本机没有 Node，跳过零态渲染可执行断言（静态白名单用例已过）")
    proc = subprocess.run([node], input=_script(_ZERO_BODY), text=True,
                          capture_output=True, timeout=60)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert "OK" in proc.stdout
