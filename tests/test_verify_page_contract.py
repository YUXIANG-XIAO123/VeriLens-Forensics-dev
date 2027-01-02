# -*- coding: utf-8 -*-
"""`/verify`（报告存证核验）页面契约 + 入口跨文件测试。

守五件事：
1. **自包含**：无外域资源、无站外链接、无框架字样、无 `<form>`、无内联脚本/样式；
2. **体积与版本**：三件套不超预算、`verify.css?v=` == `verify.js?v=` == `20270102b`、脚本 `defer`；
3. **结构**：5 区块 + 12 钩子 id 齐全、id 全页唯一、FAQ 恰 6 条只第 1 条 open、无障碍属性在位；
4. **文案逐字**：PRD §5 成稿逐条在位、§5.3 状态/错误句在 JS 源码、禁用词 0 命中；
5. **纪律**：JS 无注入 API / 无浏览器存储 / 无系统对话框 / 纯 ES5 / 必需实现针；CSS 无越界写法。
实现是「读文件 + 字符串/正则断言」，无浏览器依赖；路由用 `create_app().test_client()`。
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
PAGE = REVAMP / "verify.html"
CSS = REVAMP / "verify.css"
JS = REVAMP / "verify.js"
BATCH_CSS = REVAMP / "batch.css"
COVER = REVAMP / "cover.html"
REPORT = REVAMP / "report.html"
README = ROOT / "README.md"
README_EN = ROOT / "README_EN.md"
DOCS = ROOT / "docs" / "测试记录_20270102_存证核验.md"

HTML_BUDGET = 40 * 1024
CSS_BUDGET = 16 * 1024
JS_BUDGET = 22 * 1024

# 禁用词（PRD §11 全表 + 内部内核名；页面可见文本另禁「侧写」）
FORBIDDEN = (
    "防伪", "防篡改", "验真", "真伪鉴定", "司法认可", "司法鉴定意见", "法庭采信", "法律效力",
    "公证", "权威认证", "绝对真实", "绝对可信", "100%", "完全未被篡改", "不可伪造", "不可抵赖",
    "数字签名", "电子签章", "可信时间戳", "区块链", "上链", "SLA", "99.9", "实时", "秒级",
    "毫秒级", "零误报", "全自动", "自动认定", "不限量", "立即购买", "免费试用", "比赛", "赛道",
    "答辩", "评委", "WorkBuddy",
)
INTERNAL_NAMES = ("dfst", "open_vmunet", "ai_generated", "ui_unet", "doc_unet",
                  "daily_image", "traditional")

# PRD §5 成稿逐字（HTML 可见文本 + JS 源码；含 {} 占位符的按源码原样）
COPY_STRINGS = (
    # §5.1 首屏
    "存证核验 · 报告自证",
    "这份报告是不是系统出的，有没有被改过",
    "输入报告编号，看本系统保存的存证记录；手里有 PDF 的话一并上传，系统会现算它的 SHA-256 与存证记录比对，给出「一致」或「不一致」。",
    "能证明的：这份报告由本系统生成、编号对应得上、文件自本次计算那一刻起与存证记录一致。不能证明的：送检图片在送检前是否真实、报告结论本身对不对——核验只关文件，不判内容。",
    "输入报告编号",
    "工作台 →",
    # §5.2 表单
    "01 / 输入",
    "输入报告编号（可选：上传报告 PDF）",
    "报告编号",
    "形如 VL-20270102-153012-3efd03b4：VL- 前缀 + 8 位日期 + 6 位时间 + 8 位十六进制（送检原图指纹的前 8 位）；报告不含送检图指纹时，后 8 位是 noimg。可以直接粘贴整段含编号的文字，会自动提取第一处匹配。",
    "报告 PDF（选填）",
    "点击选择你手里的报告 PDF",
    "只比对文件：读进服务器内存算一次 SHA-256，不落盘、不归档。单个文件 ≤ 24MB。",
    "未选择文件（只核对编号，不比对文件）",
    "已选：{name}（{size}）",
    "不比对文件",
    "核验",
    "不上传 PDF 也能查：只核对编号是否存在，并列出存证信息。",
    "报告编号是可以分享的：拿到编号的人只能看到本页列出的摘要（生成时间、送检文件名、原图 SHA-256、可疑度、风险档、证据解读、实际内核与报告文件的 SHA-256），看不到原图、证据图、下载链接，也看不到服务器上的存放路径。",
    # §5.3 状态 / 错误句
    "请填写报告编号。",
    "没有识别到报告编号。编号应形如 VL-20270102-153012-3efd03b4（或后缀为 noimg）；可直接粘贴含编号的文字。",
    "只能上传 PDF 文件（.pdf）。",
    "这份 PDF 超过 24MB 上限，未上传。请压缩或换一份再试。",
    "你上传的文件是空的（0 字节）。",
    "核验中…",
    "正在核验…",
    "核验请求失败：{reason}。请确认服务是否在运行，再试一次。",
    "核验失败：{msg}",
    "还没有核验结果。在上面的表单里输入报告编号，点「核验」。",
    # §5.4 四态主结论
    "已找到该报告",
    "文件一致性：未上传比对",
    "只核对了编号在本系统存在，并读出生成时保存的存证记录。要确认你手里这份 PDF 有没有被改过，请选择文件再核验一次。",
    "文件一致",
    "你上传的 PDF 与存证记录里的这份报告逐字节相同（SHA-256 一致）。",
    "这只能说明你手里的文件与生成时存证的那一份相同、此后没有被改过；它不说明报告结论本身为真。",
    "文件不一致",
    "你上传的 PDF 与存证记录里的这份报告 SHA-256 不同。",
    "常见原因：这份 PDF 被重新生成、打印另存、压缩或编辑过；或者你传的不是这一份文件——先核对报告编号是否一致。",
    "未找到该编号的报告",
    "系统中没有编号为 {id} 的报告存证记录，也没有对应的报告文件。",
    "请核对编号是否完整、有没有抄错（编号形如 VL-20270102-153012-3efd03b4，后 8 位也可能是 noimg）。也可能是这份报告不在这台服务器上：换过部署环境，或报告目录被清理过。",
    # §5.4 提示条
    "旧报告无存证记录：这份报告生成于存证记录上线之前，没有保存生成时的 SHA-256。下面的哈希是根据服务器现存文件现算的，比对基准也是这个现算值——只能说明你手里的文件与服务器现存文件是否相同，不能说明文件自生成起没有被改过。",
    "存证记录还在，但服务器上找不到这份报告的 PDF 文件（可能已被删除或移走）。比对以存证记录里的 SHA-256 为准。",
    "注意：服务器上存着的那份报告文件与存证记录不一致（文件可能被替换或损坏）。比对以存证记录里的 SHA-256 为准。",
    # §5.4 字段标签与取值
    "报告编号", "生成时间", "送检文件", "送检原图 SHA-256", "可疑度", "风险档",
    "证据解读", "实际内核", "报告文件 SHA-256（存证记录）", "报告文件大小（存证记录）",
    "报告文件 SHA-256（现算）", "报告文件大小（现算）", "服务器上的报告文件", "本次计算时间",
    "无（该报告不含送检图指纹）",
    "与存证记录一致", "与存证记录不一致", "不在服务器上", "旧报告，无记录可比",
    # §5.4 上传比对块
    "未上传文件，没有做一致性比对。",
    "你上传的 PDF（{size} 字节）",
    "存证记录的 SHA-256：",
    "服务器现存文件的 SHA-256：",
    "你上传的 PDF 的 SHA-256：",
    "比对基准：服务器现存文件的现算值（旧报告无存证记录）。",
    # §5.5 边界
    "03 / 边界",
    "能证明什么，不能证明什么",
    "能证明的",
    "编号对应的报告由本系统生成：服务器上保存着这份报告的存证记录与 PDF 文件。",
    "你上传的 PDF 与存证的那一份逐字节相同（SHA-256 一致时）——它自生成以来没有被改过。",
    "核验页显示的结论数值（可疑度、风险档、证据解读、实际内核）就是生成时写进存证记录的那一份——只读记录，不重算。",
    "不能证明的",
    "送检图片在被送检之前是否真实：哈希只证明文件自计算那一刻起没有变，证明不了图片是何时、由谁、用什么方式得到的。",
    "结论对不对：可疑度与风险档是自动流程给出的辅助线索，最终认定需要人工复核。",
    "你没上传文件时，无法判断你手里那份 PDF 有没有被改过。",
    "核验只是一致性比对：没有人「认证」过这份报告，它也不替你判断报告内容的真假。",
    # §5.6 FAQ
    "存证记录里记了什么？",
    "生成这一份报告时，系统在同一目录下写了一份存证记录：报告编号、生成时间、送检文件名、送检原图的 SHA-256（无图的报告没有）、可疑度、风险档、证据解读的那一句结论、实际内核的中文显示名，以及报告 PDF 自身的 SHA-256 与字节数。核验时只是把这份记录读出来给你看，不会重新算结论。",
    "什么是「一致」？什么是「不一致」？",
    "系统对你上传的 PDF 现算 SHA-256，与存证记录里生成时的 SHA-256 比对：逐字节相同判「一致」。不一致常见于：这份 PDF 被重新生成、打印另存、压缩或编辑过；或者你传的不是这一份文件（先核对报告编号）。内容只改一个字节，SHA-256 就会完全不同。",
    "哈希能证明报告没问题吗？",
    "不能。哈希只证明「你上传的文件」与「我们存证的文件」是不是同一份，以及文件自本次计算那一刻起没有再变。它证明不了送检图片的来源，也证明不了报告结论的正确性。",
    "为什么有的旧报告查不到存证记录？",
    "存证记录是从这次改版起、生成报告时顺带写的。更早生成的报告只有 PDF 文件：核验时仍会确认编号对应文件存在，并现算文件的 SHA-256 给你比对，但会明确标「旧报告无存证记录」，生成时间、分数这些字段不会显示。",
    "核验会泄露隐私吗？上传的 PDF 会被保存吗？",
    "不会。只返回摘要：编号、生成时间、送检文件名（报告封面上本来就印着的那一行）、原图 SHA-256、可疑度、风险档、证据解读、实际内核、报告文件的 SHA-256；不返回原图、证据图、下载链接、案例编号与服务器路径。上传的 PDF 只在内存里读一遍算 SHA-256，算完就丢，不落盘、不进任何存储。",
    "核验是公开 API 吗？",
    "不是。核验页是本机站点的一个页面，核验接口只给本页用：不写入 API 说明页的接口清单，不占用 API 密钥的月度额度，也不在运行状态的自检清单里。",
    # §5.7 页脚与无脚本
    "核验只做文件一致性比对，不判断图片内容与结论真假；结论为辅助线索，最终认定需人工复核。",
    "报告核验需要 JavaScript；输入、比对与结果都在浏览器里调用本机接口完成。",
)

NODE_FALLBACKS = (r"F:\node\node.exe", r"C:\Program Files\nodejs\node.exe",
                  "/usr/bin/node", "/usr/local/bin/node")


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


def _combined_copy() -> str:
    return _visible_text(_page()) + "\n" + _js()


def _slice(src: str, start_marker: str, end_marker: str) -> str:
    start = src.index(start_marker)
    return src[start: src.index(end_marker, start)]


# ------------------------------------------------------------------ 路由与自包含
def test_verify_route_serves_page():
    resp = create_app().test_client().get("/verify")
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    body = resp.get_data(as_text=True)
    assert "<title>VeriLens · 明鉴 — 报告核验</title>" in body
    for needle in ("/static/revamp/verify.css?v=20270102b",
                   "/static/revamp/verify.js?v=20270102b",
                   "/static/revamp/revamp.css?v=20270101a",
                   "/static/vendor/ak-ui.min.css"):
        assert needle in body, needle
    assert re.search(r"<script[^>]+defer[^>]+verify\.js\?v=", body)
    assert "<base" not in body


def test_no_external_resources_or_offsite_links():
    src = _page()
    for banned in ("@import", "fonts.googleapis", "jsdelivr", "unpkg", "//cdn", "cdnjs"):
        assert banned not in src, banned
    assert not re.search(r'src="https?://', src)
    assert not re.search(r'<link[^>]+href="(?:https?:)?//', src)
    assert not re.findall(r'<a\b[^>]*href="(?:https?:)?//', src)
    # 资源一律站点绝对路径
    for href in re.findall(r'<link[^>]+href="([^"]+)"', src):
        assert href.startswith("/static/"), href
    assert re.search(r'<script[^>]+src="/static/revamp/verify\.js\?v=', src)
    for href in ('href="/workbench"', 'href="/batch"', 'href="/verify"',
                 'href="/developers"', 'href="#lookup"'):
        assert href in src, href
    assert "<form" not in src
    assert "mailto:" not in src
    assert 'type="email"' not in src


def test_no_framework_words():
    src = _page()
    for word in ("vue", "react", "angular", "jquery"):
        assert not re.search(r"\b%s\b" % word, src, flags=re.I), word


def test_single_brand_image_only():
    src = _page()
    assert src.count("<img") == 1
    tag = re.search(r"<img\b[^>]*>", src).group(0)
    assert 'alt=""' in tag and 'width="34"' in tag and 'height="34"' in tag
    assert '/static/revamp/assets/mark_d1.svg' in tag


def test_no_inline_script_or_style():
    src = _page()
    assert not re.search(r"<script(?![^>]*\bsrc=)", src)
    assert "<style" not in src


# ------------------------------------------------------------------ 版本与体积
def test_asset_versions_align_and_revamp_js_not_loaded():
    src = _page()
    css_v = re.search(r'verify\.css\?v=([^"]+)"', src).group(1)
    js_v = re.search(r'verify\.js\?v=([^"]+)"', src).group(1)
    assert css_v == js_v == "20270102b", (css_v, js_v)
    assert "revamp.css?v=20270101a" in src
    assert "revamp.js" not in src
    assert re.search(r"<script[^>]+defer[^>]+verify\.js\?v=", src)


def test_asset_sizes_within_budget():
    assert PAGE.stat().st_size <= HTML_BUDGET, PAGE.stat().st_size
    assert CSS.stat().st_size <= CSS_BUDGET, CSS.stat().st_size
    assert JS.stat().st_size <= JS_BUDGET, JS.stat().st_size


def test_css_tokens_match_batch_values():
    css = _css()
    batch = BATCH_CSS.read_text(encoding="utf-8")
    for token in ("--vf-blue:#4AABEA", "--vf-teal:#35E0C8", "--vf-warn:#F5B355",
                  "--vf-err:#FF8A8A", "--vf-dim:#9AA3B5"):
        assert token in css, token
    for name, value in (("blue", "#4AABEA"), ("teal", "#35E0C8"), ("warn", "#F5B355"),
                        ("err", "#FF8A8A"), ("dim", "#9AA3B5")):
        assert ("--bt-%s:%s" % (name, value)) in batch
    assert "--vf-card:rgba(13,16,23,.72)" in css
    assert "--vf-panel:rgba(16,19,27,.78)" in css


# ------------------------------------------------------------------ 结构与无障碍
def test_sections_present_and_ids_unique():
    src = _page()
    ids = re.findall(r'\sid="([^"]+)"', src)
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    assert not dupes, dupes
    for sec in ("top", "lookup", "result", "boundary", "faq"):
        assert sec in ids, sec


def test_hook_ids_present():
    src = _page()
    for hook in ("verifyId", "idHint", "idErr", "verifyFile", "fileName", "fileClear",
                 "fileErr", "verifySubmit", "verifyAlert", "verifyLive",
                 "resultEmpty", "resultBox"):
        assert 'id="%s"' % hook in src, hook


def test_noscript_and_workbench_link():
    src = _page()
    block = _slice(src, "<noscript>", "</noscript>")
    text = _visible_text(block)
    assert "报告核验需要 JavaScript；输入、比对与结果都在浏览器里调用本机接口完成。" in text
    assert 'href="/workbench"' in block and "工作台" in text


def test_faq_exactly_six_details_only_first_open():
    src = _page()
    tags = re.findall(r'<details\b[^>]*class="vf-faq__q"[^>]*>', src)
    assert len(tags) == 6, len(tags)
    opened = [t for t in tags if re.search(r"\bopen\b", t)]
    assert len(opened) == 1
    assert re.search(r"\bopen\b", tags[0])


def test_hero_note_cta_and_h1():
    src = _page()
    hero = _slice(src, 'id="top"', "</section>")
    assert 'role="note"' in hero
    assert "<h1" in hero
    assert 'href="#lookup"' in hero and ">输入报告编号</a>" in hero
    assert 'href="/workbench"' in hero and ">工作台 →</a>" in hero


def test_topbar_nav_and_aria_current():
    src = _page()
    nav = _slice(src, '<nav class="vf-nav"', "</nav>")
    for label in ("工作台", "批量送检", "存证核验", "API 说明"):
        assert label in nav, label
    assert '<a href="/verify" aria-current="page">存证核验</a>' in nav
    assert "明鉴" in src and "报告核验" in src


def test_labels_roles_and_file_input_contract():
    src = _page()
    assert '<label class="vf-label" for="verifyId">报告编号</label>' in src
    assert 'placeholder="VL-20270102-153012-3efd03b4"' in src
    for hook in ("idErr", "fileErr", "verifyAlert"):
        assert re.search(r'id="%s"[^>]*role="alert"' % hook, src), hook
    live = re.search(r'<p[^>]*id="verifyLive"[^>]*>', src).group(0)
    assert 'role="status"' in live and 'aria-live="polite"' in live
    assert '<label class="vf-drop" for="verifyFile">' in src
    assert 'type="file" id="verifyFile" accept=".pdf,application/pdf"' in src
    # 文件输入在 drop 标签内（视觉隐藏）
    drop_block = _slice(src, '<label class="vf-drop" for="verifyFile">', "</label>")
    assert 'id="verifyFile"' in drop_block
    assert '<label class="vf-label" for="verifyFile">报告 PDF（选填）</label>' in src


# ------------------------------------------------------------------ 文案逐字
def test_copy_strings_all_present():
    hay = _combined_copy()
    missing = [s for s in COPY_STRINGS if s not in hay]
    assert not missing, "缺少成稿文案：%s" % missing


def test_state_and_error_messages_in_js():
    js = _js()
    for msg in ("请填写报告编号。",
                "没有识别到报告编号。编号应形如 VL-20270102-153012-3efd03b4（或后缀为 noimg）；可直接粘贴含编号的文字。",
                "只能上传 PDF 文件（.pdf）。",
                "这份 PDF 超过 24MB 上限，未上传。请压缩或换一份再试。",
                "你上传的文件是空的（0 字节）。",
                "核验中…", "正在核验…",
                "核验请求失败：{reason}。请确认服务是否在运行，再试一次。",
                "核验失败：{msg}",
                "还没有核验结果。在上面的表单里输入报告编号，点「核验」。",
                "未上传文件，没有做一致性比对。",
                "比对基准：服务器现存文件的现算值（旧报告无存证记录）。"):
        assert msg in js, msg


def test_no_forbidden_words_in_visible_text_and_js():
    visible = _visible_text(_page())
    js = _js()
    hits_visible = [w for w in FORBIDDEN + ("侧写",) if w in visible]
    hits_js = [w for w in FORBIDDEN + ("侧写",) if w in js]
    assert not hits_visible, "页面出现禁用词：%s" % hits_visible
    assert not hits_js, "JS 出现禁用词：%s" % hits_js


def test_internal_kernel_names_absent():
    hay = _visible_text(_page()) + "\n" + _js()
    hits = [name for name in INTERNAL_NAMES if name in hay]
    assert not hits, hits


def test_page_does_not_claim_api_counts_or_data_path():
    visible = _visible_text(_page())
    assert "22 条" not in visible and "23 条" not in visible
    assert "data-path" not in _page()


# ------------------------------------------------------------------ JS 纪律
def test_js_no_html_injection():
    js = _js()
    for banned in ("innerHTML", "insertAdjacentHTML", "document.write", "outerHTML"):
        assert banned not in js, banned
    assert "textContent" in js
    assert "createElement" in js


def test_js_no_browser_storage_but_replace_state():
    js = _js()
    for banned in ("localStorage", "sessionStorage", "document.cookie", "indexedDB"):
        assert banned not in js, banned
    assert "replaceState" in js
    assert "history.replaceState" in js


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


def test_js_required_tokens():
    js = _js()
    for needle in ("fetch(", "FormData", "credentials", "same-origin", "/verify/api/verify",
                   "24 * 1024 * 1024", "scrollIntoView", "navigator.clipboard",
                   "execCommand", "stripEnd", "replaceState", "keydown", "Enter",
                   "textContent", "createElement", "{reason}", "{msg}"):
        assert needle in js, needle


# ------------------------------------------------------------------ CSS 规矩
def test_css_discipline():
    css = _css()
    assert ":focus-visible" in css
    assert "outline:none" not in css.replace(" ", "")
    assert "@import" not in css
    assert "http://" not in css and "https://" not in css
    assert not re.search(r"(?:^|[\s,{}])(?:html|body)[^{}]*\{[^}]*overflow\s*:\s*hidden", css)
    assert "[hidden]{display:none !important}" in css


def test_css_mobile_and_sha_rules():
    css = _css()
    media = css[css.index("@media (max-width:860px)"):]
    assert "min-height:44px" in media
    assert "grid-template-columns:1fr" in media
    assert "overflow-wrap:anywhere" in media
    assert ".vf-bound{grid-template-columns:1fr}" in media
    assert "word-break:break-all" in css
    assert ".vf-sha" in css


# ------------------------------------------------------------------ 入口（跨文件）
def test_cover_has_two_verify_entries():
    src = COVER.read_text(encoding="utf-8")
    nav = _slice(src, '<nav class="nav">', "</nav>")
    cta = _slice(src, '<div class="cta">', "</div>")
    for block in (nav, cta):
        assert block.count('href="/verify"') == 1, block
        assert ">存证核验</a>" in block
    assert 'href="/batch"' in nav and 'href="/batch"' in cta
    assert src.count('href="/verify"') == 2


def test_report_has_footer_link_and_success_panel_link():
    src = REPORT.read_text(encoding="utf-8")
    footer = _slice(src, '<p class="rv-footer">', "</p>")
    assert 'href="/verify"' in footer
    assert "核验这份报告 →" in footer
    assert "/verify?report_id=" in src
    assert "encodeURIComponent(info.report_id" in src
    assert ">核验这份报告</a>" in src
    assert 'href="/batch"' not in src
    assert "revamp.css?v=20270101a" in src
    assert "revamp.js?v=20261231c" in src


def test_readme_limitation_sentence_present():
    zh = README.read_text(encoding="utf-8")
    assert "/verify" in zh and "不提供 HMAC / 签名" in zh
    assert "报告核验页（/verify）：按报告编号读取存证记录，可上传报告 PDF 比对 SHA-256；只证明文件自计算时起未变，不证明图片内容与结论为真，也不提供 HMAC / 签名。" in zh
    en = README_EN.read_text(encoding="utf-8")
    assert "/verify" in en and "HMAC" in en


# ------------------------------------------------------------------ 动态渲染过滤（QA 变异 ⑩：页面只渲染白名单字段）
RENDER_START = "function verdictOf("
RENDER_END = "/* ── 提交"


def _render_slice() -> str:
    js = _js()
    return js[js.index(RENDER_START): js.index(RENDER_END)]


def _node_bin():
    for name in ("node", "node.exe"):
        found = shutil.which(name)
        if found:
            return found
    for cand in NODE_FALLBACKS:
        if os.path.isfile(cand):
            return cand
    return None


def test_js_render_only_touches_whitelisted_fields_static():
    """静态白名单：渲染区只允许读白名单属性，禁止动态遍历 record/upload/data。

    防「删掉白名单过滤逻辑」的变异：一旦有人改成 `for (var k in rec)` 或新读
    `rec.case_id` / `data.record.path` / `upload.filename`，这里立刻红（无需 Node）。
    """
    render = _render_slice()
    allowed_rec = {
        "generated_at", "file_name", "image_sha256", "score", "risk_level", "risk_text",
        "usability_text", "reading_headline", "kernel_label", "sha256", "size",
    }
    rec_props = set(re.findall(r"\brec\.([A-Za-z_][A-Za-z0-9_]*)", render))
    assert rec_props <= allowed_rec, sorted(rec_props - allowed_rec)

    allowed_data = {
        "report_id", "checked_at", "found", "recorded", "file_present", "file_intact",
        "record", "file", "upload",
    }
    data_props = set(re.findall(r"\bdata\.([A-Za-z_][A-Za-z0-9_]*)", render))
    assert data_props <= allowed_data, sorted(data_props - allowed_data)

    allowed_upload = {"sha256", "size", "matched", "baseline"}
    up_props = set(re.findall(r"\bup\.([A-Za-z_][A-Za-z0-9_]*)", render))
    assert up_props <= allowed_upload, sorted(up_props - allowed_upload)

    allowed_file = {"sha256", "size"}
    file_props = set(re.findall(r"\bfile\.([A-Za-z_][A-Za-z0-9_]*)", render))
    assert file_props <= allowed_file, sorted(file_props - allowed_file)

    # 渲染区不得动态遍历对象（一旦新增 `for (var k in rec)` / `Object.keys(rec)` 即红）
    assert not re.search(r"for\s*\([^)]*\bin\b", render)
    assert "Object.keys" not in render and "Object.entries" not in render
    for banned in ("case_id", "saved_path", "download_url", "orig_url", "evidence_images",
                   "kernel_used", "recorded_at", "uploads/", "/media/", ".path"):
        assert banned not in render, banned

    # kvRows 只按固定字段取数，且不含任何循环
    kv = _js()[_js().index("function kvRows("): _js().index("/* ── 上传比对块")]
    assert "for (" not in kv and "Object." not in kv
    assert "rec[" not in kv and "data.record[" not in kv


_RENDER_SHIM = r"""
function FakeNode(tag) {
  this.tagName = String(tag || '').toUpperCase();
  this.className = '';
  this.textContent = '';
  this.children = [];
  this.parentNode = null;
  this.hidden = false;
  this.attrs = {};
  this.style = {};
  this.files = [];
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
var LAST_URL = '';
var __nodes = {
  resultBox: new FakeNode('div'),
  resultEmpty: new FakeNode('p'),
  verifyLive: new FakeNode('p')
};
var D = {
  createElement: function (tag) { return new FakeNode(tag); },
  getElementById: function (key) { return __nodes[key] || null; }
};
var W = { history: { replaceState: function (state, title, u) { LAST_URL = u; } } };
function allText(node) {
  var out = [];
  if (!node) { return ''; }
  if (node.textContent) { out.push(String(node.textContent)); }
  if (node.attrs) { out.push(JSON.stringify(node.attrs)); }
  if (node.className) { out.push(String(node.className)); }
  for (var i = 0; i < node.children.length; i++) { out.push(allText(node.children[i])); }
  return out.join('\n');
}
"""


def _render_script(body: str) -> str:
    js = _js()
    consts = js[js.index("var EXT_RE"): js.index("/* ── 错误位")]
    render = _render_slice()
    return _RENDER_SHIM + "\n" + consts + "\n" + render + "\n" + body


_POISON_BODY = r"""
var rid = 'VL-20270102-153012-3efd03b4';
var shaR = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
var shaU = 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';
var rec = {
  generated_at: '2027-01-02 15:30:12', sha256: shaR, size: 123,
  file_name: 'ok.png', image_sha256: 'cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc', score: 87,
  risk_level: '高', risk_text: '高风险', kernel_label: '手机截图',
  usability_text: '可用 · 仅供辅助筛查', reading_headline: '一句结论',
  case_id: 'SECRET_CASE', path: 'C:/SECRET/path.pdf', saved_path: 'C:/SECRET/uploads/x.png',
  download_url: '/api/report/download/SECRET', orig_url: '/media/uploads/SECRET/orig.png',
  evidence_images: [{ path: '/media/artifacts/SECRET/heat.png' }],
  kernel_used: 'SECRET_KERNEL', recorded_at: 'SECRET_RECORDED', extra_field: 'SECRET_EXTRA'
};
var data = {
  report_id: rid, checked_at: '2027-01-02 15:33:00', found: true, recorded: true,
  file_present: true, file_intact: true, record: rec,
  file: { sha256: shaR, size: 123, path: 'C:/SECRET/file.pdf', case_id: 'SECRET_FILE_CASE' },
  upload: { sha256: shaU, size: 456, matched: false, baseline: 'record',
            filename: 'SECRET_UPLOAD.pdf', case_id: 'SECRET_UPLOAD_CASE' },
  case_id: 'SECRET_DATA_CASE', saved_path: 'SECRET_DATA_PATH', download_url: 'SECRET_DL',
  orig_url: 'SECRET_ORIG', evidence_images: ['SECRET_EVIDENCE'], kernel_used: 'SECRET_DATA_KERNEL',
  path: 'C:/SECRET/data.pdf', extra: 'SECRET_DATA_EXTRA'
};
renderResult(data);
var out = allText(D.getElementById('resultBox')) + '\n' + LAST_URL;
var banned = ['SECRET', 'case_id', 'saved_path', 'download_url', 'orig_url', 'evidence_images',
              'kernel_used', 'raw_analysis', '/media/', 'uploads/', 'C:/'];
for (var i = 0; i < banned.length; i++) {
  if (out.indexOf(banned[i]) >= 0) {
    console.error('LEAK ' + banned[i] + ' :: ' + out);
    process.exit(3);
  }
}
var labels = kvRows(data).map(function (r) { return r[0]; });
var wantLabels = ['报告编号', '生成时间', '送检文件', '送检原图 SHA-256', '可疑度', '风险档',
                  '证据解读', '实际内核', '报告文件 SHA-256（存证记录）',
                  '报告文件大小（存证记录）', '服务器上的报告文件', '本次计算时间'];
if (labels.join('|') !== wantLabels.join('|')) {
  console.error('LABELS ' + labels.join('|'));
  process.exit(4);
}
var need = ['文件不一致', 'ok.png', '手机截图', '87 / 100', '高（高风险）',
            '可用 · 仅供辅助筛查', '一句结论', shaR, shaU, '一致', '不一致',
            '2027-01-02 15:33:00', '报告编号', rid,
            '?report_id=' + encodeURIComponent(rid)];
for (var j = 0; j < need.length; j++) {
  if (out.indexOf(need[j]) < 0) {
    console.error('MISSING ' + need[j] + ' :: ' + out);
    process.exit(5);
  }
}
console.log('OK');
"""

_NOT_FOUND_POISON_BODY = r"""
var rec = { generated_at: 'X', file_name: 'SECRET_NAME.png', sha256: 'SECRET_RECORD_SHA',
            case_id: 'SECRET_CASE', kernel_used: 'SECRET_KERNEL' };
var data = {
  report_id: 'VL-20990101-000000-deadbeef', checked_at: '2027-01-02 15:33:00',
  found: false, recorded: false, file_present: false, file_intact: null,
  record: rec, file: { sha256: 'SECRET_FILE_SHA', size: 1 }, upload: { sha256: 'SECRET_UP_SHA', size: 2 },
  case_id: 'SECRET_DATA_CASE', download_url: 'SECRET_DL'
};
renderResult(data);
var out = allText(D.getElementById('resultBox')) + '\n' + LAST_URL;
if (out.indexOf('未找到该编号的报告') < 0) { console.error('MISSING VERDICT'); process.exit(2); }
if (out.indexOf('SECRET') >= 0 || out.indexOf('SECRET_NAME') >= 0) {
  console.error('LEAK :: ' + out); process.exit(3);
}
var leftovers = ['已找到该报告', '送检文件', '报告文件 SHA-256', '手机截图', 'ok.png'];
for (var i = 0; i < leftovers.length; i++) {
  if (out.indexOf(leftovers[i]) >= 0) {
    console.error('SHOULD NOT RENDER ' + leftovers[i] + ' :: ' + out);
    process.exit(4);
  }
}
console.log('OK');
"""


def test_node_render_ignores_extra_record_and_upload_fields():
    """Node 轻量执行：给后端塞满 case_id/path/download_url/原图/证据图/kernel_used 等字段，

    `renderResult` 的输出文本/属性/class 里一个都不许出现；KV 标签只能是白名单 12 行。
    """
    node = _node_bin()
    if not node:
        pytest.skip("本机没有 Node，跳过渲染过滤可执行断言（静态白名单用例已过）")
    proc = subprocess.run([node], input=_render_script(_POISON_BODY),
                          text=True, capture_output=True, timeout=60)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert "OK" in proc.stdout


def test_node_render_not_found_ignores_poisoned_record_fields():
    """found:false 时即使响应里夹带 record/file/upload 的敏感字段，也不渲染任何存证行。"""
    node = _node_bin()
    if not node:
        pytest.skip("本机没有 Node，跳过渲染过滤可执行断言（静态白名单用例已过）")
    proc = subprocess.run([node], input=_render_script(_NOT_FOUND_POISON_BODY),
                          text=True, capture_output=True, timeout=60)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert "OK" in proc.stdout


# ------------------------------------------------------------------ 可选：Node 真跑提取/规范化/收尾去句号
def test_node_normalize_and_strip_end():
    node = None
    for name in ("node", "node.exe"):
        node = shutil.which(name)
        if node:
            break
    if not node:
        for cand in NODE_FALLBACKS:
            if os.path.isfile(cand):
                node = cand
                break
    if not node:
        pytest.skip("本机没有 Node，跳过可执行断言（结构断言已过）")

    js = _js()
    block = js[js.index("var EXT_RE"): js.index("/* ── 错误位")]
    script = block + r"""
var cases = [
  [normalizeId('  vl-20270102-153012-3EFD03B4 '), 'VL-20270102-153012-3efd03b4'],
  [normalizeId('VL-20270102-153012-NOIMG'), 'VL-20270102-153012-noimg'],
  [normalizeId('../x'), ''],
  [normalizeId('VL-2027-1'), ''],
  [extractId('报告编号：VL-20270102-153012-3efd03b4，生成时间 15:30:12'), 'VL-20270102-153012-3efd03b4'],
  [extractId('先 VL-20270102-153012-3EFD03B4 后 VL-20270103-153012-3efd03b4'), 'VL-20270102-153012-3efd03b4'],
  [extractId('没有编号'), ''],
  [stripEnd('核验失败：错误。'), '核验失败：错误'],
  [fmtSize(184320), '180.0 KB']
];
for (var i = 0; i < cases.length; i++) {
  if (cases[i][0] !== cases[i][1]) {
    console.error('CASE ' + i + ' got: ' + cases[i][0]);
    process.exit(2);
  }
}
console.log('OK');
"""
    proc = subprocess.run([node], input=script, text=True, capture_output=True, timeout=60)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert "OK" in proc.stdout
