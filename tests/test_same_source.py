"""同源版本分组（2026-11-07）。

背景：「新版本判定」原按文件名判版本，看不出「同一张原图改不同地方，结论差多少」。
改为按图像内容分组：尺寸相同 + pHash ≤ 8 + 像素差异率 ≤ 2%，三条同时满足才同源。

运行：pytest tests/test_same_source.py
"""
import io

from PIL import Image, ImageDraw

import app.services.storage as storage
from app.app import create_app
from app.services import same_source
from app.services.storage import handle_upload


def _shot(path, block_ys=(100, 200, 300), size=(400, 800), color=(40, 40, 40)):
    """造一张「白底 + 三个色块」的假截图，用色块位置模拟不同内容。"""
    img = Image.new("RGB", size, (255, 255, 255))
    d = ImageDraw.Draw(img)
    for y in block_ys:
        d.rectangle([40, y, 140, y + 30], fill=color)
    img.save(path)
    return path


def _png_bytes(block_ys=(100, 200, 300)):
    buf = io.BytesIO()
    img = Image.new("RGB", (400, 800), (255, 255, 255))
    d = ImageDraw.Draw(img)
    for y in block_ys:
        d.rectangle([40, y, 140, y + 30], fill=(40, 40, 40))
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_phash_identical_is_zero(tmp_path):
    p = _shot(tmp_path / "a.png")
    img = same_source.read_image_bgr(str(p))
    h = same_source.phash(img)
    assert h.shape == (64,)
    assert same_source.hamming(h, h) == 0


def test_same_source_when_one_block_moves(tmp_path):
    """同一张图改一处（一个色块平移）→ 差异率远低于阈值。"""
    a = same_source.read_image_bgr(str(_shot(tmp_path / "a.png", (100, 200, 300))))
    b = same_source.read_image_bgr(str(_shot(tmp_path / "b.png", (100, 220, 300))))
    rate = same_source.pixel_diff_rate(a, b)
    assert rate is not None and rate < same_source.DIFF_MAX_RATE
    assert same_source.is_same_source(a, same_source.phash(a), b, same_source.phash(b))


def test_not_same_source_when_layout_differs(tmp_path):
    """同尺寸但内容布局不同（三个块整体换位置）→ 必须分开。

    这是阈值的底线：pHash 对「白底 + 文字块」这类截图不敏感，靠差异率兜住。
    """
    a = same_source.read_image_bgr(str(_shot(tmp_path / "a.png", (100, 200, 300))))
    b = same_source.read_image_bgr(str(_shot(tmp_path / "b.png", (500, 600, 700))))
    rate = same_source.pixel_diff_rate(a, b)
    assert rate > same_source.DIFF_MAX_RATE
    assert not same_source.is_same_source(a, same_source.phash(a), b, same_source.phash(b))


def test_not_same_source_across_sizes(tmp_path):
    a = same_source.read_image_bgr(str(_shot(tmp_path / "a.png", size=(400, 800))))
    b = same_source.read_image_bgr(str(_shot(tmp_path / "b.png", size=(400, 801))))
    assert same_source.pixel_diff_rate(a, b) is None
    assert not same_source.is_same_source(a, same_source.phash(a), b, same_source.phash(b))


def test_list_groups_splits_and_keeps_singles(tmp_path):
    """两同源 + 一异源 + 一不同尺寸 → 一个 2 张组，两张单张。"""
    files = []
    for name, ys in [("v1.png", (100, 200, 300)), ("v2.png", (100, 220, 300)),
                     ("other.png", (500, 600, 700))]:
        p = _shot(tmp_path / name, ys)
        files.append({"filename": name, "path": p, "size": p.stat().st_size})
    p = _shot(tmp_path / "wide.png", (100, 200, 300), size=(600, 800))
    files.append({"filename": "wide.png", "path": p, "size": p.stat().st_size})

    res = same_source.list_groups(tmp_path, files)["data"]
    assert len(res["groups"]) == 1
    g = res["groups"][0]
    assert g["count"] == 2
    assert [v["filename"] for v in g["versions"]] == ["v1.png", "v2.png"]
    assert g["versions"][0]["is_base"] is True
    assert g["versions"][1]["pixel_diff_rate"] > 0
    assert sorted(res["single_files"]) == ["other.png", "wide.png"]


def test_api_same_source_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path)
    c = create_app().test_client()

    ids = []
    for name, ys in [("v1.png", (100, 200, 300)), ("v2.png", (100, 220, 300)),
                     ("other.png", (500, 600, 700))]:
        r = c.post("/api/upload", data={"file": (io.BytesIO(_png_bytes(ys)), name), "case_id": "ss"},
                   content_type="multipart/form-data")
        assert r.status_code == 200
        ids.append(r.get_json()["data"]["filename"])

    r = c.get("/api/cases/ss/same-source")
    assert r.status_code == 200
    data = r.get_json()["data"]
    assert data["case_id"] == "ss"
    assert len(data["groups"]) == 1
    assert data["groups"][0]["count"] == 2
    assert data["single_files"] == ["other.png"] or len(data["single_files"]) == 1
    assert data["criteria"]["phash_max_dist"] == same_source.PHASH_MAX_DIST


def test_api_same_source_unknown_case(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path)
    c = create_app().test_client()
    r = c.get("/api/cases/no-such/same-source")
    assert r.status_code == 404
    assert r.get_json()["success"] is False
