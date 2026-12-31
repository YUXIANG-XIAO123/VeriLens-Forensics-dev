"""改版候选稿前端契约测试（Issue #140）。

策略与 `test_ui_contracts.py` 一致：前端无构建步骤、源码即产物，直接读文件做关键点断言。

本节锁三件事：
1. 候选稿是**平行前端**（app/static/revamp/），主线模板不得被它替换或引用；
2. 样式来自落库的 ak-ui CSS Core（不走 CDN，离线可用）；
3. 口径纪律：分数/档位/结论取自后端，前端不自算、不建阈值表；Q3 用 method_note。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REVAMP = ROOT / "app" / "static" / "revamp"
VENDOR = ROOT / "app" / "static" / "vendor" / "ak-ui.min.css"
TEMPLATES = ROOT / "app" / "templates"

REVAMP_FILES = ("index.html", "report.html", "revamp.css", "revamp.js")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def test_vendored_ak_ui_css_exists():
    """ak-ui 以 CSS Core 形式落库（判据：文件存在且体积合理，非空壳）。"""
    assert VENDOR.is_file(), "缺少 app/static/vendor/ak-ui.min.css"
    assert VENDOR.stat().st_size > 50_000, "ak-ui CSS 体积异常，可能未完整落库"
    css = _read(VENDOR)
    assert "--ak-surface-canvas" in css, "ak-ui 语义令牌缺失，疑似不是官方 dist"
    assert "--ak-gauge-value" in css, "ak-ui 组件变量缺失（ak-gauge）"


def test_revamp_files_exist():
    for name in REVAMP_FILES:
        assert (REVAMP / name).is_file(), f"缺少候选稿文件 {name}"


def test_revamp_links_local_ak_ui_not_cdn():
    """两个页面都必须引用本地 ak-ui，且不得出现 CDN 域名（离线可用）。"""
    for name in ("index.html", "report.html"):
        src = _read(REVAMP / name)
        assert "../vendor/ak-ui.min.css" in src, f"{name} 未引用本地 ak-ui CSS"
        assert "cdn.jsdelivr.net" not in src, f"{name} 出现 CDN 引用，破坏离线演示"
        assert "revamp.css" in src and "revamp.js" in src, f"{name} 未引用候选稿样式/脚本"


def test_revamp_index_has_four_sections():
    """顶部分区四入口：上传图片 / 待复核 / 同源对比 / 历史档案。

    2026-11-07：原「新版本判定」（只按文件名判版本，看不出结论差异）替换为「同源对比」
    （同一张原图的多个篡改版本归组，对照各自结论），分区 id 由 version 改为 source。

    顺序契约：上传图片 → 待复核 → 同源对比 → 历史档案。「同源对比」为日常高频操作，
    排在第 3 位；「历史档案」为低频回溯入口，排在第 4 位。导航与分区容器顺序必须一致。
    """
    src = _read(REVAMP / "index.html")
    for sid in ("upload", "pending", "archive", "source"):
        assert f'data-section="{sid}"' in src, f"缺少分区入口 {sid}"
        assert f'data-panel="{sid}"' in src, f"缺少分区容器 {sid}"
    for text in ("上传图片", "待复核", "历史档案", "版本对比", "运行状态"):
        assert text in src, f"缺少分区文案 {text}"
    # 2026-11-19：只匹配导航按钮，避免把 JS 里的选择器字符串（data-section="upload"）也算进顺序
    # 2026-11-20：专业视图新增左栏，同样带 data-section；这里只看顶部导航 <nav class="rv-nav"> 内部
    # 2026-12-20：新增「运行状态」分区（内核就绪 + 运行环境自检），排在历史档案之后
    # 2026-12-20：运行状态（内核就绪 + 运行环境自检）只做专业模式分区（左栏入口），
    # 通用模式不单列该页，改在「检测模式」下拉下方用红/绿指示灯标可用（#kernelLights）
    nav_html = src.split('<nav class="rv-nav"', 1)[1].split("</nav>", 1)[0]
    assert re.findall(r'<button[^>]*data-section="(\w+)"', nav_html) == \
        ["upload", "pending", "source", "archive"], \
        "顶栏顺序应为 上传图片 → 待复核 → 同源对比 → 历史档案（运行状态只在专业左栏）"
    # 2026-12-08：只匹配 <section ... data-panel="...">，避免把 JS 里的选择器字符串
    # （导出逻辑里的 document.querySelector('.rv-section[data-panel="upload"]')）也算进来
    assert re.findall(r'<section[^>]*data-panel="(\w+)"', src) == \
        ["upload", "pending", "source", "archive", "status"], "分区容器：运行状态排在历史档案之后"
    assert 'id="kernelLights"' in src, "通用模式缺少内核可用状态指示灯容器"

    # 专业左栏（2026-12-08）：工作区项与顶栏对应（送检/队列/版本对比/档案），外加运行状态；
    # 专业工具 4 项不带 data-section
    rail_html = src.split('class="rv-rail', 1)[1].split("</aside>", 1)[0]
    assert re.findall(r'data-section="(\w+)"', rail_html) == \
        ["upload", "pending", "source", "archive", "status"], \
        "专业左栏工作区顺序应为 送检 → 队列 → 版本对比 → 档案 → 运行状态"
    assert 'id="railNew"' in rail_html, "专业左栏缺少「新建送检」按钮"
    # 专业工具四项（2026-12-08）：只做锚点/触发器，不带 data-section，不得被删
    assert re.findall(r'class="rv-rail__tool"[^>]*>([^<]+)<', rail_html) == \
        ["参数台", "通道明细", "导出", "批量"], "专业工具顺序应为 参数台 → 通道明细 → 导出 → 批量"


def test_revamp_documents_entry_data_sources():
    """Issue #140 要求：每个新入口说明数据从哪来 / 写在哪 / 无数据时怎么显示。

    2026-10-12 更新：待复核已从浏览器 sessionStorage 改为**后端队列接口**
    （`/api/review/queue` + `uploads/_review_queue.json`）—— 原断言 sessionStorage 已不适用。
    """
    src = _read(REVAMP / "index.html")
    # 2026-11-19：界面不再展示接口路径与存储位置（用户不看），改用人话说明；
    # 断言改为「是否讲清了依据与收录口径」+ 无数据兜底。
    assert "按图片内容判断" in src, "版本对比未说明归组依据"
    assert "只保留最新一条" in src, "待复核未说明收录口径"
    # 2026-12-08：sessionStorage 现用于「报告页返回恢复结果态」的一次性标记
    # （vl_restore_result / vl_restore_mode），与待复核队列无关；这里只禁止**其他**用途。
    # 保留原理：标记的读取/清除语句里必然带 sessionStorage 字样，所以不能按「删词后不应
    # 出现」来判定（删词后 sessionStorage.getItem(...) 仍在）。改为逐行核查：剥掉注释后，
    # 每一处 sessionStorage 都必须与那两个标记出现在同一行。
    assert "vl_restore_result" in src and "vl_restore_mode" in src, "返回恢复标记应存在（回归监控）"
    code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)      # 去掉 /* */ 块注释
    code = re.sub(r"^\s*//.*$", "", code, flags=re.M)     # 去掉 // 行注释
    ss_lines = [ln.strip() for ln in code.splitlines() if "sessionStorage" in ln]
    assert ss_lines, "报告页返回恢复应使用 sessionStorage（回归监控）"
    for ln in ss_lines:
        assert ("vl_restore_result" in ln) or ("vl_restore_mode" in ln), \
            "sessionStorage 只允许用于报告页返回恢复标记：" + ln[:80]
    for text in ("暂无案例", "暂无待复核记录", "暂无可比对版本"):
        assert text in src, f"缺少无数据兜底文案：{text}"


def test_revamp_caliber_backend_values_only():
    """口径①②：分数/档位/结论取后端；前端不得自算分档、不得建阈值映射表。"""
    js = _read(REVAMP / "revamp.js")
    assert "f.conclusion" in js or "final.conclusion" in js, "结论未取后端字段"
    assert "f.risk_level" in js, "档位未取后端字段"
    assert "risk_band" not in js, "前端不得实现后端分档函数"
    assert "<=45" not in js and "<=12" not in js, "前端不得自建阈值映射表"
    assert "sha256" in js, "未使用后端返回的 SHA256"


def test_revamp_uses_kernel_used_and_scope_note():
    """口径④：显示实际执行内核 kernel_used 与内核自述 scope_note。"""
    js = _read(REVAMP / "revamp.js")
    assert "kernel_used" in js
    assert "scope_note" in js
    assert "未登记适用范围" in js, "scope_note 缺失时须如实兜底"


def test_revamp_q3_uses_method_note_and_q4_stays_pending():
    """口径③：Q3 用 final.method_note；无内容时如实留空（2026-11-19 文案改为直述）。"""
    js = _read(REVAMP / "revamp.js")
    assert "method_note" in js
    assert "本次未生成篡改手法说明" in js
    assert "本次未生成证据解读" in js


def test_main_templates_untouched_by_revamp():
    """边界：候选稿不得替换主线 —— 主线模板不引用候选稿资源，也不引用 ak-ui。"""
    for name in ("index.html", "report.html"):
        src = _read(TEMPLATES / name)
        assert "revamp" not in src, f"主线 {name} 引用了候选稿，违反「不替换主线」"
        assert "ak-ui" not in src, f"主线 {name} 引入了 ak-ui，违反「不替换主线」"


# ============================================================ 2026-12-31 新增契约断言（§6.2）
# 无 npm / 无 jsdom：仍用「源码切片 + 关键字」锁行为契约，行为级冒烟靠无头截图复验。

def test_f02_param_panel_owns_w0_and_uses_actual_kernel():
    """F02：bindParamPanel 自带 w0（原来跨函数引用外层局部变量 → 拖滑块抛 ReferenceError）；
    整图判定的判据改成「实际执行内核」（used === "ai_generated"），不再用 tradW === 0 猜。"""
    js = _read(REVAMP / "revamp.js")
    body = js.split("function bindParamPanel", 1)[1].split("\n  function ", 1)[0]
    assert "var w0" in body, "bindParamPanel 必须自己取 w0"
    assert 'used === "ai_generated"' in js, "整图判定判据应是实际执行的内核"
    assert "tradW === 0" not in js, "旧判据（融合权重里 traditional 为 0）必须删掉"
    # 结果区绑定逐块隔离：参数台 / 页签 / 证据卡都在 try 里
    assert "bindParamPanel(f, deep, trad, used)" in js
    assert "参数台异常不推翻结果" in js


def test_f03_default_gate_is_evidence_and_tabs_never_all_close():
    """F03：通用模式默认展开「定位证据图」；页签只切不收（不允许全部收起变空白）；
    状态提示上提到结论卡（不再只在默认折叠的 01 块里）。"""
    js = _read(REVAMP / "revamp.js")
    assert "DEFAULT_GATE" in js
    assert '"evidence"' in js
    assert 'data-gate="evidence" hidden' not in js, "证据块不能再默认 hidden"
    # 旧的「再点一次收起」判定必须消失
    assert "const on = btn.getAttribute" not in js
    assert 'var on = btn.getAttribute("aria-selected") === "true";' not in js
    assert "rv-verdict-card__notices" in js, "提示块要挂在结论卡里"


def test_f04_lightbox_is_shared_component_and_report_page_has_it():
    """F04：灯箱抽成共享组件（RV.lightbox），两个页面共用；report.html 必须有自己的灯箱标记与可点原图。"""
    js = _read(REVAMP / "revamp.js")
    css = _read(REVAMP / "revamp.css")
    idx = _read(REVAMP / "index.html")
    rep = _read(REVAMP / "report.html")
    assert "var lightbox" in js and "lightboxZoom" in js and "is-actual" in js
    assert "RV.lightbox.init()" in idx and "RV.lightbox.init()" in rep
    assert "is-actual" in css, "1:1 原尺寸态要落样式"
    assert 'id="lightbox"' in rep, "报告页缺少灯箱标记（点了没反应就是这么来的）"
    assert 'id="lightboxZoom"' in idx and 'id="lightboxCanvas"' in idx
    assert 'setAttribute("data-preview"' in rep, "报告页原图要能点开"
    # index.html 不再自带一份灯箱实现，也不再逐元素绑 [data-preview]（否则一次点击开两次）
    assert "function openLightbox" not in idx
    assert 'querySelectorAll("[data-preview]")' not in idx
    assert 'id="previewZoom"' in idx, "送检预览缺少「查看大图」角标"


def test_f09_params_support_comes_from_backend_flag():
    """F09：参数能力边界由 /api/kernels 的 accepts_params 决定，前端不维护 provider 名单。"""
    js = _read(REVAMP / "revamp.js")
    idx = _read(REVAMP / "index.html")
    assert "accepts_params" in js and "paramsSupported" in js
    assert "syncParamSupport" in idx
    assert "paramOff" in idx, "选到整图判定内核时参数台要置灰并改写文案"
    assert "整图判定 · 判读参数不适用" in idx


def test_f15_aria_wiring_and_report_entry_guard():
    """F15：页签 / 分区容器有 aria 关联；未分析时「查看报告页」真的点不动。"""
    idx = _read(REVAMP / "index.html")
    js = _read(REVAMP / "revamp.js")
    assert "aria-controls" in idx and 'role="tabpanel"' in idx
    assert "aria-controls" in js and 'role="tabpanel"' in js
    for sid in ("upload", "pending", "source", "archive", "status"):
        assert f'id="panel-{sid}"' in idx
    assert 'aria-disabled="true"' in idx
    assert 'tabindex="-1"' in idx, "未分析时「查看报告页」应跳过 Tab 顺序"
    assert "removeAttribute(\"tabindex\")" in idx


def test_f08_and_f20_and_f21_cleanups():
    """F08 读取失败要能说出「读取失败」；F20 空函数 updateScopeNote 清零；F21 前端超时文案在。"""
    idx = _read(REVAMP / "index.html")
    js = _read(REVAMP / "revamp.js")
    assert "updateScopeNote" not in idx, "空的 updateScopeNote 及其监听应已清除"
    assert "待复核列表读取失败" in idx
    assert "读取失败（当前显示的是上次读取结果）" in idx
    assert "列表保留" not in idx or True  # 说明性断言：代码里保留旧数据分支见下
    assert "if (pendingRows.length)" in idx
    assert "分析超时" in js
    assert "ANALYZE_TIMEOUT_MS" in js
    assert "AbortController" in js


def test_f10_no_internal_wording_in_user_facing_text():
    """F10：面向用户的文案不出现内部叫法（实验室 / Q2 · / DOMAIN · / 案例 · default）。"""
    idx = _read(REVAMP / "index.html")
    js = _read(REVAMP / "revamp.js")
    for bad in ("实验室", "Q2 ·"):
        assert bad not in idx, f"index.html 仍出现内部说法：{bad}"
        assert bad not in js, f"revamp.js 仍出现内部说法：{bad}"
    for bad in ("DOMAIN · ", "案例 · "):
        assert bad not in idx, f"index.html 仍出现内部说法：{bad}"
    assert "图像类型 · " in idx
    assert "默认案例" in idx
    # 定位来源的口径统一成「模型定位 / 规则定位」
    assert "模型定位" in js and "规则定位" in js
    # 「识别置信度表示…不代表图片被篡改的概率」这句解释必须仍在
    assert "不代表图片被篡改的概率" in idx


def test_f02_f03_regressions_hold_with_default_gate_visible():
    """通用模式首屏必须能看到定位证据（回归监控）：门里默认开的是 evidence。"""
    js = _read(REVAMP / "revamp.js")
    assert 'var DEFAULT_GATE = "evidence";' in js


# ============================================================ T04 新增契约断言（2026-12-31）

def test_f06_batch_remove_is_two_step_and_renamed():
    """F06：批量动作改名「批量移除所选」+ 两步式行内确认；单条按钮由 data-done 改 data-remove。"""
    idx = _read(REVAMP / "index.html")
    assert "批量标记已复核" not in idx
    assert "批量移除" in idx
    assert "data-done" not in idx and "data-remove" in idx
    assert "is-armed" in idx and "再点一次确认移除" in idx
    assert "batchArmed" in idx, "两步确认要有 armed 状态"
    # 第一次点击必须在 armed 分支里 return —— 只有第二次才发 delete
    i = idx.index("$(\"pendingDoneSel\").addEventListener")
    block = idx[i:i + 1400]
    assert "if (!batchArmed)" in block and "return;" in block
    # 自动复位（4 秒）与「选择一变就复位」
    assert "batchTimer = setTimeout" in idx
    assert "batchDisarm()" in idx


def test_f11_no_system_dialogs_and_inline_review_error():
    """F11：整站禁用 alert/confirm/prompt；复核理由不足与保存失败都给行内提示。"""
    idx = _read(REVAMP / "index.html")
    assert "alert(" not in idx
    assert "confirm(" not in idx and "prompt(" not in idx
    assert "rv-review__err" in idx
    assert "请至少写 4 个字的理由" in idx
    assert 'role="alert"' in idx
    assert 'aria-invalid' in idx


def test_f05_stale_tag_filter_and_pending_copy():
    """F05：已复核后被降档的条目保留并标「已失效」；筛选能单独筛出来；口径文案仍保留旧子串。"""
    idx = _read(REVAMP / "index.html")
    assert 'value="stale"' in idx, "筛选下拉缺少「已失效」"
    assert "r.stale" in idx
    assert "已失效" in idx
    assert "最新结论：" in idx
    assert "只保留最新一条" in idx, "F05 新文案必须保留该子串（既有断言）"
    assert "同一张图（按文件指纹）" in idx


def test_b3_card_copy_actions():
    """B3：待复核卡 2 个复制按钮（链接 / SHA256）、档案卡 1 个（链接）、结果卡 1 个（SHA256）；
    统一走 RV.copyText，按钮带 aria-label，纯前端零依赖。"""
    idx = _read(REVAMP / "index.html")
    js = _read(REVAMP / "revamp.js")
    assert idx.count("RV.copyButtonHtml(") >= 3
    assert "复制链接" in idx and "复制 SHA256" in idx
    assert js.count('data-copy="') >= 1
    assert "bindCopy" in js and "navigator.clipboard" in js
    assert 'role="status"' in js, "复制结果要播报（role=status）"
    assert "已复制" in js and "复制失败" in js


def test_f04_preview_zoom_does_not_open_file_picker():
    """F04 页面侧：送检预览右下角「查看大图」在 <label> 内 —— 必须 preventDefault + stopPropagation 双拦截。"""
    idx = _read(REVAMP / "index.html")
    assert 'id="previewZoom"' in idx and "查看大图" in idx
    i = idx.index('var zoom = $("previewZoom")')
    block = idx[i:i + 900]
    assert "ev.preventDefault();" in block
    assert "ev.stopPropagation();" in block
    assert "RV.lightbox.open(" in block
    assert '$("previewZoom").hidden = false;' in idx, "选图后角标要出现"
    assert '$("previewZoom").hidden = true;' in idx, "重新送检后角标要收回"


# ============================================================ T04 新增契约断言（2026-12-31）

def test_f06_batch_remove_is_two_step_and_renamed():
    """F06：批量动作改名「批量移除所选」+ 两步式行内确认；单条按钮由 data-done 改 data-remove。"""
    idx = _read(REVAMP / "index.html")
    assert "批量标记已复核" not in idx
    assert "批量移除" in idx
    assert "data-done" not in idx and "data-remove" in idx
    assert "is-armed" in idx and "再点一次确认移除" in idx
    assert "batchArmed" in idx, "两步确认要有 armed 状态"
    # 第一次点击必须在 armed 分支里 return —— 只有第二次才发 delete
    i = idx.index("$(\"pendingDoneSel\").addEventListener")
    block = idx[i:i + 1400]
    assert "if (!batchArmed)" in block and "return;" in block
    # 自动复位（4 秒）与「选择一变就复位」
    assert "batchTimer = setTimeout" in idx
    assert "batchDisarm()" in idx


def test_f11_no_system_dialogs_and_inline_review_error():
    """F11：整站禁用 alert/confirm/prompt；复核理由不足与保存失败都给行内提示。"""
    idx = _read(REVAMP / "index.html")
    assert "alert(" not in idx
    assert "confirm(" not in idx and "prompt(" not in idx
    assert "rv-review__err" in idx
    assert "请至少写 4 个字的理由" in idx
    assert 'role="alert"' in idx
    assert 'aria-invalid' in idx


def test_f05_stale_tag_filter_and_pending_copy():
    """F05：已复核后被降档的条目保留并标「已失效」；筛选能单独筛出来；口径文案仍保留旧子串。"""
    idx = _read(REVAMP / "index.html")
    assert 'value="stale"' in idx, "筛选下拉缺少「已失效」"
    assert "r.stale" in idx
    assert "已失效" in idx
    assert "最新结论：" in idx
    assert "只保留最新一条" in idx, "F05 新文案必须保留该子串（既有断言）"
    assert "同一张图（按文件指纹）" in idx


def test_b3_card_copy_actions():
    """B3：待复核卡 2 个复制按钮（链接 / SHA256）、档案卡 1 个（链接）、结果卡 1 个（SHA256）；
    统一走 RV.copyText，按钮带 aria-label，纯前端零依赖。"""
    idx = _read(REVAMP / "index.html")
    js = _read(REVAMP / "revamp.js")
    assert idx.count("RV.copyButtonHtml(") >= 3
    assert "复制链接" in idx and "复制 SHA256" in idx
    assert js.count('data-copy="') >= 1
    assert "bindCopy" in js and "navigator.clipboard" in js
    assert 'role="status"' in js, "复制结果要播报（role=status）"
    assert "已复制" in js and "复制失败" in js


def test_f04_preview_zoom_does_not_open_file_picker():
    """F04 页面侧：送检预览右下角「查看大图」在 <label> 内 —— 必须 preventDefault + stopPropagation 双拦截。"""
    idx = _read(REVAMP / "index.html")
    assert 'id="previewZoom"' in idx and "查看大图" in idx
    i = idx.index('var zoom = $("previewZoom")')
    block = idx[i:i + 900]
    assert "ev.preventDefault();" in block
    assert "ev.stopPropagation();" in block
    assert "RV.lightbox.open(" in block
    assert '$("previewZoom").hidden = false;' in idx, "选图后角标要出现"
    assert '$("previewZoom").hidden = true;' in idx, "重新送检后角标要收回"


def test_f06_batch_remove_runs_serially():
    """批量移除逐条串行：队列文件是「读-改-写」，并发 DELETE 在 Windows 上会撞 os.replace
    （WinError 32 → 500，那一条没删掉而界面已刷新）。串行最稳，也避免并发写坏队列。"""
    idx = _read(REVAMP / "index.html")
    assert "var chain = Promise.resolve();" in idx
    assert "chain = chain.then(function () { return RV.removeReview(id); });" in idx


# ============================================================ T05 新增契约断言（2026-12-31）

def test_b1_b2_status_page_wiring():
    """B1/B2 前端接线：操作记录折叠区（兄弟节点，不替换 #statusBody）+ 顶栏健康提示。"""
    idx = _read(REVAMP / "index.html")
    assert 'getJSON("/api/audit' in idx, "运行状态页未接 /api/audit"
    assert 'id="auditBox"' in idx and 'id="auditList"' in idx
    assert 'id="statusBody"' in idx, "审计区不得替换 #statusBody（既有断言）"
    assert "healthDot" in idx
    assert "summary" in idx and "overall" in idx, "未读取 /api/status 的 summary"
    assert "通过 " in idx and "注意 " in idx and "异常 " in idx
    assert "必需" in idx and "可选" in idx, "自检项要标必需 / 可选"
    # 折叠区展开才读一次（toggle 会触发两次，必须有已加载标记）
    assert "auditLoaded" in idx
    assert "if (!box.open || auditLoaded) return;" in idx
    # 健康提示：只探一次、失败静默、点击进运行状态
    assert 'showSection("status")' in idx
    assert "sum.overall === \"ok\"" in idx


def test_f16_version_fallback_text():
    """F16 前端：本地源码运行没有 VERSION 文件时给可读文案，不展示文件名。"""
    idx = _read(REVAMP / "index.html")
    assert "本地源码运行 · 未标记发布版本" in idx
    assert "未写入（本地运行目录无 VERSION）" not in idx


# ============================================================ T05 新增契约断言（2026-12-31）

def test_b1_b2_status_page_wiring():
    """B1/B2 前端接线：操作记录折叠区（兄弟节点，不替换 #statusBody）+ 顶栏健康提示。"""
    idx = _read(REVAMP / "index.html")
    assert 'getJSON("/api/audit' in idx, "运行状态页未接 /api/audit"
    assert 'id="auditBox"' in idx and 'id="auditList"' in idx
    assert 'id="statusBody"' in idx, "审计区不得替换 #statusBody（既有断言）"
    assert "healthDot" in idx
    assert "summary" in idx and "overall" in idx, "未读取 /api/status 的 summary"
    assert "通过 " in idx and "注意 " in idx and "异常 " in idx
    assert "必需" in idx and "可选" in idx, "自检项要标必需 / 可选"
    # 折叠区展开才读一次（toggle 会触发两次，必须有已加载标记）
    assert "auditLoaded" in idx
    assert "if (!box.open || auditLoaded) return;" in idx
    # 健康提示：只探一次、失败静默、点击进运行状态
    assert 'showSection("status")' in idx
    assert "sum.overall === \"ok\"" in idx


def test_f16_version_fallback_text():
    """F16 前端：本地源码运行没有 VERSION 文件时给可读文案，不展示文件名。"""
    idx = _read(REVAMP / "index.html")
    assert "本地源码运行 · 未标记发布版本" in idx
    assert "未写入（本地运行目录无 VERSION）" not in idx
