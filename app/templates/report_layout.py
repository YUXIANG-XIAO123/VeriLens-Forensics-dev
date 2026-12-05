"""鉴定报告版式（#8）：字体注册 + 段落/表格样式 + 复用构件。

本模块只管「报告长什么样」，不含任何业务数据（数据整理见 `app/services/report_generator.py`）。

字体：按平台候选路径注册 CJK 字体（Windows 微软雅黑/宋体，Linux Noto/WQY，macOS 苹方）；
全部不可用时回退 `Helvetica` 并返回状态，**不抛异常**（CI / 无字体环境仍须能出 PDF）。
"""
from __future__ import annotations

import io
import os
import platform
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Flowable, Image, KeepTogether, Paragraph
from reportlab.platypus import Table

# 配色（2026-12-05 Owner 定）：需要彩色时按「明鉴」前端配色，不另造颜色。
#   前端色值：蓝 #4AABEA / 紫 #7B61FF / 青 #35E0C8 / 米白 #F4F3EF
#   纸面用其加深版，保证打印可读；正文仍为黑，副标题沿用模板 #595959。
APP_BLUE = HexColor("#4AABEA")
APP_VIOLET = HexColor("#6C58F0")
APP_TEAL = HexColor("#2FBFAF")
PRIMARY = HexColor("#000000")   # 2026-12-05：标题/小标题/字段标签一律黑（Owner：紫一片不可）
ACCENT = APP_BLUE             # 明鉴蓝只用于分隔线这一处点缀
BODY_TEXT = HexColor("#000000")   # 正文纯黑，与模板一致
MUTED = HexColor("#595959")       # 英文副标题、备注（模板原值）
LINE = HexColor("#c9d2e3")
SOFT_BG = HexColor("#f4f5f7")     # 中性浅灰底（不使用紫/蓝底）

FALLBACK_FONT = "Helvetica"

_FONT_CANDIDATES = {
    "Windows": [
        "C:/Windows/Fonts/msyh.ttc",       # 微软雅黑
        "C:/Windows/Fonts/simsun.ttc",     # 宋体
        "C:/Windows/Fonts/simhei.ttf",     # 黑体
    ],
    "Darwin": [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
    ],
    "Linux": [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    ],
}

REGISTERED_NAME = "VeriLensCJK"
CID_FALLBACK_NAME = "STSong-Light"      # reportlab 内置 Adobe CJK CID 字体（无需字体文件，CI 可用）
_font_state: dict = {"name": None, "path": None, "source": None}


def register_report_font() -> dict:
    """注册 CJK 字体，返回 {"name", "path", "source"}。

    source 取值：
        "file"     本机字体文件（Windows 微软雅黑等，观感最好）
        "builtin"  reportlab 内置 CID 字体（无字体文件环境，如 CI，中文仍可渲染）
        "fallback" 兜底 Helvetica（中文会显示异常，报告内会给出提示）
    """
    if _font_state["name"]:
        return dict(_font_state)

    candidates = list(_FONT_CANDIDATES.get(platform.system(), []))
    env_font = os.environ.get("VERILENS_REPORT_FONT", "").strip()  # 允许显式指定字体文件
    if env_font:
        candidates.insert(0, env_font)

    for path in candidates:
        if not Path(path).is_file():
            continue
        try:
            pdfmetrics.registerFont(TTFont(REGISTERED_NAME, path, subfontIndex=0))
            _font_state.update({"name": REGISTERED_NAME, "path": path, "source": "file"})
            return dict(_font_state)
        except Exception:
            continue  # 单个字体文件不可用不影响其它候选

    try:  # 无字体文件环境：用内置 CID 字体，保证中文可渲染且文本可提取
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont

        pdfmetrics.registerFont(UnicodeCIDFont(CID_FALLBACK_NAME))
        _font_state.update({"name": CID_FALLBACK_NAME, "path": None, "source": "builtin"})
        return dict(_font_state)
    except Exception:
        pass

    _font_state.update({"name": FALLBACK_FONT, "path": None, "source": "fallback"})
    return dict(_font_state)


def report_styles(font_name: str | None = None) -> dict:
    """报告段落样式表（标题/小标题/正文/表格单元/说明）。"""
    font_name = font_name or register_report_font()["name"]
    return {
        "title": ParagraphStyle(
            "Title", fontName=font_name, fontSize=22, leading=28,
            textColor=PRIMARY, spaceAfter=6, alignment=TA_CENTER, wordWrap="CJK",
        ),
        "subtitle": ParagraphStyle(
            "Subtitle", fontName=font_name, fontSize=10.5, leading=15,
            textColor=MUTED, spaceAfter=14, alignment=TA_CENTER, wordWrap="CJK",
        ),
        "h1": ParagraphStyle(
            "H1", fontName=font_name, fontSize=14, leading=20,
            textColor=PRIMARY, spaceBefore=14, spaceAfter=6, wordWrap="CJK",
        ),
        "h2": ParagraphStyle(
            "H2", fontName=font_name, fontSize=11.5, leading=17,
            textColor=BODY_TEXT, spaceBefore=10, spaceAfter=4, wordWrap="CJK",
        ),
        "body": ParagraphStyle(
            "Body", fontName=font_name, fontSize=10.5, leading=17,
            textColor=BODY_TEXT, spaceAfter=8, wordWrap="CJK",
        ),
        "cell": ParagraphStyle(
            "Cell", fontName=font_name, fontSize=9.5, leading=14,
            textColor=BODY_TEXT, wordWrap="CJK",
        ),
        "cell_label": ParagraphStyle(
            "CellLabel", fontName=font_name, fontSize=9.5, leading=14,
            textColor=PRIMARY, wordWrap="CJK",
        ),
        "caption": ParagraphStyle(
            "Caption", fontName=font_name, fontSize=8.5, leading=12,
            textColor=MUTED, alignment=TA_CENTER, spaceBefore=4, spaceAfter=10,
            wordWrap="CJK",
        ),
        "note": ParagraphStyle(
            "Note", fontName=font_name, fontSize=8.5, leading=13,
            textColor=MUTED, spaceAfter=4, alignment=TA_LEFT, wordWrap="CJK",
        ),
    }


class Divider(Flowable):
    """彩色分隔线（标题下强调线 / 章节间细线）。"""

    def __init__(self, width: float, height: float = 1, color=LINE,
                 space_before: float = 4, space_after: float = 10):
        Flowable.__init__(self)
        self.width = width
        self.height = height
        self.color = color
        self.spaceBefore = space_before
        self.spaceAfter = space_after

    def wrap(self, availWidth, availHeight):
        return self.width, self.height

    def draw(self):
        self.canv.setFillColor(self.color)
        self.canv.rect(0, 0, self.width, self.height, fill=1, stroke=0)


def title_divider(content_width: float) -> Divider:
    return Divider(content_width, height=2.5, color=ACCENT, space_after=16)


def section_divider(content_width: float) -> Divider:
    return Divider(content_width, height=0.8, color=LINE, space_after=10)


def kv_table(rows: list[list[str]], styles: dict, label_width: float, value_width: float) -> Table:
    """两列「字段 / 值」表（图片信息、结论信息）。行内文本自动换行。"""
    data = [
        [Paragraph(str(k), styles["cell_label"]), Paragraph(str(v), styles["cell"])]
        for k, v in rows
    ]
    table = Table(data, colWidths=[label_width, value_width], hAlign="LEFT")
    table.setStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (0, -1), SOFT_BG),
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, LINE),
        ("BOX", (0, 0), (-1, -1), 0.5, LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ])
    return table


def grid_table(header: list[str], rows: list[list[str]], styles: dict,
               col_widths: list[float] | None = None) -> Table:
    """带表头样式的数据表（内核明细等）。"""
    data = [[Paragraph(str(h), styles["cell_label"]) for h in header]]
    data += [[Paragraph(str(c), styles["cell"]) for c in row] for row in rows or [["—"] * len(header)]]
    table = Table(data, colWidths=col_widths, hAlign="LEFT", repeatRows=1)
    table.setStyle([
        # 2026-12-05：表头中性浅灰底 + 黑字；数据行不隔色
        ("BACKGROUND", (0, 0), (-1, 0), SOFT_BG),
        ("TEXTCOLOR", (0, 0), (-1, 0), HexColor("#000000")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.4, LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ])
    return table


def image_with_caption(path: str, caption: str, styles: dict,
                       max_width: float, max_height: float) -> KeepTogether | None:
    """证据图 + 图注（同页保持）；文件不存在或不可读返回 None。

    走 PIL 读字节 + BytesIO 交给 reportlab（reportlab 的 Image 接受 file-like），
    规避中文路径下 reportlab 自带读图器的问题。
    """
    try:
        from PIL import Image as PILImage

        raw = Path(path).read_bytes()
        with PILImage.open(io.BytesIO(raw)) as im:
            w, h = im.size
        if not w or not h:
            return None
        width = min(max_width, float(w))
        height = width * h / w
        if height > max_height:
            height = max_height
            width = height * w / h
        flow = Image(io.BytesIO(raw), width=width, height=height)
        flow.hAlign = "CENTER"
        return KeepTogether([flow, Paragraph(caption, styles["caption"])])
    except Exception:
        return None


def page_footer(report_id: str):
    """页脚回调工厂（报告编号 + 页码 + 生成说明）。"""

    def draw(canvas, doc):
        canvas.saveState()
        canvas.setFont(register_report_font()["name"], 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(doc.leftMargin, 12 * mm, f"报告编号：{report_id}")
        canvas.drawRightString(doc.pagesize[0] - doc.rightMargin, 12 * mm, f"第 {doc.page} 页")
        canvas.setStrokeColor(LINE)
        canvas.line(doc.leftMargin, 15 * mm, doc.pagesize[0] - doc.rightMargin, 15 * mm)
        canvas.restoreState()

    return draw
