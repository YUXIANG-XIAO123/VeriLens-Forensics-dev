"""前端模板契约测试（Issue #75 / #96 验收线）。

运行：pytest tests/test_ui_contracts.py -q

策略：前端无构建步骤、模板即源码，直接读取模板做关键点断言。覆盖：
- Issue #75/#84：scope_note 下发后前端不再硬编码内核→适用说明映射表；四问区块；多内核呈现
- Issue #96：置信度语义说明、阶段化提示（估算）、桌面左右布局与移动端单列
"""
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "templates"


def _read(name: str) -> str:
    return (TEMPLATES / name).read_text(encoding="utf-8")


# ------------------------------------------------------------------ Issue #75（含 #84）
def test_index_no_hardcoded_kernel_scope_map():
    """上传页不得再维护 provider→适用说明 的硬编码映射表（scope_note 由 /api/kernels 下发）。"""
    src = _read("index.html")
    assert "KERNEL_INFO" not in src, "旧硬编码映射表 KERNEL_INFO 必须删除"
    assert "kernelScopeText" in src           # 统一从 KERNEL_INDEX 取 scope_note
    assert "未登记适用范围" in src              # 未登记时的如实兜底文案


def test_index_result_shows_kernel_used_and_scope():
    """结果页显示实际执行内核 + 适用域声明（kernel_used + scope_note）。"""
    src = _read("index.html")
    assert 'id="rKernelUsed"' in src
    assert 'id="rScopeNote"' in src


def test_report_four_question_blocks():
    """报告页四连问骨架：Q1 结论 / Q2 定位 / Q3 手法 / Q4 证据解读，暂缺也保留区块并如实标注。

    2026-10-30（Issue #188 规格 v1.2）：Q4 由「改了有什么后果」改为「这次结果能不能用」——
    后果推断依赖检出率与字段识别，当前能力不支持；改为证据解读，仍保留如实回退。
    """
    src = _read("report.html")
    assert "Q1 · 改没改" in src
    assert "Q2 · 改在哪" in src
    assert "Q3 · 怎么改的" in src
    assert "Q4 · 这次结果能不能用" in src
    assert "暂缺" in src                       # 如实标注而非编造
    assert 'id="typeHintBlock"' in src
    assert 'id="readingBlock"' in src          # Q4 证据解读容器


def test_report_multi_kernel_presentation():
    """报告页多内核呈现：当前内核 + 适用域声明，数据来自 /api/kernels。"""
    src = _read("report.html")
    assert 'id="kernelScopeBox"' in src
    assert "KERNEL_INDEX" in src
    assert "未登记适用范围" in src


# ------------------------------------------------------------------ Issue #96
def test_index_confidence_copy():
    """域置信度旁必须有语义说明：判断把握 ≠ 篡改概率。"""
    src = _read("index.html")
    assert "识别置信度表示「系统对图像类型的判断把握」，不代表图片被篡改的概率" in src


def test_index_stage_timeline_is_estimate():
    """分析中阶段化提示必须注明是估算、非服务端真实进度（当前为同步请求）。"""
    src = _read("index.html")
    assert "startStageTimeline" in src
    assert "估算" in src and "不是服务端真实进度" in src
    for stage_text in ("文件已接收", "SHA256 已固定", "正在整理证据"):
        assert stage_text in src


def test_index_desktop_two_column_layout():
    """桌面端左右布局（左：上传与预览；右：域识别 + 内核确认），≤768px（含 390px）单列。"""
    src = _read("index.html")
    assert "upload-grid" in src
    assert "grid-template-columns: 1fr 1fr" in src
    assert "grid-template-columns: 1fr" in src


def test_report_keeps_mobile_breakpoint():
    """报告页 390px 不破版依赖既有 768px 断点，确认未被移除。"""
    src = _read("report.html")
    assert "@media (max-width: 768px)" in src


# ------------------------------------------------------------------ 演示流程
def test_index_can_start_next_analysis():
    """首页出结果后能回到上传态继续下一张（否则连传两张只能刷新页面）。"""
    src = _read("index.html")
    assert 'id="newAnalysisBtn"' in src
    assert "startNewAnalysis" in src
    assert "setPageStage(1)" in src


def test_index_restores_auto_kernel_after_list_load():
    """内核清单晚于选图返回时，仍要补上「自动选择」——

    否则会静默落到「默认（不识别图像类型）」通道：同一张干净截图也会判成中风险。
    """
    src = _read("index.html")
    assert "kernel: d.kernel" in src                      # 推测结果里记住推荐内核
    assert "lastGuess.confidence >= 0.85 && lastGuess.kernel" in src   # 清单加载后补切


# ------------------------------------------------------------------ Issue #117（前端体检整改）
def test_issue117_step_bars_wrap_not_scroll():
    """手机端步骤条/流程条必须换行完整可见，不得依赖 overflow-x 横向滚动。

    此前 390px 下第 4/5 步被裁（fe_audit 报 .step* / .flow-step 越界）。
    """
    idx = _read("index.html")
    assert ".stepper { flex-wrap: wrap; }" in idx
    assert ".stepper { overflow-x: auto; }" not in idx
    rep = _read("report.html")
    assert ".flowbar { flex-wrap: wrap; }" in rep


def test_issue117_small_touch_targets_at_least_32px():
    """小触控目标（重新选择图片 / 重新识别）高度 ≥32px（体检口径：button 宽或高 <32 记小目标）。"""
    src = _read("index.html")
    assert src.count("min-height: 32px") >= 2
    assert "min-height: 32px; display: inline-flex; align-items: center;" in src


# ------------------------------------------------------------------ Issue #136（桌面端下拉触控目标）
def test_issue136_desktop_kernel_select_min_32px():
    """桌面端「检测模式」下拉基础样式须 ≥32px（fe_audit 口径：select 高 <32 记小目标）。

    手机端 ≤768px 断点此前已是 44px；桌面端裸用浏览器默认高度仅 19px。
    口径选择「统一 ≥32px」而非「体检规则按视口豁免」——#117 已统一 32px 口径，豁免会留假告警。
    """
    src = _read("index.html")
    i = src.find(".field select {")
    assert i != -1, "缺少 .field select 基础样式块"
    j = src.find("}", i)
    assert "min-height: 32px" in src[i:j], ".field select 基础样式须含 min-height: 32px"
    k = src.find(".field input, .field select { min-height: 44px; }")
    assert k != -1, "手机端断点 44px 触控高度不得回退"
