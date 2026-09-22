"""前端三项需求的回归测试（W6 页面 + 媒体路由）。

对应需求：
1. 图片拖进检测框要显示图片 → `GET /` 含预览容器（`previewImg`），拖拽/选择后由前端填充
2. 检测后有按钮跳转报告页 → `GET /` 含 `reportBtn`；`GET /report` 报告页可用
3. 报告页要有原图 → 报告页含原图容器，且 `GET /media/uploads/<case>/<file>` 能取出原图字节

媒体路由的安全约束（防穿越 / 白名单）也在此固化。

运行：pytest tests/test_media_api.py -q
"""
import io

import pytest
from PIL import Image

from app.app import create_app
from app.routes import media
from app.services import storage


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(media, "ARTIFACT_ROOT", tmp_path / "outputs")
    return create_app().test_client()


def _png_bytes(size=(40, 30), color=(180, 60, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _upload(client, name="原图.png", case_id="c1") -> dict:
    r = client.post("/api/upload", data={"file": (io.BytesIO(_png_bytes()), name), "case_id": case_id},
                    content_type="multipart/form-data")
    assert r.status_code == 200
    return r.get_json()["data"]


# ------------------------------------------------------- 需求 1：拖入即预览
def test_index_has_preview_and_report_button(env):
    html = env.get("/").get_data(as_text=True)
    assert 'id="previewImg"' in html          # 预览图容器
    assert 'id="previewWrap"' in html         # 预览区（默认隐藏）
    assert "createObjectURL" in html          # 拖入/选择后立即生成预览
    assert 'id="reportBtn"' in html           # 需求 2：跳转报告页按钮
    assert "/report?case_id=" in html         # 按钮指向报告页
    assert 'id="domainConfirm"' in html       # 02：域确认不是装饰性步骤
    assert 'id="domainConfirmBtn"' in html
    assert "确认路径后开始分析" in html
    assert html.count('data-step="') >= 5       # 首页展示五阶段流程


# ------------------------------------------------------- 需求 2：报告页可达
def test_report_page_renders(env):
    r = env.get("/report")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "鉴定报告" in html
    assert 'id="origImg"' in html             # 需求 3：报告页要有原图容器
    assert 'id="pdfBtn"' in html              # 下载 PDF 报告
    assert "toMediaUrl" in html               # 产物路径 → 媒体 URL 的转换逻辑


# --------------------------------------------- 需求 3：原图与证据图可取回
def test_media_upload_serves_original(env, tmp_path):
    up = _upload(env, name="原图.png", case_id="c1")
    raw = _png_bytes()
    r = env.get(f"/media/uploads/{up['case_id']}/{up['filename']}")
    assert r.status_code == 200
    assert r.mimetype == "image/png"
    assert r.data == raw                      # 字节一致（就是送检那张图）


def test_media_artifact_serves_heatmap(env, tmp_path):
    d = tmp_path / "outputs" / "masks"
    d.mkdir(parents=True)
    (d / "x_vmunet_heatmap.png").write_bytes(_png_bytes())
    r = env.get("/media/artifacts/masks/x_vmunet_heatmap.png")
    assert r.status_code == 200 and r.mimetype == "image/png"


# ------------------------------------------------------------ 安全与错误路径
def test_media_upload_unknown_file_404(env):
    r = env.get("/media/uploads/c1/not-exist.png")
    assert r.status_code == 404
    assert "不存在" in r.get_json()["message"]


def test_media_upload_rejects_non_image_ext(env):
    r = env.get("/media/uploads/c1/secret.txt")
    assert r.status_code == 400
    assert "非法" in r.get_json()["message"]


def test_media_upload_rejects_traversal(env):
    # 编码后的路径分隔符不会被 Flask 路由当成分隔符，这里覆盖显式 `..` 写法
    r = env.get("/media/uploads/c1/..%2F..%2Fconfig_local.py")
    assert r.status_code in (400, 404)


def test_media_artifact_unknown_kind_400(env):
    r = env.get("/media/artifacts/secrets/x.png")
    assert r.status_code == 400
    assert "未知产物类型" in r.get_json()["message"]


def test_media_artifact_missing_file_404(env):
    r = env.get("/media/artifacts/masks/none.png")
    assert r.status_code == 404


def test_media_case_id_is_sanitized(env):
    """案例名带特殊字符时按 sanitize_case_id 归一（与存证目录一致）。"""
    up = _upload(env, name="a.png", case_id="case/../evil")
    assert up["case_id"] == "caseevil"        # 分隔符与点号被清理
    r = env.get(f"/media/uploads/caseevil/{up['filename']}")
    assert r.status_code == 200


# ------------------------------------------- W6 增强：热力图叠加与移动端适配
def test_report_page_has_overlay_controls(env):
    """报告页原图可叠加热力图：画布 + 开关 + 不透明度控件 + 前端 jet 着色。"""
    html = env.get("/report").get_data(as_text=True)
    assert 'id="overlayCanvas"' in html       # 叠加画布（absolute 铺满原图）
    assert 'id="overlayToggle"' in html       # 叠加开关
    assert 'id="overlayOpacity"' in html      # 不透明度滑杆（默认 55）
    assert 'id="overlayControls"' in html     # 无热力图时整组隐藏
    assert "colorize" in html                 # 灰度→jet 着色在前端完成
    assert "naturalWidth" in html             # 内部分辨率取热力图原始分辨率


def test_report_page_conclusion_first_on_mobile(env):
    """≤768px 时鉴定结论卡置顶（display:contents + order:-1）。"""
    html = env.get("/report").get_data(as_text=True)
    assert 'id="conclusionCard"' in html
    assert "display: contents" in html
    assert "order: -1" in html


def test_pages_responsive_768_and_touch_targets(env):
    """两页均有 768px 断点，且按钮触摸区 ≥44px。"""
    for url in ("/", "/report"):
        html = env.get(url).get_data(as_text=True)
        assert "@media (max-width: 768px)" in html
        assert "min-height: 44px" in html
