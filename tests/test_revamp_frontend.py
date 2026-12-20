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
