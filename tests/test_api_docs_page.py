# -*- coding: utf-8 -*-
"""`/developers`「API 开放平台（内测）」页的契约测试（含 2027-01 批量送检豁免的防放水用例）。

守三件事（都曾经在真实项目里出过问题）：
1. **页面说的接口 = 自检清单说的接口 = 服务端真实注册的路由** —— 三者互为子集，防漏写也防编造；
2. **价格只有一个数据源**：`#pricePlans` 卡上的 `data-*`；页面静态算账表与估算器公式必须与它一致；
3. **口径**：禁用词只在「可见文本」上查（先剥 `<style>/<script>/注释/标签`，否则 CSS 的
   `width:100%` 会被 `100%` 误伤）、文案不许过度声称、商务入口不许是假表单。

实现是「读文件 + 字符串/正则断言」，无浏览器依赖；Flask 侧用 `create_app().test_client()`。
zeroshot 说明：估算器公式在 Python 侧复算一遍（`_cost`），与 `api_docs.js` 的 `Math.max(...)`
式同构 —— 两边同时改才不会漂。
"""
from __future__ import annotations

import html as html_lib
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

from app.app import create_app

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "app" / "static" / "revamp" / "api_docs.html"
CSS = ROOT / "app" / "static" / "revamp" / "api_docs.css"
JS = ROOT / "app" / "static" / "revamp" / "api_docs.js"

# 页面 data-path 的 22 条白名单（架构方案 §14.7）：20 条 /api/* + 2 条 /media/*
WHITELIST = {
    ("POST", "/api/upload"),
    ("POST", "/api/cases"),
    ("GET", "/api/cases"),
    ("GET", "/api/cases/<case_id>"),
    ("GET", "/api/cases/<case_id>/same-source"),
    ("POST", "/api/analyze"),
    ("POST", "/api/guess_domain"),
    ("GET", "/api/kernels"),
    ("GET", "/api/cache"),
    ("POST", "/api/cache/clear"),
    ("POST", "/api/report/generate"),
    ("GET", "/api/report/download/<report_id>"),
    ("GET", "/api/review/queue"),
    ("POST", "/api/review/queue"),
    ("POST", "/api/review/queue/sync"),
    ("POST", "/api/review/queue/<item_id>/review"),
    ("DELETE", "/api/review/queue/<item_id>"),
    ("GET", "/api/audit"),
    ("GET", "/api/status"),
    ("GET", "/api/health"),
    ("GET", "/media/uploads/<case_id>/<filename>"),
    ("GET", "/media/artifacts/<kind>/<filename>"),
}

# 不是接口、不该被接口文档覆盖的路由（显式列，不靠前缀过滤）
EXEMPT_RULES = {"/api", "/static/<path:filename>"}
# 2027-01：控制台管理接口（内测）**不对外文档化** —— 不进 `/developers` 的 22 条、
# 不进 `/api/health` 的 api[]（只有一份内测密钥表，管理面只认页面口令）。
# 这里的豁免是显式白名单（只有这三条规则串），说明理由写在这里，不放水：
#   · `/api/console/keys`                 GET（列表+概览）/ POST（创建）
#   · `/api/console/keys/<key_id>/revoke` POST（撤销，幂等）
#   · `/api/console/keys/<key_id>`        DELETE（删除已撤销记录，2027-01 增量）
EXEMPT_CONSOLE_RULES = {
    "/api/console/keys",
    "/api/console/keys/<key_id>/revoke",
    "/api/console/keys/<key_id>",
}

# 2027-01（第二轮）：批量送检 —— 工作台「界面接口」，**不是对外公开 API**：
#   · 不进 `/developers` 的 22 条 data-path、不进 `/api/health` 的 api[]、不参与 api_keys.charge 计次；
#   · 只服务 `/batch` 页面；`api_key_guard._is_business` 已把 `/api/batch` 排除出业务 API
#     （带 `X-API-Key` 也走页面口令门禁，密钥对它无效）；
#   · 恰好 3 条路由规则（POST 与 GET 同规则算一条），与 EXEMPT_CONSOLE_RULES 同一体例。
EXEMPT_BATCH_RULES = {
    "/api/batch/jobs",
    "/api/batch/jobs/<job_id>",
    "/api/batch/jobs/<job_id>/export.csv",
}
# 2027-01-02（第三轮）：报告存证核验 —— 页面自用接口，**不是对外公开 API**：
#   · 不进 `/developers` 的 22 条 data-path、不进 `/api/health` 的 api[]、不参与 api_keys.charge 计次；
#   · 只服务 `/verify` 页面（接口路径以 `/verify/api/` 开头，不在 `/api/` 命名空间下）；
#   · 带 `X-API-Key` 也走页面口令门禁（密钥对它无效）；未知 `/verify/api/*` 返回 JSON 404；
#   · 恰好 1 条路由规则，与 EXEMPT_CONSOLE_RULES / EXEMPT_BATCH_RULES 同一体例。
EXEMPT_VERIFY_RULES = {"/verify/api/verify"}
# 2027-01-02（第四轮）：运营看板 —— 页面自用接口，**不是对外公开 API**：
#   · 不进 `/developers` 的 22 条 data-path、不进 `/api/health` 的 api[]、不参与 api_keys.charge 计次；
#   · 只服务 `/dashboard` 页面（接口路径以 `/dashboard/api/` 开头，不在 `/api/` 命名空间下）；
#   · 带 `X-API-Key` 也走页面口令门禁（密钥对它无效）；未知 `/dashboard/api/*` 返回 JSON 404；
#   · 恰好 1 条路由规则，与 EXEMPT_CONSOLE_RULES / EXEMPT_BATCH_RULES / EXEMPT_VERIFY_RULES 同一体例。
EXEMPT_DASHBOARD_RULES = {"/dashboard/api/overview"}
PAGE_ROUTES = {
    "/", "/batch", "/console", "/cover", "/dashboard", "/developers", "/main", "/main/report",
    "/report", "/verify", "/workbench",
}

# 允许的唯一一条站外链接（lead 裁决 C-7）：只放行这一个前缀，多一条就失败
EXTERNAL_ALLOWLIST = "https://github.com/YUXIANG-XIAO123/"

# 禁用词（PM §8.1 + 架构 §14.6 扩充）。只在可见文本上查，见 `_visible_text`。
FORBIDDEN = (
    "SLA", "99.9", "API Key", "立即注册", "免费注册", "免费试用", "一键开通", "立即购买",
    "7×24", "不限量", "司法认可", "法庭采信", "密钥由维护者发放", "全自动", "零误报",
    "100%", "实时", "秒级", "毫秒级", "等保", "ISO", "SOC 2", "信创", "容器化",
    "赋能", "闭环", "护城河", "比赛", "赛道", "答辩", "评委",
    "ai_generated", "dfst", "open_vmunet", "实验室",
    "/v1/", "127.0.0.1", "localhost",
)


# ------------------------------------------------------------------ 读取与清洗
def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _css() -> str:
    return CSS.read_text(encoding="utf-8")


def _js() -> str:
    return JS.read_text(encoding="utf-8")


def _visible_text(src: str) -> str:
    """剥掉 style/script/注释/标签后的可见文本（含实体解码）。

    不做这一步，`100%`、`实时` 这类词会在 CSS 注释或属性里误报。
    """
    text = re.sub(r"<style\b.*?</style>", " ", src, flags=re.S | re.I)
    text = re.sub(r"<script\b.*?</script>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return html_lib.unescape(text)


def _page_endpoints(src: str) -> list[tuple[str, str]]:
    """从页面抽 (方法, 路径)；data-path 里的 &lt;…&gt; 需要还原成 <…>。"""
    pairs = []
    for method, path in re.findall(
        r'data-method="(GET|POST|DELETE|PUT|PATCH)"\s+data-path="([^"]+)"', src
    ):
        pairs.append((method, html_lib.unescape(path)))
    return pairs


def _health_entries() -> list[tuple[str, str]]:
    """解析 `/api/health` 的 api[]（形如 `GET  /api/audit?limit=N (说明)`）。"""
    client = create_app().test_client()
    body = client.get("/api/health").get_json()
    # 注意：/api/health 的返回**不是** {success, data} 信封，而是 {service, status, api[]}
    assert isinstance(body["api"], list) and body["service"]
    out = []
    for entry in body["api"]:
        parts = entry.split()
        if len(parts) < 2:
            continue
        method, path = parts[0].upper(), parts[1].split("?")[0]
        if path.startswith("/api/") or path.startswith("/media/"):
            out.append((method, path))
    return out


def _cards(src: str) -> dict[str, dict]:
    """从 #pricePlans 读数据卡：{tier: {attrs...}}（单一数据源）。"""
    start = src.index('id="pricePlans"')
    block = src[start : src.index("</section>", start)]
    cards = {}
    for attrs in re.findall(r'<li class="price__card[^"]*"([^>]*)>', block):
        tier = re.search(r'data-tier="([^"]+)"', attrs)
        if not tier:
            continue
        item = {"name": (re.search(r'data-name="([^"]+)"', attrs) or [None, ""])[1]}
        for key in ("monthly", "included", "overage", "year-low", "year-high"):
            found = re.search(r'data-%s="([^"]+)"' % key, attrs)
            item[key] = found.group(1) if found else None
        cards[tier.group(1)] = item
    return cards


def _cost(cards: dict, tier: str, volume: int) -> float:
    """与 api_docs.js 的 cost() 同构：monthly + max(0, V − included) × overage。"""
    card = cards[tier]
    monthly = float(card["monthly"])
    included = float(card["included"])
    overage = float(card["overage"])
    return monthly + max(0.0, volume - included) * overage


def _fmt_unit(value: float) -> str:
    """与 api_docs.js 的 fmtUnit() 同口径：最多 4 位、至少 2 位小数、去尾零。

    页面「折合单次」只有这一种格式（#estUnit = 静态算账表 = 摘要句），
    防止同一张卡上出现 ¥0.33 与 ¥0.325 两种写法。
    """
    text = "{:,.4f}".format(value)
    if "." not in text:
        return text + ".00"
    text = text.rstrip("0")
    if text.endswith("."):
        return text + "00"
    if len(text.split(".")[1]) == 1:
        text += "0"
    return text


def _money(value: float, decimals: int = 0) -> str:
    """千分位金额 + 半进位（与页面 fmtMoney / 静态表一致）。"""
    quant = Decimal(1).scaleb(-decimals)
    fixed = Decimal(str(value)).quantize(quant, rounding=ROUND_HALF_UP)
    text = "{:,.{d}f}".format(float(fixed), d=decimals)
    return "¥" + text


# ------------------------------------------------------------------ 1..3 路由与自包含
def test_developers_route_serves_page():
    """`GET /developers` 直出本页：200 + text/html + 关键锚点都在。"""
    resp = create_app().test_client().get("/developers")
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    body = resp.get_data(as_text=True)
    for needle in ("API 开放平台", "__BASE__", "api_docs.css?v=", "api_docs.js?v=", "（内测）"):
        assert needle in body, needle
    # 不用 <base>：它会把 href="#scene" 解析成 /static/revamp/#scene（实测整页跳到 404），
    # 所以静态资源写成站点绝对路径，页内锚点才能解析到当前文档。
    assert "<base" not in body
    assert '/static/revamp/api_docs.css?v=' in body
    assert '/static/revamp/api_docs.js?v=' in body


def test_page_self_contained_no_external():
    """无外域资源；唯一一条外链是仓库说明（allowlist）；不放假表单。"""
    src = _page()
    for banned in ("@import", "fonts.googleapis", "jsdelivr", "unpkg", "//cdn", "cdnjs"):
        assert banned not in src, banned
    # 资源级外域一律禁（外链 <a> 不算资源，单独按 allowlist 校验）
    assert not re.search(r'src="https?://', src)
    assert not re.search(r'<link[^>]+href="https?://', src)

    externals = re.findall(r'<a\b[^>]*href="(https?://[^"]+)"[^>]*>', src)
    assert len(externals) == 1, externals
    assert externals[0].startswith(EXTERNAL_ALLOWLIST)
    tag = re.search(r'<a\b[^>]*href="%s[^"]*"[^>]*>' % re.escape(EXTERNAL_ALLOWLIST), src).group(0)
    assert 'target="_blank"' in tag and "noopener" in tag

    assert "<form" not in src
    assert "mailto:" not in src
    assert 'type="email"' not in src
    assert src.count("<img") == 1  # 只有品牌 mark


def test_asset_versions_match():
    """CSS / JS 的 ?v= 必须非空且相等；脚本必须 defer。"""
    src = _page()
    css_v = re.search(r'api_docs\.css\?v=([^"]+)"', src).group(1)
    js_v = re.search(r'api_docs\.js\?v=([^"]+)"', src).group(1)
    assert css_v and js_v, (css_v, js_v)
    # 2027-01-02：只改了顶栏样式（css），js 未动 → 两个版本号不再相等
    assert css_v == "20270102b" and js_v == "20261231a", (css_v, js_v)
    assert re.search(r"<script[^>]+defer[^>]+api_docs\.js\?v=", src)


# ------------------------------------------------------------------ 4..6 接口三向互锁
def test_endpoints_match_health_list():
    """页面每个接口都能在 `/api/health` 的清单里找到同方法同路径的条目。"""
    documented = {p for p in _page_endpoints(_page())}
    health = {p for p in _health_entries()}
    missing = sorted(documented - health)
    assert not missing, "页面写了但自检清单里没有：%s" % missing


def test_health_list_fully_documented():
    """反向：自检清单里每个 /api/、/media/ 条目都出现在页面上（互为子集 → 相等）。"""
    documented = {p for p in _page_endpoints(_page())}
    health = {p for p in _health_entries()}
    missing = sorted(health - documented)
    assert not missing, "自检清单里有但页面没写：%s" % missing
    assert documented == health


def test_documented_paths_are_real_routes():
    """页面路径必须是 Flask 真实注册的路由；未文档化的只允许查询串写法那一条。"""
    app = create_app()
    rules = {r.rule for r in app.url_map.iter_rules()}
    documented = {path for _, path in _page_endpoints(_page())}
    unknown = sorted(p for p in documented if p not in rules)
    assert not unknown, "页面写了不存在的路由：%s" % unknown

    # 未被文档覆盖的路由只允许这几类：非接口路由（页面/静态/重定向）、
    # 控制台管理接口、批量送检接口与核验页面自用接口（显式豁免，见 EXEMPT_*_RULES）、
    # 查询串写法那一条
    undocumented = sorted(
        r for r in rules
        if r not in documented and r not in EXEMPT_RULES
        and r not in PAGE_ROUTES and r not in EXEMPT_CONSOLE_RULES
        and r not in EXEMPT_BATCH_RULES
        and r not in EXEMPT_VERIFY_RULES
        and r not in EXEMPT_DASHBOARD_RULES
    )
    assert undocumented == ["/api/report/download"], (
        "除 GET /api/report/download?report_id=（查询串写法）外，真实路由都应被文档覆盖：%s" % undocumented
    )


def test_batch_rules_are_exactly_three_and_real_routes():
    """防放水（2027-01 第二轮）：批量豁免**恰好 3 条**、都是真实路由，且不在页面清单里。

    豁免 ≠ 文档化：批量送检是本机工作台能力，不是对外 API。这里同时确认
    `EXEMPT_BATCH_RULES` 没被顺手塞进别的路由（多一条就红）、`/batch` 页面路由
    已被 `PAGE_ROUTES` 认领、页面里也没有任何 `/api/batch` 的 data-path。
    """
    app = create_app()
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert len(EXEMPT_BATCH_RULES) == 3, EXEMPT_BATCH_RULES
    assert EXEMPT_BATCH_RULES <= rules, sorted(EXEMPT_BATCH_RULES - rules)
    assert "/batch" in PAGE_ROUTES
    assert not any(p.startswith("/api/batch") for _, p in _page_endpoints(_page()))
    # 22 条 / 外链 1 条 / TOC 10 项 / health 清单 由既有用例继续守，此处只确认「豁免 ≠ 文档化」
    assert len(WHITELIST) == 22


def test_verify_rules_are_exactly_one_and_real_routes():
    """防放水（2027-01-02 第三轮）：核验豁免**恰好 1 条**、真实注册、且不在页面清单里。

    核验接口只给 `/verify` 页面用，不是对外 API。这里同时确认 `EXEMPT_VERIFY_RULES`
    没被顺手塞进别的路由（多一条 / 改名都红）、`/verify` 页面路由已被 `PAGE_ROUTES`
    认领、`/developers` 里 0 条 `/verify` 的 data-path、`WHITELIST` 仍 22 条。
    """
    app = create_app()
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert EXEMPT_VERIFY_RULES == {"/verify/api/verify"}  # 恰 1 条，集合相等
    assert EXEMPT_VERIFY_RULES <= rules, sorted(EXEMPT_VERIFY_RULES - rules)
    assert "/verify" in PAGE_ROUTES
    documented = {p for _, p in _page_endpoints(_page())}
    assert not any(p.startswith("/verify") for p in documented)  # 页面不新增 data-path
    assert not ((EXEMPT_CONSOLE_RULES | EXEMPT_BATCH_RULES | EXEMPT_VERIFY_RULES) & documented)
    assert len(WHITELIST) == 22


def test_verify_api_not_documented_on_developers_page():
    """核验接口不公开：`/developers` 页面源码与可见文本里都不出现 `/verify`。"""
    src = _page()
    assert "/verify/api" not in src and "/verify" not in src
    assert "/verify/api/verify" not in _visible_text(src)


def test_dashboard_rules_are_exactly_one_and_real_routes():
    """防放水（2027-01-02 第四轮）：看板豁免**恰好 1 条**、真实注册、且不在页面清单里。

    看板接口只给 `/dashboard` 页面用，不是对外 API。这里同时确认 `EXEMPT_DASHBOARD_RULES`
    没被顺手塞进别的路由（多一条 / 改名都红）、`/dashboard` 页面路由已被 `PAGE_ROUTES`
    认领、`/developers` 里 0 条 `/dashboard` 的 data-path、`WHITELIST` 仍 22 条；
    四个豁免集合两两互斥且都与页面清单不相交。
    """
    app = create_app()
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert EXEMPT_DASHBOARD_RULES == {"/dashboard/api/overview"}  # 恰 1 条，集合相等
    assert EXEMPT_DASHBOARD_RULES <= rules, sorted(EXEMPT_DASHBOARD_RULES - rules)
    assert "/dashboard" in PAGE_ROUTES
    documented = {p for _, p in _page_endpoints(_page())}
    assert not any(p.startswith("/dashboard") for p in documented)  # 页面不新增 data-path

    groups = (EXEMPT_CONSOLE_RULES, EXEMPT_BATCH_RULES, EXEMPT_VERIFY_RULES,
              EXEMPT_DASHBOARD_RULES)
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            assert not (groups[i] & groups[j]), (sorted(groups[i]), sorted(groups[j]))
    assert not ((EXEMPT_CONSOLE_RULES | EXEMPT_BATCH_RULES | EXEMPT_VERIFY_RULES
                 | EXEMPT_DASHBOARD_RULES) & documented)
    assert len(WHITELIST) == 22


def test_dashboard_api_not_documented_on_developers_page():
    """看板接口不公开：`/developers` 页面源码与可见文本里都不出现 `/dashboard`。"""
    src = _page()
    assert "/dashboard/api" not in src and "/dashboard" not in src
    assert "/dashboard/api/overview" not in _visible_text(src)


# ------------------------------------------------------------------ 7..10 结构、渐进增强、复制、占位符
def test_endpoint_anchors_and_toc_targets():
    """id 唯一；5 个详块 id 齐全；TOC 每个 href 都有落点。"""
    src = _page()
    ids = re.findall(r'\sid="([^"]+)"', src)
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    assert not dupes, "id 重复：%s" % dupes

    for slug in ("ep-analyze", "ep-upload", "ep-report-generate", "ep-report-download", "ep-health"):
        assert slug in ids, slug

    toc = src[src.index('id="toc"') : src.index("</nav>", src.index('id="toc"'))]
    hrefs = re.findall(r'href="#([^"]+)"', toc)
    # TOC 10 项：01–10 与各段 band__kick 编号对齐（lead 追加：08 算一算 / 09 接入申请 / 10 常见问题）
    assert len(hrefs) == 10, hrefs
    assert hrefs == ["scene", "limits", "access", "quickstart", "api", "vs",
                     "pricing", "estimator", "apply", "faq"], hrefs
    for anchor in hrefs:
        assert 'id="%s"' % anchor in src, anchor


def test_no_js_reading_order():
    """不靠 JS 也能读：接口分组全部 open；FAQ 至少 1 条 open；有 noscript；Tab 面板初始不隐藏。"""
    src = _page()
    for tag in re.findall(r"<details\b[^>]*\bclass=\"grp\"[^>]*>", src):
        assert re.search(r"\bopen\b", tag), tag
    assert len(re.findall(r'<details\b[^>]*class="grp"[^>]*>', src)) == 6

    faqs = re.findall(r"<details\b[^>]*class=\"faq__q\"[^>]*>", src)
    assert len(faqs) >= 9
    assert any(re.search(r"\bopen\b", tag) for tag in faqs), "FAQ 至少留一条展开，无 JS 时才有一屏内容"

    assert "<noscript>" in src
    assert "估算器需要 JavaScript" in src

    panels = re.findall(r'<div class="qs__panel [^>]*>', src)
    assert len(panels) == 3
    assert not any("hidden" in tag for tag in panels), "三段代码初始都要展开（渐进增强）"


def test_copy_uses_exec_command_fallback():
    """复制必须有 execCommand 回退（http 非安全上下文下 Clipboard API 会拒），且两套钩子都在。"""
    js = _js()
    for needle in ("navigator.clipboard", "execCommand", "removeChild", "data-copy-code", "[data-copy]"):
        assert needle in js, needle
    src = _page()
    assert 'data-copy="POST /api/analyze"' in src
    assert "data-copy-code" in src


def test_base_placeholder_only():
    """示例里只写 __BASE__（运行时注入），源码不许出现本机地址或临时隧道域名。"""
    src = _page()
    for banned in ("127.0.0.1", "localhost", "trycloudflare", "0.0.0.0"):
        assert banned not in src, banned
    assert src.count("__BASE__") >= 8
    assert "location.origin" in _js()


# ------------------------------------------------------------------ 11..13 定价数据源与口径
def test_pricing_single_source_in_dom():
    """价格唯一数据源：卡上的 data-*；参与计算的恰好 3 张，内测卡与私有化卡不参与。"""
    cards = _cards(_page())
    for tier in ("trial", "metered", "team", "business", "private"):
        assert tier in cards, "缺少套餐卡：%s" % tier

    for tier in ("metered", "team", "business"):
        card = cards[tier]
        for key in ("monthly", "included", "overage"):
            assert card[key] is not None, (tier, key)
            float(card[key])  # 必须是数字
        assert card["name"], tier

    assert cards["trial"]["overage"] == "—"  # 不可按次买 → 不参与计算
    assert cards["private"]["year-low"] == "80000" and cards["private"]["year-high"] == "150000"

    js = _js()
    assert "Math.max(" in js and "overage" in js  # 从 DOM 读 + 同一公式
    assert "pricePlans" in js
    assert "data-name" in _page()  # 卡名也放 DOM，JS 不再写一份中文名


def test_pricing_disclaimers_present():
    """免责五要素：示意 / 未含税 / 未含折扣 / 最终以商务报价为准 / 不构成收益承诺。"""
    text = _visible_text(_page())
    for needle in ("示意", "未含税", "未含折扣", "最终以商务报价为准", "不构成收益承诺"):
        assert needle in text, needle


def test_no_overclaiming_wording():
    """禁用词只在可见文本上查（先剥 style/script/注释/标签）。"""
    text = _visible_text(_page())
    hits = [word for word in FORBIDDEN if word in text]
    assert not hits, "页面出现禁用词：%s" % hits
    # 旧的错误文案必须已删
    assert "密钥由维护者发放" not in text
    assert "口令由维护者发放（HTTP Basic）" in text


# ------------------------------------------------------------------ 14..16 竞品表、无障碍、未提供清单
def test_competitor_table_shape():
    """7 列事实表：1 维度 + 明鉴自列 + 5 家指名；脚注带来源与采集年月；不打分。"""
    src = _page()
    table = src[src.index('class="vs__table"') : src.index("</table>", src.index('class="vs__table"'))]
    head = table[table.index("<thead>") : table.index("</thead>")]
    assert len(re.findall(r'data-vendor="', head)) == 5
    assert head.count("<th ") == 7, head.count("<th ")
    assert 'class="vs__col--self"' in head

    note = _visible_text(src[src.index('class="vs__note"') : src.index("</p>", src.index('class="vs__note"'))])
    for needle in ("来源", "2026-12", "以对方官网为准", "不构成对任何厂商的评价", "1 USD ≈ 7.2 元"):
        assert needle in note, needle
    assert "vs__yes" not in table and "vs__no" not in table  # 没有 ✓/— 评分矩阵


def test_accessibility_basics():
    """语义骨架：main / aria-labelledby / tablist / tabpanel / aria-live / caption / scroll-margin。"""
    src = _page()
    css = _css()
    for needle in (
        '<html lang="zh-CN">', "<main", "aria-labelledby=", 'role="tablist"', 'role="tab"',
        'role="tabpanel"', 'aria-live="polite"', "<caption", 'scope="col"', "aria-current",
        "<h1", "<h2", "<h3",
    ):
        assert needle in src, needle
    assert "scroll-margin-top" in css
    # 估算器两个输入都要有 label for=
    assert 'for="estVolume"' in src and 'for="estPrivate"' in src


def test_facts_gap_list_is_present():
    """「当前版本未提供」清单必须在（4 个关键词），且不写成「即将支持」。"""
    src = _page()
    gap = src[src.index("facts--gap") : src.index("</div>", src.index("facts--gap"))]
    text = _visible_text(gap)
    for needle in ("多租户", "限流", "跨域", "版本前缀"):
        assert needle in text, needle
    body = _visible_text(src)
    assert "即将支持" in body  # 只允许出现在「不写成即将支持」的说明里
    assert body.count("即将支持") == 1


# ------------------------------------------------------------------ 17..19 白名单、算例、场景默认
def test_data_paths_equal_whitelist():
    """data-path 恰好 22 条，且与白名单逐条相等（防多写也防漏写）。"""
    pairs = _page_endpoints(_page())
    assert len(pairs) == 22, len(pairs)
    assert len(set(pairs)) == 22, "有重复条目"
    assert set(pairs) == WHITELIST, sorted(set(pairs) ^ WHITELIST)


def test_priceplans_match_static_examples():
    """静态算账表（无 JS 也要看得到）必须与 #pricePlans 的 data-* 算出来的一致。"""
    src = _page()
    cards = _cards(src)

    rows = re.findall(
        r"<tr><td>([\d,]+)</td><td>¥([\d,]+)</td><td>¥([\d,]+)</td><td>¥([\d,]+)</td>"
        r"<td>([^<]+)</td><td>¥([\d.]+)</td></tr>",
        src,
    )
    assert len(rows) == 4, rows

    for volume_text, metered_t, team_t, business_t, best, unit in rows:
        volume = int(volume_text.replace(",", ""))
        costs = {t: _cost(cards, t, volume) for t in ("metered", "team", "business")}
        assert "¥" + metered_t == _money(costs["metered"]), (volume, metered_t)
        assert "¥" + team_t == _money(costs["team"]), (volume, team_t)
        assert "¥" + business_t == _money(costs["business"]), (volume, business_t)

        expect_best = min(costs, key=lambda t: (costs[t], ["metered", "team", "business"].index(t)))
        labels = {"metered": "按量", "team": "团队版", "business": "业务版"}
        assert best == labels[expect_best], (volume, best)
        # 「折合单次」与 #estUnit 同口径（fmtUnit），不接受 2 位小数写死
        assert unit == _fmt_unit(costs[expect_best] / volume), (volume, unit)

    js = _js()
    assert "fmtUnit(pick.cost / v)" in js, "摘要句必须与 #estUnit 同口径（fmtUnit）"
    assert "fmtUnit(" in js

    # --- 折合单次精度：fmtUnit 必须从 4 位起算（改成固定 2 位就红），且静态值精确到 ¥0.325 / ¥0.2485 ---
    assert re.search(r"function fmtUnit\(v\) \{[^}]*fmtMoney\(v, 4\)", js), "fmtUnit 应基于 4 位小数"
    assert 'id="estUnit">¥0.325<' in src, "HTML 默认（V=10,000）折合单次应为 ¥0.325"
    assert "折合 ¥0.325/次" in src, "摘要默认句应同为 ¥0.325"
    for volume, unit in ((1000, "0.50"), (3000, "0.50"), (5000, "0.30"), (10000, "0.325"),
                         (20000, "0.30"), (50000, "0.22"), (200000, "0.2425"),
                         (1000000, "0.2485")):
        costs = {t: _cost(cards, t, volume) for t in ("metered", "team", "business")}
        best = min(("metered", "team", "business"),
                   key=lambda t: (costs[t], ("metered", "team", "business").index(t)))
        assert _fmt_unit(costs[best] / volume) == unit, (volume, unit)

    # --- 金额口径：小钱到分（V=1 的 0.50 不四舍五入成 ¥1） ---
    assert "function money(v)" in js and "money(Math.max(0, metered - pick.cost))" in js

    # --- 私有化 saving 方向：贵只能写「多」，便宜才写「省」（与 #estNote 不打架） ---
    assert "eqHigh > cloudMin" in js
    assert "比云端最低方案多" in js and "比云端最低方案省" in js
    for volume in (25000, 30000, 33000):
        cloud = min(_cost(cards, t, volume) for t in ("metered", "team", "business"))
        assert cloud < 150000 / 12, "这三档下私有化月摊高于云端最低价，只能写「多」：%s" % volume
    assert min(_cost(cards, t, 300000) for t in ("metered", "team", "business")) > 150000 / 12

    # --- 11 行基线（PM §4.2.5）+ 两个交叉点：实现漂了就红 ---
    baseline = [
        (500, "trial", 0), (1000, "metered", 500), (3000, "metered", 1500),
        (5000, "team", 1500), (10000, "team", 3250), (20000, "business", 6000),
        (50000, "business", 11000), (200000, "business", 48500),
        (1000000, "business", 248500),
    ]
    for volume, tier, cost in baseline:
        if tier == "trial":
            assert volume <= float(cards["trial"]["included"])
            continue
        assert _cost(cards, tier, volume) == cost, (volume, tier)
        others = [t for t in ("metered", "team", "business") if t != tier]
        assert all(_cost(cards, tier, volume) <= _cost(cards, o, volume) for o in others), volume

    # 按量 ↔ 团队版交叉点 = 3,000；团队版 ↔ 业务版交叉点 ≈ 17,857
    assert float(cards["team"]["monthly"]) / float(cards["metered"]["overage"]) == 3000
    assert _cost(cards, "team", 17857) <= 6000 < _cost(cards, "team", 17858)
    # 私有化平衡点常量
    assert re.search(r"PRIVATE_BREAKEVEN\s*=\s*33000", js)

    # 公式本体：`cost()` 那一行必须逐字在位（QA 变异测试：把 Math.max(0, V-included) 拆掉时，
    # 只查 "Math.max(" 抓不到 —— 所以这里锁整行）
    assert re.search(
        r"function cost\(plan, v\)\s*\{\s*return plan\.monthly\s*\+\s*"
        r"Math\.max\(0,\s*v - plan\.included\)\s*\*\s*plan\.overage;\s*\}",
        js,
    ), "估算器 cost() 公式被改动（应为 monthly + max(0, V - included) * overage）"

    # 私有化：saving 基准是「三档云端里最便宜的那档」，不得与 #estNote 的「比云端贵」打架
    assert "cloudMin" in js
    assert "比云端最低方案多" in js and "比云端最低方案省" in js
    # V=30,000 勾私有化：云端最低 = 业务版 6,000 < 等效月 12,500 → 只能写「多」，不能写「省」
    assert _cost(cards, "business", 30000) == 6000
    assert 6000 < 150000 / 12


def test_scene_default_matches_js_and_faq_count():
    """场景默认第 1 条（硬编码在 HTML）必须与 JS 数组首条逐字一致；FAQ 至少 9 条。"""
    src = _page()
    js = _js()

    scene_block = js[js.index("var SCENES = ["):]
    expect = {}
    for key in ("kernel", "gets", "promise", "avoid"):
        found = re.search(r"%s: '([^']+)'" % key, scene_block)
        assert found, "JS 里缺 %s" % key
        expect[key] = found.group(1)

    node_ids = {"kernel": "sceneKernel", "gets": "sceneGets",
                "promise": "scenePromise", "avoid": "sceneAvoid"}
    for key, node_id in node_ids.items():
        found = re.search(r'id="%s">([^<]+)</dd>' % node_id, src)
        assert found, node_id
        assert html_lib.unescape(found.group(1)).strip() == expect[key], node_id

    assert len(re.findall(r'class="faq__q"', src)) >= 9


# ------------------------------------------------------------------ 20..22 控制台入口与新旧口径（2027-01）
def test_console_entries_present():
    """`/developers` 必须给出足够多的 `/console` 入口（nav / hero / 正文或价目 / 申请区）。"""
    src = _page()
    assert src.count('href="/console"') >= 3, src.count('href="/console"')

    # 2027-01-02：顶栏统一成「← 返回」，/console 入口只剩正文三处（hero / 价目 / 申请区）
    header = src[src.index('<header class="rv-topbar">') : src.index("</header>")]
    assert header.count("<a ") == 1
    assert '<a class="rv-topbar__back" href="/" aria-label="返回主页">← 返回</a>' in header
    assert 'class="nav"' not in src

    hero = src[src.index('id="top"') : src.index('id="scene"')]
    assert 'href="/console"' in hero

    apply_block = src[src.index('id="apply"') : src.index('id="faq"')]
    assert 'href="/console"' in apply_block

    # 价目区到控制台也有一条（按套餐领密钥）
    pricing = src[src.index('id="pricing"') : src.index('id="estimator"')]
    assert 'href="/console"' in pricing


def test_old_claims_removed():
    """旧矛盾句全站清零（D1 的机器化版本）：这些句子一句都不许留。"""
    text = _visible_text(_page())
    stale = (
        "没有控制台", "没有多租户密钥体系", "现在还买不到", "无配额与计费", "单一口令",
        "只有一条 HTTP Basic 口令", "口令发放", "不需要控制台与用量账单", "路由清单",
    )
    hits = [phrase for phrase in stale if phrase in text]
    assert not hits, "页面还留着旧矛盾句：%s" % hits


def test_new_claims_present():
    """新口径必须在位（删旧句时不能把新句也删了）。"""
    text = _visible_text(_page())
    for needle in ("X-API-Key", "/console", "429", "403", "内测可选",
                   "控制台自助签发", "内测密钥在控制台自助签发", "对外接口清单"):
        assert needle in text, needle
    # 「即将支持」仍恰好 1 次（facts--gap 底部那句），facts--gap 四关键词仍在
    assert text.count("即将支持") == 1
    src = _page()
    gap = src[src.index("facts--gap") : src.index("</div>", src.index("facts--gap"))]
    gap_text = _visible_text(gap)
    for needle in ("多租户", "限流", "跨域", "版本前缀"):
        assert needle in gap_text, needle
