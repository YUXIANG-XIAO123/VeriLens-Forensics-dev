# -*- coding: utf-8 -*-
"""`/console`（API 控制台 · 内测）页面契约测试。

守五件事：
1. **自包含**：无外域资源、无站外链接、无框架字样、无 CDN/字体；
2. **体积与版本**：三份资产不超预算、`?v=` 两处相等且脚本 defer；
3. **结构**：六个区块 id 齐全、FAQ 恰好 9 条且默认全收起、关键钩子 id 都在；
4. **文案逐字**：PRD 的状态与错误句在位、上限数字与 `api_keys.MAX_ACTIVE_KEYS` 一致、
   套餐数字与 `/developers` 逐项一致、禁用词 0 命中；
5. **JS 纪律**：不拼 HTML、不落客户端存储、明文不落盘、金额常量不写第二套。

实现是「读文件 + 字符串/正则断言」，无浏览器依赖；路由用 `create_app().test_client()`。
"""
from __future__ import annotations

import html as html_lib
import re
from pathlib import Path

import pytest

from app.app import create_app
from app.services import api_keys

ROOT = Path(__file__).resolve().parents[1]
REVAMP = ROOT / "app" / "static" / "revamp"
PAGE = REVAMP / "console.html"
CSS = REVAMP / "console.css"
JS = REVAMP / "console.js"
DOCS_PAGE = REVAMP / "api_docs.html"
DOCS_CSS = REVAMP / "api_docs.css"

# 体积预算（架构 §5.5；JS 由 22KB 调到 26KB：2027-01 增量新增「删除已撤销记录」
# 的二态确认 + DELETE 请求 + 成功/失败回写，代码净增约 3KB；再由 26KB 调到 32KB：
# 2027-01-02 最后一轮新增「导出本月用量 CSV」——纯函数 buildUsageCsv（转义 + 防公式注入）
# + Blob 下载 + 可用性同步，净增约 3.7KB。不是压缩放水 —— 仍是 ES5 手写、无框架、无外链库、
# 无新依赖）
HTML_BUDGET = 46 * 1024
CSS_BUDGET = 20 * 1024
JS_BUDGET = 32 * 1024

# 禁用词（PRD §8 + 架构 §8.11）
FORBIDDEN = (
    "SLA", "99.9", "API Key", "不限量", "实时", "100%", "秒级", "毫秒级",
    "立即注册", "免费注册", "免费试用", "一键开通", "立即购买", "7×24",
    "司法认可", "已接入支付", "自动扣费", "自动计费", "可开票", "发票已开",
    "永久有效", "余额", "充值", "闭环", "比赛", "赛道", "答辩", "评委",
    "WorkBuddy",
)

# 页面状态 / 错误句（PRD §4.1，逐字；HTML 或 JS 中出现均算）
COPY_STRINGS = (
    "密钥已创建，明文只显示这一次",
    "关闭、刷新或离开本页后无法再次查看",
    "内测阶段 · 不产生费用，不扣款，非最终报价",
    "请先选择套餐。",
    "请填写密钥名称（1–32 个字符）。",
    "已有同名的启用密钥，换个名称，或先撤销旧的。",
    "启用中的密钥最多 10 把；请先撤销不用的再创建。",
    "密钥存储读取失败：文件损坏或不可读。",
    "已撤销：这把密钥立即失效，后续调用返回 401。",
    "这把密钥仍是启用状态，请重试。",
    "已复制",
    "复制失败，请手动选中文本复制",
    "我已保存，收起",
    "正在读取密钥列表…",
    "正在读取本月用量…",
    "还没有密钥。在上面创建第一把",
    "撤销中…",
    "确认撤销",
)

# 关键钩子 id（工程契约：测试与 JS 都按这些名）
HOOK_IDS = (
    "top", "overview", "create", "keys", "quickstart", "faq",
    "ovPeriod", "ovPeriodNote", "ovActive", "ovActiveNote", "ovUsed", "ovCost", "ovLive",
    "createForm", "keyName", "keyNote", "keyPlan", "createSubmit", "planHint",
    "errName", "errNote", "errPlan", "createAlert",
    "oncePanel", "onceTitle", "onceMeta", "onceSecret", "onceCopy", "onceMsg", "onceClose",
    "keysCount", "keysLive", "keysAlert", "actionMsg", "keysRetry", "keysEmpty", "keysWrap",
    "keysTable", "keysBody", "actionLive",
    "exportCsv", "exportLive",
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


# ------------------------------------------------------------------ 1..6 路由与自包含
def test_console_route_serves_page():
    """`GET /console` → 200 text/html，标题/版本号/关键锚点都在，且不用 `<base>`。"""
    resp = create_app().test_client().get("/console")
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    body = resp.get_data(as_text=True)
    for needle in ("API 控制台", "（内测）", "console.css?v=", "console.js?v="):
        assert needle in body, needle
    assert "/static/revamp/console.css?v=" in body
    assert "/static/revamp/console.js?v=" in body
    assert re.search(r"<script[^>]+defer[^>]+console\.js\?v=", body)
    assert "<base" not in body


def test_page_no_external_resources():
    """无外域资源：无 @import、无字体/图标 CDN、无外域 src / link。"""
    src = _page()
    for banned in ("@import", "fonts.googleapis", "fonts.gstatic", "jsdelivr", "unpkg",
                   "//cdn", "cdnjs"):
        assert banned not in src, banned
    assert not re.search(r'src="https?://', src)
    assert not re.search(r'<link[^>]+href="https?://', src)


def test_page_has_no_external_anchors():
    """站外 `<a>` 0 条（到 /developers、/workbench、/ 都是同源）。"""
    src = _page()
    externals = re.findall(r'<a\b[^>]*href="(https?:)?//[^"]*"', src)
    assert externals == [], externals
    for href in ("/developers", "/workbench", 'href="/"', "/console"):
        assert href in src or 'href="/"' in src, href


def test_page_has_no_framework_words():
    """无框架字样（vue / react / angular / jquery），无 `<form action>`、mailto、type=email。"""
    src = _page()
    assert not re.search(r"\b(vue|react|angular|jquery)\b", src, re.I)
    assert "<form" in src and "action=" not in src
    assert "mailto:" not in src
    assert 'type="email"' not in src


def test_page_single_img_brand_mark():
    """全页最多一张 `<img>`（品牌 mark，内联 SVG 备用），且带 alt / 尺寸。"""
    src = _page()
    assert src.count("<img") <= 1
    if "<img" in src:
        tag = re.search(r"<img[^>]*>", src).group(0)
        assert 'alt=""' in tag and "width=" in tag and "height=" in tag


def test_page_has_no_inline_script():
    """不写内联 `<script>`（交互全在 console.js；语法由 test_frontend_js_syntax 校验）。"""
    src = _page()
    assert not re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", src)


# ------------------------------------------------------------------ 7..9 版本与体积
def test_asset_versions_match():
    """CSS / JS 的 `?v=` 相等、非空，且脚本 defer。"""
    src = _page()
    css_v = re.search(r'console\.css\?v=([^"]+)"', src).group(1)
    js_v = re.search(r'console\.js\?v=([^"]+)"', src).group(1)
    assert css_v and js_v and css_v == js_v, (css_v, js_v)
    assert css_v == "20270102c"
    assert re.search(r"<script[^>]+defer[^>]+console\.js\?v=", src)


def test_asset_sizes_within_budget():
    """三份资产都不超体积预算。"""
    assert PAGE.stat().st_size <= HTML_BUDGET, PAGE.stat().st_size
    assert CSS.stat().st_size <= CSS_BUDGET, CSS.stat().st_size
    assert JS.stat().st_size <= JS_BUDGET, JS.stat().st_size


def test_css_tokens_match_api_docs():
    """独立样式表但令牌同名同值（与 /developers 同一套暗色品牌）。"""
    docs = _src(DOCS_CSS)
    page = _css()
    for token in ("--bg:#06080D", "--ink:#EDEEF2", "--dim:#8E96A8", "--blue:#4AABEA",
                  "--violet:#7B61FF", "--teal:#35E0C8", "--warn:#F5B355", "--panel:",
                  "--card:", "--mono:", "--serif:"):
        assert token in docs, token
        assert token in page, token
    # 独立样式表：不 import 别的文件（头部注释里说明「不引 api_docs.css」是文字，不算引用）
    assert "@import" not in page
    assert "revamp.css" not in page.split("*/", 1)[1]
    assert "api_docs.css" not in page.split("*/", 1)[1]


# ------------------------------------------------------------------ 10..14 结构
def test_section_ids_present_and_unique():
    """六个区块 id 齐全；全页 id 不重复。"""
    src = _page()
    ids = re.findall(r'\sid="([^"]+)"', src)
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    assert not dupes, dupes
    for slug in ("top", "overview", "create", "keys", "quickstart", "faq"):
        assert slug in ids, slug


def test_faq_has_nine_details_none_open():
    """FAQ 恰好 9 条 `<details class="faq__q">`；2027-01-02 起默认**全部收起**。"""
    src = _page()
    tags = re.findall(r'<details class="faq__q"[^>]*>', src)
    assert len(tags) == 9, len(tags)
    opened = [tag for tag in tags if re.search(r"\bopen\b", tag)]
    assert opened == [], opened


def test_noscript_fallback_is_present():
    """无 JS 时：不白屏，`<noscript>` 句与返回 /developers 的链接都在。"""
    src = _page()
    assert "<noscript>" in src
    assert "控制台需要 JavaScript" in src
    noscript = src[src.index("<noscript>") : src.index("</noscript>")]
    assert "/developers" in noscript


def test_js_hook_ids_all_present():
    """JS 依赖的钩子 id 在 HTML 里一个不少（改 id 忘改 JS 会静默失效）。"""
    ids = set(re.findall(r'\sid="([^"]+)"', _page()))
    missing = sorted(set(HOOK_IDS) - ids)
    assert not missing, missing


def test_hero_note_and_ctas():
    """首屏（2027-01-02 精简）：一句话副标题 + 一行灰色 meta（无黄框）＋ 唯一的「创建密钥」按钮。

    - 黄框 `.ietp` 已删；「内测阶段」这句事实仍要看得见（改成一行小字 `.hero__meta`）——
      内测不扣款 / 预估费用（示意）非账单的口径一句不少；
    - CTA 只剩 `#create`：`API 说明 →`、`工作台 →` 两个入口已删（控制台可从 API 说明页的 CTA 进）。
    """
    src = _page()
    hero = src[src.index('id="top"') : src.index('id="overview"')]
    assert "ietp" not in hero and "ietp" not in _css()
    assert 'class="hero__meta"' in hero
    assert "内测阶段 · 不产生费用，不扣款，非最终报价" in hero
    assert 'href="#create"' in hero
    assert 'href="/developers"' not in hero and 'href="/workbench"' not in hero
    assert hero.count("<a ") == 1


def test_topbar_back_link_only():
    """2027-01-02 全站统一：顶栏与另外四页同一份 markup —— 品牌 + 唯一的「← 返回」（回封面 /）。"""
    src = _page()
    header = src[src.index('<header class="rv-topbar">') : src.index("</header>")]
    assert header.count("<a ") == 1 and header.count("</a>") == 1
    assert '<a class="rv-topbar__back" href="/" aria-label="返回主页">← 返回</a>' in header
    assert "mark_d1.svg" in header and "明鉴" in header and "API 控制台" in header
    assert 'class="nav"' not in src and "nav__" not in src


def test_quickstart_tabs_and_base_placeholder():
    """快速接入：3 个 tab / 3 个面板 / `__BASE__` 占位（运行时注入）＋ 两条提醒。"""
    src = _page()
    assert src.count('role="tab"') == 3
    assert src.count('role="tabpanel"') == 3
    assert src.count('data-copy-code') == 3
    assert src.count("__BASE__") >= 3
    assert "location.origin" in _js()
    for note in ("把 <code>vlk_你的密钥</code> 换成创建时复制的那一串，仅放在请求头；",
                 "不要写进代码仓库或聊天记录"):
        assert note in src, note
    # 2027-01-02：三条提醒合并成一条，且不再指仓库路径（只留 API 说明链接）
    assert "<code>docs/API接入指南.md</code>" not in src


def test_console_does_not_claim_public_api_number():
    """`/console` 不宣称自己是第 23 条接口（管理接口不进 /developers 的 22 条）。"""
    text = _visible_text(_page())
    assert "22 条" not in text
    assert "23 条" not in text


# ------------------------------------------------------------------ 15..18 文案逐字
def test_key_copy_strings_present():
    """PRD §4.1 的关键句（一次性面板 / 校验 / 存储损坏 / 撤销 / 复制）逐字在位。"""
    blob = _combined_copy()
    missing = [s for s in COPY_STRINGS if s not in blob]
    assert not missing, missing


def test_max_active_constant_matches_copy():
    """文案里的上限数字与 `api_keys.MAX_ACTIVE_KEYS` 一致（常量改了文案忘改就红）。"""
    blob = _combined_copy()
    assert str(api_keys.MAX_ACTIVE_KEYS) in blob
    assert "最多 %d 把" % api_keys.MAX_ACTIVE_KEYS in blob


def test_plan_numbers_match_api_docs():
    """套餐数字与 `/developers` 逐项一致（D3）：500 / 1,000 / 5,000 / 30,000 / 0.35 / 0.25 /
    10,000 / 60,000 两页都在。"""
    console = _page()
    docs = _src(DOCS_PAGE)
    for needle in ("500 次", "1,000 次", "5,000 次", "30,000 次",
                   "¥0.35/次", "¥0.25/次", "10,000 次", "60,000 次"):
        assert needle in console, needle
    for needle in ("500", "5,000", "30,000", "0.35", "0.25"):
        assert needle in docs, needle
    # 私有化不可签发：下拉里没有 private
    assert 'value="private"' not in console


def test_forbidden_words_absent():
    """可见文本 0 禁用词（不承诺支付/发票/账号/可用性，不给日期）。"""
    text = _visible_text(_page())
    hits = [word for word in FORBIDDEN if word in text]
    assert not hits, hits


def test_fee_copy_states_no_charge():
    """费用口径：要出现「只算，不收」「不是账单」「不是报价」。"""
    text = _visible_text(_page())
    for needle in ("只算，不收", "不产生费用", "不扣款", "不出账", "不是账单", "不是报价"):
        assert needle in text, needle
    assert "预估费用（示意）" in text


# ------------------------------------------------------------------ 19..22 JS 纪律
def test_js_has_no_html_injection():
    """不拼 HTML：不出现 innerHTML / insertAdjacentHTML / document.write。"""
    js = _js()
    for banned in ("innerHTML", "insertAdjacentHTML", "document.write", "outerHTML"):
        assert banned not in js, banned


def test_js_does_not_persist_secrets():
    """不落客户端存储：localStorage / sessionStorage / document.cookie / replaceState 都没有。"""
    js = _js()
    for banned in ("localStorage", "sessionStorage", "document.cookie",
                   "history.replaceState", "history.pushState"):
        assert banned not in js, banned


def test_js_uses_text_and_same_origin_helpers():
    """动态文本走 textContent；请求带 same-origin 凭证；复制有 execCommand 回退。"""
    js = _js()
    for needle in ("textContent", "navigator.clipboard", "execCommand", "removeChild",
                   "credentials", "same-origin", "est_cost", "fmtMoney2"):
        assert needle in js, needle


def test_js_has_no_second_set_of_price_constants():
    """金额只由后端算：JS 里不得出现费率 / 额度常量（0.35 / 0.25 / 6000 / 30000 / 60000 / 5000）。"""
    js = _js()
    for banned in ("0.35", "0.25", "6000", "30000", "60000", "5000"):
        assert banned not in js, banned


# ------------------------------------------------------------------ 23..25 样式可用性
def test_css_focus_and_no_outline_suppression():
    """焦点可见（:focus-visible 有 outline），不得 outline:none；不给 body 加 overflow:hidden。"""
    css = _css()
    assert ":focus-visible" in css
    assert "outline:none" not in css.replace(" ", "")
    assert "overflow:hidden" not in css.split("body::before")[1].split("}")[0]
    assert "@media (prefers-reduced-motion:no-preference)" in css


def test_css_mobile_card_layout_rules():
    """移动端（≤860）：表格头隐藏、行成卡片、概览 2 列、控件最小 40px。"""
    css = _css()
    assert "@media (max-width:860px)" in css
    mobile = css[css.index("@media (max-width:860px)") :]
    assert "thead{display:none}" in mobile
    assert "grid-template-columns:repeat(2,minmax(0,1fr))" in mobile
    assert "min-height:44px" in mobile
    assert "overflow-x:auto" in css            # 桌面兜底
    assert "table-layout:fixed" in css         # 1440 下 7 列不横滚


# ------------------------------------------------------------------ 26..28 QA 回归（I-01 / I-03）
def test_css_usage_bar_visible_in_card_layout():
    """QA I-01 回归：卡片态 `.c4` 必须 stretch 且 `.bar` 宽 100%。

    原缺陷：卡片态 `.keytbl td{align-items:flex-start}` 让空的 `.bar`（没有固有宽度）
    在 flex 列里收缩成 **0px**，进度条整条看不见（768 / 390 / 360 都中）。
    """
    css = _css()
    mobile = css[css.index("@media (max-width:860px)") :]
    assert re.search(r"\.keytbl \.c4\{[^}]*align-items:stretch", mobile), \
        "卡片态 .c4 必须 align-items:stretch"
    assert re.search(r"\.keytbl \.c4 \.bar\{[^}]*width:100%", mobile), \
        "卡片态 .bar 必须显式 width:100%"
    # 表头里其他列仍保持左对齐起头（不要把 stretch 撒到 .c3 / .c6）
    assert re.search(r"\.keytbl \.c6\{[^}]*align-items:flex-end", mobile)


def test_css_usage_column_wide_enough_for_five_digits():
    """QA I-03 回归：桌面「本月用量」列固定 ≥200px（5 位数 + （超出 N） 不折行）。"""
    css = _css()
    found = re.search(r"\.keytbl \.c4\{width:(\d+)px\}", css)
    assert found, "缺少 .keytbl .c4 的固定列宽（不然 1440 下会被压到 160px 折行）"
    assert int(found.group(1)) >= 200, found.group(1)


def test_css_fixed_columns_still_fit_content_width():
    """列宽改成固定 px 后，剩余给 c1（名称）的空间仍足够（1440 下 ≥ 240px）且总宽 < 容器。

    容器：页面 max-width 1200 − 两侧 padding 40×2 = 1120；表格边框 2px。
    """
    css = _css()
    widths = {name: int(px) for name, px in
              re.findall(r"\.keytbl \.(c[2-7])\{width:(\d+)px\}", css)}
    assert set(widths) == {"c2", "c3", "c4", "c5", "c6", "c7"}, widths
    total_fixed = sum(widths.values())
    assert total_fixed <= 860, total_fixed                 # 留给 c1 至少 ~260px
    assert re.search(r"\.keytbl \.c1\{width:auto\}", css)
    assert ".keytbl{width:100%;border-collapse:collapse;table-layout:fixed;min-width:900px}" in css


def test_thead_cells_carry_column_classes():
    """列宽真的会生效：table-layout:fixed 按**首行**取列宽，所以 thead 的 th 必须带 c1..c7。

    只给 tbody 的 td 加类名时，浏览器会把 7 列等分成 160px（QA I-03 的实测原因）：
    CSS 规则在、类名在、但规则命中的是 td —— 固定布局根本不吃这一行。
    """
    src = _page()
    head = src[src.index("<thead>") : src.index("</thead>")]
    classes = re.findall(r'<th scope="col" class="(c[1-7])">', head)
    assert classes == ["c1", "c2", "c3", "c4", "c5", "c6", "c7"], classes
    # JS 渲染的 tbody 单元格同名同类（两边都齐，列宽与卡片 data-label 才对得上）
    for name in ("c1", "c2", "c3", "c4", "c5", "c6", "c7"):
        assert "cell('%s'" % name in _js(), name


# ------------------------------------------------------------------ 29..32 删除已撤销记录（2027-01 增量）
def _js_slice(start_marker: str, end_marker: str) -> str:
    """取 JS 源码里 `[start_marker, end_marker)` 这一段（函数体级断言用）。"""
    js = _js()
    start = js.index(start_marker)
    end = js.index(end_marker, start)
    return js[start:end]


def test_delete_action_copy_is_present():
    """删除按钮 / 二态确认 / 结果提示的文案逐字在位（JS 或 HTML 均算）。"""
    blob = _combined_copy()
    for needle in ("删除", "确认删除", "删除中…", "删除失败：", "已删除：",
                   "删除后这条记录与它的当月用量一并移除、不可恢复",
                   "启用中的密钥需先撤销才能删除"):
        assert needle in blob, needle
    # 列表下的 note 压成一句（删除语义保留在按钮/确认与 FAQ 里）
    assert "密钥只保存哈希，明文只在创建时显示一次；启用中的密钥需先撤销才能删除。" in _page()
    # 既有「只存哈希 / 明文只显示一次」的说明不能被改没
    for keep in ("密钥只保存哈希", "关闭、刷新或离开本页后无法再次查看"):
        assert keep in blob, keep


def test_delete_only_built_for_revoked_rows():
    """已撤销行才有删除入口；启用中的行只渲染「撤销」，分支里不出现任何删除按钮。"""
    delete_block = _js_slice("function deleteButtons(", "function actionButtons(")
    action_block = _js_slice("function actionButtons(", "function rowOf(")

    # 删除按钮集中在 deleteButtons 里构造：三态文案 + danger 样式 + 独立 data-act
    for needle in ("'删除'", "'确认删除'", "'删除中…'", "'btn-ghost is-danger'",
                   "'del-ask'", "'del-confirm'", "'del-cancel'", "'取消'"):
        assert needle in delete_block, needle
    # 启用中的行分支：只有撤销（ask / confirm / cancel），没有任何删除入口
    assert "item.state !== 'active'" in action_block and "deleteButtons" in action_block
    assert "'del-ask'" not in action_block and "'del-confirm'" not in action_block
    assert "'撤销'" in action_block and "'确认撤销'" in action_block
    assert action_block.count("is-danger") == 1, "启用中行只有确认撤销这一颗 danger 按钮"


def test_delete_uses_http_delete_and_refreshes_lists():
    """删除走 `DELETE /api/console/keys/<id>`；成功后重新拉列表与概览，失败给中文原因。"""
    js = _js()
    assert "method: 'DELETE'" in js
    assert "apiDelete(API + '/' + encodeURIComponent(keyId))" in js

    do_delete = _js_slice("function doDelete(", "function initList(")
    assert "refreshAll()" in do_delete              # 行消失 + 概览计数/用量/费用刷新
    assert do_delete.count("renderList()") >= 2     # 在途中/失败后都回写列表
    assert "failText('删除失败：'" in do_delete      # 失败用后端的中文 message（单句号）
    assert "showActionError(" in do_delete          # 失败提示可见 + 播报
    assert "删除失败：" in do_delete

    # 删除确认态的 data-act 必须在点击分发里接上，Esc 也能取消
    init_list = _js_slice("function initList(", "/* ── 6.")
    for act in ("del-ask", "del-cancel", "del-confirm"):
        assert act in init_list, act
    assert "state.delPendingId = null" in init_list
    assert "Escape" in init_list


def test_delete_css_uses_existing_classes_and_mobile_rules():
    """不新增样式块：删除按钮复用 .btn-ghost / .is-danger 与移动端满宽规则。"""
    css = _css()
    assert ".btn-ghost.is-danger" in css
    mobile = css[css.index("@media (max-width:860px)") :]
    assert ".keytbl .c7 .btn-ghost" in mobile and "width:100%" in mobile
    # 列宽与表头列类不受影响：c7 仍固定 px 且 thead 带 c1..c7
    assert re.search(r"\.keytbl \.c7\{width:(\d+)px\}", css)
    head = _page()[_page().index("<thead>") : _page().index("</thead>")]
    assert 'class="c7"' in head


# ------------------------------------------------------------------ 33..34 QA 复检：失败提示可见 + 单句号
def test_action_error_is_visible_not_only_sr_only():
    """QA 复检：撤销/删除失败不能只写进 sr-only 的 #actionLive —— 列表上方要有可见错误行。

    可见错误行 #actionMsg 复用 `.field__err`（`:empty` 时隐藏，无新增 CSS 块），
    位于「我的密钥」区块、表格之前：1440 与 390 都看得见且不会破版/横滚。
    """
    src = _page()
    assert '<p class="field__err" id="actionMsg" role="alert"></p>' in src
    keys_sec = src[src.index('id="keys"') : src.index('id="quickstart"')]
    assert 'id="keysAlert"' in keys_sec and 'id="actionMsg"' in keys_sec
    assert keys_sec.index('id="keysAlert"') < keys_sec.index('id="actionMsg"')
    assert keys_sec.index('id="actionMsg"') < keys_sec.index('class="tableWrap"')
    assert ".field__err:empty{display:none}" in _css()

    # JS：失败两路同时写（可见行 + aria-live 播报）；成功后清掉可见行
    helpers = _js_slice("function showActionError(", "/* ── 状态 ──")
    assert "id('actionMsg'), text" in helpers
    assert "id('actionLive'), text" in helpers
    assert "function clearActionError(" in helpers and "id('actionMsg'), ''" in helpers

    revoke_block = _js_slice("function doRevoke(", "function doDelete(")
    delete_block = _js_slice("function doDelete(", "function initList(")
    for block in (revoke_block, delete_block):
        assert block.count("showActionError(") >= 2, "响应失败与网络失败两路都要给可见提示"
        assert "clearActionError();" in block, "成功后要清掉上一次的可见错误"
    assert "id('actionLive'), '撤销失败" not in _js()
    assert "id('actionLive'), '删除失败" not in _js()
    assert "clearActionError();" in _js_slice("function refreshAll(", "/* ── 入口 ──")
    assert "clearActionError();" in _js_slice("function setCorrupt(", "function loadFailed(")


def test_failure_sentence_never_doubles_full_stop():
    """QA 复检：后端 message 自带「。」时，失败句不许拼成「。。」（Node 真跑 failText）。"""
    import os
    import shutil
    import subprocess

    js = _js()
    assert "function stripEnd(" in js and "function failText(" in js
    assert "msgOf(res, '服务暂时不可用') + '。" not in js
    assert "failText('创建失败：'" in js
    assert "failText('撤销失败：'" in js
    assert "failText('删除失败：'" in js

    node = None
    for name in ("node", "node.exe"):
        node = shutil.which(name)
        if node:
            break
    if not node:
        for cand in (r"F:/node/node.exe", r"C:/Program Files/nodejs/node.exe",
                     "/usr/bin/node", "/usr/local/bin/node"):
            if os.path.isfile(cand):
                node = cand
                break
    if not node:
        pytest.skip("本机没有 Node，跳过可执行断言（结构断言已过）")

    block = _js_slice("function msgOf(", "/* ── 状态 ──")
    script = block + r"""
var cases = [
  [failText('删除失败：', {body: {message: '密钥不存在（可能已被删除）。'}}, '这条记录仍在列表里，请重试。'),
   '删除失败：密钥不存在（可能已被删除）。这条记录仍在列表里，请重试。'],
  [failText('撤销失败：', {body: {message: '密钥存储不可用：文件损坏或不可读，原文件未被改动。'}}, '这把密钥仍是启用状态，请重试。'),
   '撤销失败：密钥存储不可用：文件损坏或不可读，原文件未被改动。这把密钥仍是启用状态，请重试。'],
  [failText('创建失败：', {body: {message: '已有同名的启用密钥。'}}, '密钥没有生成，请重试。'),
   '创建失败：已有同名的启用密钥。密钥没有生成，请重试。'],
  [failText('删除失败：', {body: {}}, '这条记录仍在列表里，请重试。'),
   '删除失败：服务暂时不可用。这条记录仍在列表里，请重试。'],
  [failText('删除失败：', {body: {message: '只有标点。。。'}}, '这条记录仍在列表里，请重试。'),
   '删除失败：只有标点。这条记录仍在列表里，请重试。']
];
for (var i = 0; i < cases.length; i++) {
  var got = cases[i][0], want = cases[i][1];
  if (got !== want) { console.error('CASE ' + i + ' got: ' + got); process.exit(2); }
  if (got.indexOf('。。') >= 0) { console.error('DOUBLE FULL STOP: ' + got); process.exit(3); }
}
console.log('OK');
"""
    proc = subprocess.run([node], input=script, text=True, capture_output=True, timeout=60)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert "OK" in proc.stdout


# ------------------------------------------------------------------ 29..33 导出本月用量 CSV（2027-01-02 最后一轮）
CSV_HEAD = ("账期,密钥名称,密钥前缀,套餐,状态,本月已计次数,本月额度,放行上限,"
            "最近使用,预估费用（示意，非账单）")


def test_export_toolbar_present_and_disabled_by_default():
    """`#keys` 区块里有一行工具栏：导出按钮（默认 disabled）+ 播报位；文案与 title 逐字。"""
    src = _page()
    bar = src[src.index('<div class="keys__bar">'): src.index("</div>", src.index('<div class="keys__bar">'))]
    assert 'id="exportCsv"' in bar
    assert 'class="btn-ghost"' in bar and 'type="button"' in bar
    assert ">导出本月用量 CSV</button>" in bar
    assert " disabled" in bar, "没数据/没加载完时按钮必须默认禁用"
    assert 'title="还没有可导出的密钥"' in bar
    assert 'id="exportLive"' in bar
    live = re.search(r'<span[^>]*id="exportLive"[^>]*>', bar).group(0)
    assert 'role="status"' in live and 'aria-live="polite"' in live
    # 位置：密钥区、#keysCount 之后、列表状态句之前
    keys = src[src.index('id="keys"') : src.index('id="quickstart"')]
    assert keys.index('id="keysCount"') < keys.index('class="keys__bar"') < keys.index('id="keysLive"')
    # 不新增解释性长文案：工具栏里只有按钮 + 播报位，没有第二个 <p>
    assert "<p" not in bar


def test_export_css_toolbar_is_one_line_and_wraps_on_mobile():
    """工具栏一行（按钮不截断文字）；≤860 竖排整宽、播放位居中，390 不溢出。"""
    css = _css()
    assert ".keys__bar{display:flex;align-items:center;gap:10px 14px;flex-wrap:wrap;" in css
    assert ".keys__bar .btn-ghost{white-space:nowrap}" in css
    mobile = css[css.index("@media (max-width:860px)") :]
    assert ".keys__bar{flex-direction:column;align-items:stretch;gap:8px}" in mobile
    assert ".keys__bar .btn-ghost{width:100%;min-height:44px}" in mobile


def test_export_js_has_bom_crlf_columns_and_download():
    """JS 侧：BOM、CRLF、列名逐字、转义 + 防公式注入、Blob + createObjectURL + download、文件名。"""
    js = _js()
    for needle in ("var CSV_BOM = '\\uFEFF';", "var CSV_CRLF = '\\r\\n';",
                   "var CSV_MIME = 'text/csv;charset=utf-8';",
                   "function buildUsageCsv(keys, period)",
                   "var CSV_FORMULA_HEAD = /^[=+\\-@\\t\\r]/;",
                   'text.split(\'"\').join(\'""\')',
                   "new Blob([CSV_BOM + text], { type: CSV_MIME })",
                   "W.URL.createObjectURL(blob)", "a.download = filename",
                   "verilens-用量-示意非账单-", "a.style.display = 'none'",
                   "MSG.expDoneHead + fmtInt(count) + MSG.expDoneTail"):
        assert needle in js, needle
    for col in ("账期", "密钥名称", "密钥前缀", "套餐", "状态", "本月已计次数", "本月额度",
                "放行上限", "最近使用", "预估费用（示意，非账单）"):
        assert "'%s'" % col in js, col
    # 播报句与按钮 title
    assert "expDoneHead: '已导出：'" in js
    assert "expDoneTail: ' 把密钥（示意数据，非账单）。'" in js
    assert "expTitle: '导出当前列表与本月用量（示意，非账单）'" in js
    # 不改后端：导出这一块不碰网络（整份 JS 里 fetch 只出现在 apiGet / apiPost / apiDelete）
    export_block = _js_slice("var CSV_BOM", "function csvBlob(")
    assert "fetch(" not in export_block and "XMLHttpRequest" not in export_block
    assert "apiGet(" not in export_block and "apiPost(" not in export_block
    assert js.count("fetch(") == 3, js.count("fetch(")


def test_export_button_enable_condition_follows_keys():
    """按钮可用性只看本地快照：已加载 + 非损坏 + keys 非空；三处同步（列表渲染 / 损坏 / 失败）。"""
    js = _js()
    can = _js_slice("function canExportCsv(", "function syncExportButton(")
    assert "state.loaded" in can and "state.corrupt" in can
    assert "state.keys.length > 0" in can
    sync = _js_slice("function syncExportButton(", "function csvBlob(")
    assert "btn.disabled = !ok" in sync
    assert "MSG.expTitle" in sync and "MSG.expEmpty" in sync and "MSG.expCorrupt" in sync
    # 渲染列表 / 损坏态 / 读取失败 三处都会重算按钮状态
    assert "syncExportButton();" in _js_slice("function renderList(", "function focusAct(")
    assert "syncExportButton();" in _js_slice("function setCorrupt(", "function loadFailed(")
    assert "syncExportButton();" in _js_slice("function loadFailed(", "/* ── 8.")
    # 入口接上
    assert "safe('exportCsv', initExport);" in _js_slice("function boot(", "if (D.readyState")
    # 点击时才判一次可用性（防止键盘 / 旧状态点出来空导出）
    handler = _js_slice("function onExportCsv(", "function initExport(")
    assert "if (!canExportCsv()) { syncExportButton(); return; }" in handler


def test_node_build_usage_csv_rows_escaping_and_formula_guard():
    """Node 真跑 `buildUsageCsv`：两行成表、转义、防公式注入、从未使用、金额两位、空列表、文件名。"""
    import os
    import shutil
    import subprocess

    node = None
    for name in ("node", "node.exe"):
        node = shutil.which(name)
        if node:
            break
    if not node:
        for cand in (r"F:/node/node.exe", r"C:/Program Files/nodejs/node.exe",
                     "/usr/bin/node", "/usr/local/bin/node"):
            if os.path.isfile(cand):
                node = cand
                break
    if not node:
        pytest.skip("本机没有 Node，跳过 CSV 构建可执行断言（结构断言已过）")

    block = _js_slice("var CSV_BOM", "function csvBlob(")
    script = "var MSG = { never: '从未使用' };\n" + block + r"""
var HEAD = '""" + CSV_HEAD + r"""';
function eq(got, want, tag) {
  if (got !== want) { console.error(tag + ' got=' + JSON.stringify(got) + ' want=' + JSON.stringify(want)); process.exit(2); }
}
// ① 正常两行：一把启用（有用量）、一把已撤销（从未使用）
var two = buildUsageCsv([
  { name: '理赔审核', prefix: 'vlk_ab12cd34', plan_name: '团队版', state: 'active',
    used: 12, quota: 5000, hard_cap: 10000, last_used_at: '2027-01-02 21:00:00', est_cost: 0.5 },
  { name: '联调', prefix: 'vlk_ef56gh78', plan_name: '内测邀请', state: 'revoked',
    used: 0, quota: 500, hard_cap: 500, last_used_at: null, est_cost: 0 }
], '2027-01');
var rows = two.split('\r\n');
eq(rows[0], HEAD, 'HEADER');
eq(rows[1], '2027-01,理赔审核,vlk_ab12cd34,团队版,启用,12,5000,10000,2027-01-02 21:00:00,0.50', 'ROW1');
eq(rows[2], '2027-01,联调,vlk_ef56gh78,内测邀请,已撤销,0,500,500,从未使用,0.00', 'ROW2');
eq(rows.length, 4, 'TAIL');            // 末行以 CRLF 收尾 → 最后一段是空串
eq(rows[3], '', 'CRLF-END');
eq(two.indexOf('\r\n'), two.indexOf('\n') - 1, 'CRLF');   // 换行是 CRLF 不是裸 LF

// ② 转义：逗号 / 引号 / 换行 → 双引号包裹 + 引号翻倍
var tricky = buildUsageCsv([{ name: '逗号,引号"与\n换行', prefix: 'vlk_x', plan_name: '团队版',
  state: 'active', used: 1, quota: 5000, hard_cap: 10000, last_used_at: null,
  est_cost: 1.005 }], '2027-01');
eq(tricky.split('\r\n')[1],
   '2027-01,"逗号,引号""与\n换行",vlk_x,团队版,启用,1,5000,10000,从未使用,1.00', 'ESCAPE');

// ③ 防公式注入：= + - @ Tab CR 开头前置单引号（前置发生在加引号之前）
eq(csvCell('=SUM(A1)'), "'=SUM(A1)", 'F-=');
eq(csvCell('+1'), "'+1", 'F-+');
eq(csvCell('-1'), "'-1", 'F--');
eq(csvCell('@cmd'), "'@cmd", 'F-@');
eq(csvCell('\tX'), "'\tX", 'F-TAB');
eq(csvCell('\rX'), '"\'\rX"', 'F-CR');      // 以 CR 开头 → 先前置 '，再因含 CR 加引号
eq(csvCell('正常'), '正常', 'F-OK');
eq(csvCell(null), '', 'NULL');
// 走整表也生效
var evil = buildUsageCsv([{ name: '=1+1', prefix: 'vlk_e', plan_name: '@p', state: 'active',
  used: 0, quota: 0, hard_cap: 500, last_used_at: null, est_cost: 1 }], '');
eq(evil.split('\r\n')[1], "当月,'=1+1,vlk_e,'@p,启用,0,0,500,从未使用,1.00", 'EVIL');
eq(evil.split('\r\n')[0], HEAD, 'EMPTY-PERIOD-HEAD');

// ④ 空列表 / 缺字段：空列表只回表头一行；缺 hard_cap 回落 quota；金额两位小数
eq(buildUsageCsv([], '2027-01'), HEAD + '\r\n', 'EMPTY-LIST');
var sparse = buildUsageCsv([{ name: '只有名字' }], '2027-01');
eq(sparse.split('\r\n')[1], '2027-01,只有名字,,,已撤销,0,0,0,从未使用,0.00', 'SPARSE');
eq(buildUsageCsv(null, '2027-01'), HEAD + '\r\n', 'NULL-LIST');

// ⑤ 文件名：含「用量」「示意非账单」与账期；空账期回落「当月」
eq(csvFileName('2027-01'), 'verilens-用量-示意非账单-2027-01.csv', 'NAME');
eq(csvFileName(''), 'verilens-用量-示意非账单-当月.csv', 'NAME-EMPTY');
console.log('OK');
"""
    proc = subprocess.run([node], input=script, text=True, capture_output=True, timeout=60)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert "OK" in proc.stdout
