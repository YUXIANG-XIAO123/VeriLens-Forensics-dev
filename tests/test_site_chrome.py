# -*- coding: utf-8 -*-
"""全站界面统一（2027-01-02）的跨页契约：一份 markup 管五页、一套尺寸管五页。

守五件事（对应 uifix 规格 §五）：

1. **同一份顶栏**：`/dashboard`、`/verify`、`/console`、`/batch`、`/developers` 五个功能页
   的 `<header class="rv-topbar">` 结构完全一致 —— 品牌（46px mark + 明鉴 + 页面副标题）
   + spacer + 唯一的 `<a class="rv-topbar__back" href="/">← 返回</a>`；
   `db-nav / vf-nav / bt-nav / nav__links / class="nav"` 这些「每页一套导航」的残留清零。
2. **同一套尺寸 + 同一套几何**：`revamp.css`（看板/核验/批量 + 工作台/报告）、`console.css`、
   `api_docs.css` 三份独立样式表里的顶栏规格逐项等值（logo 46px、明鉴 32px、副标 12px、返回按钮
   40px 高 / 999px 圆角 / 左右 18px / 13px 字），且**所有同名规则**都只能是这个值（不许留 40px / 1.75rem /
   26px 这类收口或移动端缩小）；顶栏几何容器 `.rv-wrap` 也必须三份等值（min(1560px,100%) + 左右 22px
   + `scrollbar-gutter:stable both-edges`），否则切页顶栏会左右跳。
   字号一律写 px 而不是 rem —— 远端 `html` 字号基准不同（16px / 15px / 15px），同一个 `2rem` 会渲染成
   32px 与 30px。
3. **封面只留 3 个入口**：`cover.html` 顶部只有品牌（无 `<nav>`、无链接），下方 CTA 恰 3 条，
   href 精确等于 `["/workbench", "/batch", "/developers"]`；封面不再出现 /verify /dashboard /console。
4. **可达性不倒退**：工作台顶栏 → 看板 / 批量送检（+ 核验）；报告页 → 核验；API 说明 → 控制台。
5. **解释性长文案 0 命中** + **FAQ 默认全收起** + **四页不再出现「口径：」**：
   用户只看结果；机制解释要么删掉，要么离开首屏（折叠进 FAQ）。

实现是「读文件 + 字符串 / 正则断言」，无浏览器依赖；页面级的细粒度断言仍在各自的
`test_*_page_contract.py` 里，本文件只锁「跨页一致」这一层。
"""
from __future__ import annotations

import html as html_lib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REVAMP = ROOT / "app" / "static" / "revamp"

# 功能页 = 顶栏只留「← 返回」的五个页面；第二列是该页的副标题（与品牌同排）
FUNCTION_PAGES = (
    ("dashboard.html", "运营看板", "dashboard.js"),
    ("verify.html", "报告核验", "verify.js"),
    ("console.html", "API 控制台", "console.js"),
    ("batch.html", "批量送检", "batch.js"),
    ("api_docs.html", "API 说明", "api_docs.js"),
)

BACK_ANCHOR = '<a class="rv-topbar__back" href="/" aria-label="返回主页">← 返回</a>'
LEGACY_NAV_MARKS = ('db-nav', 'vf-nav', 'bt-nav', 'nav__links', 'class="nav"')

# 顶栏尺寸：三份样式表必须逐项等值。
# 字号一律写 px：两份独立样式表的 `html` 字号基准不同（工作台/看板一套 16px、控制台/说明一套
# 15px），同一个 `2rem` 会渲染成 32px 与 30px，按钮宽 82 与 78.16 —— 实测顶栏「跳尺寸」就是这么来的。
BACK_RULE = {"height": "40px", "border-radius": "999px", "padding": "0 18px",
             "font-size": "13px"}
# 字族只要求「都显式写死同一套系统栈」：逗号后有没有空格不影响渲染
BACK_FONT_ATOMS = ("-apple-system", '"Segoe UI"', '"Microsoft YaHei"', "sans-serif")

# 被删掉的解释性长文案（0 命中；页面 HTML 与对应 JS 一起查）
KILLED_COPY = (
    ("dashboard.html", "这是运营参考页"),
    ("dashboard.html", "口径：按每个存证文件在档案里"),
    ("dashboard.html", "口径：按日统计本机审计日志"),
    ("dashboard.html", "口径：以下五块分别读自"),
    ("dashboard.html", "口径与边界"),
    ("dashboard.html", "页面打开时读一次快照"),
    ("verify.html", "能证明的：这份报告"),
    ("verify.html", "能证明什么，不能证明什么"),
    ("verify.html", "输入报告编号，看本系统保存的存证记录"),
    ("verify.html", "报告编号是可以分享的"),
    ("verify.html", "不上传 PDF 也能查"),
    ("verify.html", "未选择文件（只核对编号，不比对文件）"),
    ("verify.js", "逐字节相同（SHA-256 一致）"),
    ("verify.js", "编号应形如"),
    ("verify.js", "这只能说明你手里的文件与生成时存证的那一份相同"),
    ("batch.html", "批量只是把单张分析逐张跑一遍"),
    ("batch.html", "批量的口径"),
    ("batch.html", "05 / 口径"),
    ("batch.html", "批量送检 · 工作台能力"),
    ("batch.html", "CSV 为 UTF-8（带 BOM），Excel 可直接打开不乱码"),
    ("batch.js", "还需约 {a}–{b} 秒"),
    ("batch.js", "（仅供参考）"),
    ("console.html", "内测阶段：以下套餐额度仅用于功能验证与演示"),
    ("console.html", "密钥只放请求头：不要写进 URL"),
    ("console.html", "密钥与额度的口径"),
    ("console.html", "docs/API接入指南.md"),
    ("console.html", "预估费用 = 各密钥所属套餐的月费"),
    ("console.html", "名称和用途只是给你自己看的标记"),
    ("console.html", "不产生费用。</option>"),
)


def _read(name: str) -> str:
    return (REVAMP / name).read_text(encoding="utf-8")


def _header(src: str) -> str:
    start = src.index('<header class="rv-topbar">')
    return src[start: src.index("</header>", start) + len("</header>")]


def _no_comments(text: str) -> str:
    """去掉 HTML 注释与 JS 注释（注释里说到「口径：」不算用户可见文案）。"""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"(?m)^\s*//.*$", " ", text)
    return text


def _visible(text: str) -> str:
    text = re.sub(r"<style\b.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<script\b.*?</script>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return html_lib.unescape(text)


def _rules(css: str, selector: str) -> list:
    """同名选择器的**全部**规则（跨媒体查询），按出现顺序。"""
    out = []
    for found in re.finditer(r"(?m)(?:^|[}{,])\s*%s\s*\{([^{}]*)\}" % re.escape(selector), css):
        rule = {}
        for part in found.group(1).split(";"):
            if ":" not in part:
                continue
            prop, value = part.split(":", 1)
            rule[prop.strip()] = re.sub(r"\s+", " ", value).strip()
        out.append(rule)
    return out


def _rule(css: str, selector: str) -> dict:
    """取出某个选择器的第一条规则，返回去空白的 `属性 -> 值` 表。"""
    found = re.search(r"(?m)(?:^|[}{,])\s*%s\s*\{([^{}]*)\}" % re.escape(selector), css)
    assert found, "样式表里找不到 %s 规则" % selector
    out = {}
    for part in found.group(1).split(";"):
        if ":" not in part:
            continue
        prop, value = part.split(":", 1)
        out[prop.strip()] = re.sub(r"\s+", " ", value).strip()
    return out


# ------------------------------------------------------------------ 1 同一份顶栏
@pytest.mark.parametrize("page,sub,js", FUNCTION_PAGES)
def test_topbar_markup_is_identical_across_pages(page: str, sub: str, js: str):
    """五个功能页：恰一个 `.rv-topbar`，里面恰一个 `<a>`（← 返回），品牌三件齐。"""
    src = _read(page)
    assert src.count('<header class="rv-topbar">') == 1, page
    header = _header(src)
    assert header.count("<a ") == 1 and header.count("</a>") == 1, page
    assert BACK_ANCHOR in header, page
    assert "← 返回" in _visible(header), page
    # 品牌：图形标 + 明鉴 + 页面副标题（副标题逐页不同，但必须有）
    assert '<img class="rv-brand__logo" src="/static/revamp/assets/mark_d1.svg"' in header, page
    assert 'width="46" height="46"' in header, page
    assert '<span class="rv-brand__mark">明鉴</span>' in header, page
    assert '<span class="rv-brand__sub">%s</span>' % sub in header, page
    assert '<span class="rv-topbar__spacer"></span>' in header, page
    # 老的五套导航痕迹清零
    for mark in LEGACY_NAV_MARKS:
        assert mark not in src, (page, mark)
    assert "<nav" not in header, page


@pytest.mark.parametrize("page,sub,js", FUNCTION_PAGES)
def test_topbar_is_first_child_of_page_wrapper(page: str, sub: str, js: str):
    """顶栏必须是页面容器里的第一块（顶栏贴顶）；`<main` 在它后面。"""
    src = _read(page)
    assert src.index('<header class="rv-topbar">') < src.index("<main"), page
    before = src[: src.index('<header class="rv-topbar">')]
    for tag in ("<main", "<section", '<div class="cta"'):
        assert tag not in before, (page, tag)


# ------------------------------------------------------------------ 2 同一套尺寸
def test_three_stylesheets_share_the_same_topbar_metrics():
    """`revamp.css` / `console.css` / `api_docs.css` 三份的顶栏数值必须逐项等值。"""
    sheets = {name: _read(name) for name in ("revamp.css", "console.css", "api_docs.css")}
    for name, css in sheets.items():
        back = _rule(css, ".rv-topbar__back")
        for prop, value in BACK_RULE.items():
            assert back.get(prop) == value, (name, prop, back.get(prop))
        assert back.get("margin-left") == "auto", name
        assert back.get("white-space") == "nowrap", name
        assert back.get("text-decoration") == "none", name
        assert back.get("justify-content") == "center", name
        logo = _rule(css, ".rv-brand__logo")
        assert logo.get("width") == "46px" and logo.get("height") == "46px", (name, logo)
        assert logo.get("flex") == "0 0 auto", (name, logo)
        font = (back.get("font-family") or "").replace(" ", "")
        for atom in BACK_FONT_ATOMS:
            assert atom.replace(" ", "") in font, (name, font)
        mark = _rule(css, ".rv-brand__mark")
        assert mark.get("font-size") == "32px", (name, mark)
        assert mark.get("font-weight") == "900", (name, mark)
        assert mark.get("line-height") == "1", (name, mark)
        sub = _rule(css, ".rv-brand__sub")
        assert sub.get("font-size") == "12px", (name, sub)
        assert sub.get("white-space") == "nowrap", (name, sub)
        top = _rule(css, ".rv-topbar")
        assert top.get("display") == "flex" and top.get("align-items") == "center", name
        assert _rule(css, ".rv-brand").get("display") == "flex", name
        assert _rule(css, ".rv-topbar__spacer").get("flex") == "1 1 auto", name
    # 三份的返回按钮规格表完全相同（不是「三张表碰巧都对」，是逐键一致）
    buckets = [{k: _rule(css, ".rv-topbar__back").get(k) for k in BACK_RULE}
               for css in sheets.values()]
    assert buckets[0] == buckets[1] == buckets[2], buckets


def test_no_stale_brand_size_overrides_left():
    """同名规则里不许再留第二套品牌尺寸（收口 40px/1.75rem、移动端 26px/1rem 之类）。

    2027-01-02 第二轮：revamp.css 的 `@media (min-width:621px)` 收口与 `@media (max-width:720px)`
    曾把品牌压小，和 `/console` `/developers` 差一截；现在所有断点都必须是 46 / 32 / 12 / 40。
    """
    sheets = {name: _read(name) for name in ("revamp.css", "console.css", "api_docs.css")}
    for name, css in sheets.items():
        logos = _rules(css, ".rv-brand__logo")
        assert logos, name
        for rule in logos:
            assert rule.get("width") == "46px" and rule.get("height") == "46px", (name, rule)
        marks = [r for r in _rules(css, ".rv-brand__mark") if "font-size" in r]
        assert marks, name
        for rule in marks:
            assert rule.get("font-size") == "32px", (name, rule)
        subs = [r for r in _rules(css, ".rv-brand__sub") if "font-size" in r]
        assert subs, name
        for rule in subs:
            assert rule.get("font-size") == "12px", (name, rule)
        backs = [r for r in _rules(css, ".rv-topbar__back") if "height" in r]
        assert backs, name
        for rule in backs:
            assert rule.get("height") == "40px", (name, rule)
        tops = [r for r in _rules(css, ".rv-topbar") if "padding" in r]
        assert tops, name
        # 上下内边距 12px（左右可以随容器走 0 / 24px）
        assert any(r["padding"].split()[:1] == ["12px"] for r in tops), (name, tops)


def test_page_css_files_do_not_shrink_brand_at_720():
    """三个功能页自己的样式表不许再塞「第 621 / 720 断点把品牌改小」的补丁（统一由 revamp.css 给）。"""
    for name in ("dashboard.css", "verify.css", "batch.css"):
        css = _read(name)
        for rule in _rules(css, ".rv-brand__logo") + _rules(css, ".rv-brand__mark") + _rules(css, ".rv-brand__sub"):
            assert "font-size" not in rule or rule.get("font-size") == "32px", (name, rule)
            assert "width" not in rule or rule.get("width") == "46px", (name, rule)


def test_same_geometry_container_across_pages():
    """顶栏几何容器 `.rv-wrap` 三份等值：切页时顶栏左右不跳（这是用户点名的「跳舞」）。"""
    sheets = {name: _read(name) for name in ("revamp.css", "console.css", "api_docs.css")}
    for name, css in sheets.items():
        wrappers = _rules(css, ".rv-wrap")
        assert any((r.get("width") or "").replace(" ", "") == "min(1560px,100%)"
                   and (r.get("padding") or "").replace(" ", " ").startswith("0 22px")
                   for r in wrappers), (name, wrappers)
        squeezed = css.replace(" ", "").replace("\n", "")
        assert "scrollbar-gutter:stableboth-edges" in squeezed, name
        assert "overflow-y:scroll" in squeezed, name
        assert any(r.get("margin") == "0 auto" for r in wrappers), name
    # 页面结构：header 必须落在 .rv-wrap 里（五个功能页一致）
    for page, _sub, _js in FUNCTION_PAGES:
        src = _read(page)
        assert re.search(r'<div class="rv-wrap">\s*<header class="rv-topbar">', src), page


def test_console_and_api_docs_do_not_import_revamp():
    """两页是独立样式表：顶栏那份规则是自己带的（不引 revamp.css / 不改联）。"""
    for name, other in (("console.css", "api_docs.css"), ("api_docs.css", "console.css")):
        css = _read(name)
        body = css.split("*/", 1)[1] if "*/" in css else css
        assert "@import" not in body, name
        assert "revamp.css" not in body, name
        assert other not in body, name


# ------------------------------------------------------------------ 3 封面
def test_cover_is_brand_only_with_three_entries():
    """封面：顶部只留品牌；下方 CTA 恰好 3 条，href 精确等于给定顺序。"""
    src = _read("cover.html")
    assert "<nav" not in src
    assert "</nav>" not in src
    assert '<header class="nav">' in src
    assert '<a href="/workbench">VERILENS 工作台</a>' in src
    cta = src[src.index('<div class="cta">'): src.index("</div>", src.index('<div class="cta">'))]
    assert re.findall(r'href="([^"]+)"', cta) == ["/workbench", "/batch", "/developers"]
    for banned in ('href="/verify"', 'href="/dashboard"', 'href="/console"'):
        assert banned not in src, banned
    # 品牌规格与内页一致：46px 图形标 + 明鉴 2rem/900 + 单色副标
    assert 'class="brandmark"' in src and 'width="46" height="46"' in src
    squeezed = re.sub(r"\s+", "", src)
    # 封面根字号 15px：这里全部写 px，2rem 会变成 30px、.75rem 变成 11.25px（与内页 32/12 差一截）
    assert "font-size:32px" in squeezed and "font-size:12px" in squeezed
    assert "font-size:2rem" not in squeezed and "font-size:.75rem" not in squeezed
    assert "font-weight:900" in squeezed
    assert "width:46px" in squeezed


def test_cover_cta_links_are_all_alive():
    """封面 3 个入口不能是死链：每个 href 都能在站点路由里找到。"""
    from app.app import create_app

    client = create_app().test_client()
    src = _read("cover.html")
    cta = src[src.index('<div class="cta">'): src.index("</div>", src.index('<div class="cta">'))]
    for href in re.findall(r'href="([^"]+)"', cta):
        assert client.get(href).status_code == 200, href


# ------------------------------------------------------------------ 4 可达性
def test_workbench_topbar_reaches_dashboard_and_batch():
    """工作台不改「返回」（它是主入口），但顶栏必须把看板 / 批量送检 / 核验都挂上。"""
    header = _header(_read("index.html"))
    assert 'class="rv-topbar__link" href="/batch">批量送检</a>' in header
    assert 'class="rv-topbar__link" href="/dashboard">看板</a>' in header
    assert 'href="/verify"' in header
    # 顺序：批量送检 → 看板 →（核验）→ 查看报告页
    assert (header.index('href="/batch"') < header.index('href="/dashboard"')
            < header.index('id="toReport"')), header
    assert "rv-topbar__back" not in header


def test_report_page_keeps_logo_and_links_verify():
    """报告页同样加品牌图形标（与工作台一致），并保留「核验这份报告」出口。"""
    src = _read("report.html")
    header = _header(src)
    assert '<img class="rv-brand__logo" src="/static/revamp/assets/mark_d1.svg"' in header
    assert 'width="46" height="46"' in header
    assert 'href="/verify"' in src
    assert "rv-topbar__back" not in header


def test_api_docs_reaches_console_and_console_has_no_workbench_link():
    """API 说明 → 控制台（正文多处）；控制台自己不再堆导航，靠顶栏返回封面。"""
    docs = _read("api_docs.html")
    assert docs.count('href="/console"') >= 3
    hero = docs[docs.index('id="top"'): docs.index('id="scene"')]
    assert 'href="/console"' in hero
    console = _read("console.html")
    assert 'href="/workbench"' not in console
    assert 'href="/developers"' in console  # 快速开始那条「字段与边界见 API 说明」


def test_all_back_links_point_to_cover_which_exists():
    """五个功能页的「返回」都回 `/`（VERILENS_COVER=1 时 `/` 直出封面；`/cover` 恒出封面）。"""
    from app.app import create_app

    client = create_app().test_client()
    resp = client.get("/cover")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "VERILENS 工作台" in body  # 确实是封面页
    assert client.get("/").status_code == 200  # `/` 永远有页面（封面或工作台），不会 404
    for page, _sub, _js in FUNCTION_PAGES:
        header = _header(_read(page))
        assert 'href="/"' in header, page


# ------------------------------------------------------------------ 5 解释性文案清零
@pytest.mark.parametrize("name,phrase", KILLED_COPY)
def test_killed_explanations_are_gone(name: str, phrase: str):
    """被删的解释性长文案 / 机制句：在页面或对应 JS 里 0 命中。"""
    assert phrase not in _read(name), (name, phrase)


@pytest.mark.parametrize("page", ("verify.html", "batch.html", "console.html"))
def test_faq_is_collapsed_by_default(page: str):
    """FAQ 默认全部收起：默认展开的大段机制解释等于没删。"""
    src = _read(page)
    tags = re.findall(r"<details\b[^>]*>", src)
    assert tags, page
    opened = [tag for tag in tags if re.search(r"\bopen\b", tag)]
    assert opened == [], (page, opened)


@pytest.mark.parametrize("page,js", (
    ("dashboard.html", "dashboard.js"),
    ("verify.html", "verify.js"),
    ("console.html", "console.js"),
    ("batch.html", "batch.js"),
))
def test_no_caliber_prefix_in_user_facing_text(page: str, js: str):
    """这四页的用户可见文案（注释除外）不再出现「口径：」——只看结果，不看怎么算。"""
    for name in (page, js):
        text = _no_comments(_read(name))
        assert "口径：" not in text, name
        assert "口径:" not in text, name


@pytest.mark.parametrize("page", ("dashboard.html", "verify.html", "batch.html", "console.html"))
def test_explanation_boxes_are_gone(page: str):
    """首屏的黄条 note（`role="note"`）在这四页一律清零。"""
    src = _read(page)
    assert 'role="note"' not in src, page
    for cls in ("ietp", "db-note", "vf-note", "bt-note"):
        assert cls not in src, (page, cls)
