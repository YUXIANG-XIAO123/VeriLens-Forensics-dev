"""W6 分析编排测试：`POST /api/analyze` + `GET /api/kernels`。

策略：**不依赖权重/GPU** —— 用假 provider 注入（避免 CI 环境跑真推理），
但结论必须来自真实 `forensics.fusion.fuse()`，用来验证编排层与融合层的对接口径
（§6 加权 / §11.3 超时与像素上限 / §13 source 语义）。

运行：pytest tests/test_analyze_api.py -q
"""
import io
import time

import pytest
from PIL import Image

from app.app import create_app
from app.services import analysis, storage


# ------------------------------------------------------------------ 假 provider
class _FakeProvider:
    """最小 provider 替身：返回固定 schema dict，可模拟耗时。"""

    def __init__(self, result: dict, delay: float = 0.0):
        self._result = result
        self._delay = delay
        self.calls = 0

    def available(self) -> bool:
        return True

    def analyze(self, image_path: str) -> dict:
        self.calls += 1
        if self._delay:
            time.sleep(self._delay)
        return self._result


def _deep_ok(score=80.0, source="live", type_hint="unknown") -> dict:
    return {
        "provider": "open_vmunet", "status": "ok", "message": "深度内核分析完成",
        "score": score, "mask_path": "outputs/masks/x_mask.png",
        "heatmap_path": "outputs/masks/x_heatmap.png", "overlay_path": None,
        "type_hint": type_hint, "elapsed_ms": 100, "source": source, "meta": {},
    }


def _deep_failed(message="深度内核未就绪：权重文件不存在") -> dict:
    return {
        "provider": "open_vmunet", "status": "failed", "message": message, "score": None,
        "mask_path": None, "heatmap_path": None, "overlay_path": None, "type_hint": None,
        "elapsed_ms": 0, "source": None, "meta": {},
    }


def _trad_ok(score=60.0) -> dict:
    return {
        "provider": "traditional", "status": "ok", "message": "传统取证线索分析完成",
        "score": score, "mask_path": "outputs/heatmaps/x.png",
        "heatmap_path": "outputs/heatmaps/x.png", "overlay_path": None, "type_hint": None,
        "elapsed_ms": 50, "source": "live",
        "meta": {"regions": 1, "maps": ["ela", "noise", "ghost", "edge"]},
    }


def _trad_failed(message="传统分析失败：引擎异常") -> dict:
    return {
        "provider": "traditional", "status": "failed", "message": message, "score": None,
        "mask_path": None, "heatmap_path": None, "overlay_path": None, "type_hint": None,
        "elapsed_ms": 0, "source": None, "meta": {},
    }


@pytest.fixture
def fake_providers(monkeypatch):
    """注入假 provider；返回 dict 便于测试中断言调用次数。"""
    fakes: dict = {}

    def install(deep_result: dict, trad_result: dict, deep_delay: float = 0.0):
        fakes["deep"] = _FakeProvider(deep_result, delay=deep_delay)
        fakes["trad"] = _FakeProvider(trad_result)

        def fake_get_provider(name=None):
            if name == analysis.DEEP_PROVIDER:
                return fakes["deep"]
            if name == analysis.TRAD_PROVIDER:
                return fakes["trad"]
            return None

        monkeypatch.setattr(analysis, "get_provider", fake_get_provider)
        return fakes

    return install


@pytest.fixture(autouse=True)
def _isolate_uploads(tmp_path, monkeypatch):
    """上传目录隔离到 tmp，避免污染仓库 uploads/。"""
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path / "uploads")


def _png_bytes(size=(64, 64), color=(120, 130, 140)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _client():
    return create_app().test_client()


# ------------------------------------------------------------ 路径 1：双通道融合
def test_analyze_upload_then_fuse(fake_providers):
    fake_providers(_deep_ok(score=80.0), _trad_ok(score=60.0))
    r = _client().post(
        "/api/analyze",
        data={"file": (io.BytesIO(_png_bytes()), "转账截图.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 200
    body = r.get_json()
    assert body["success"] is True

    data = body["data"]
    assert len(data["image"]["sha256"]) == 64          # 存证先于分析（复用 #3）
    assert data["kernel"] == "auto"

    final = data["final"]
    assert final["score"] == round(0.7 * 80.0 + 0.3 * 60.0) == 74
    assert final["mode"] == "deep"
    assert final["source"] == "live"                   # §13.2：本次实跑
    assert final["evidence_conflict"] is False
    assert final["risk_level"] == "严重"
    assert final["conclusion"]                         # 可直接展示的中文结论
    assert data["traditional"]["status"] == "ok"
    assert data["deep"]["status"] == "ok"


def test_analyze_json_mode_uses_attested_file(fake_providers, tmp_path):
    fake_providers(_deep_ok(score=10.0), _trad_ok(score=50.0))
    c = _client()
    up = c.post("/api/upload",
                data={"file": (io.BytesIO(_png_bytes()), "证据.png"), "case_id": "c001"},
                content_type="multipart/form-data").get_json()["data"]

    r = c.post("/api/analyze", json={"case_id": "c001", "filename": up["filename"]})
    assert r.status_code == 200
    data = r.get_json()["data"]
    assert data["image"]["filename"] == up["filename"]
    assert data["image"]["sha256"] == up["sha256"]      # 与存证指纹一致
    # 深度 10 (<15) 且传统 50 (>=40) → 冲突路径（§6 同向性检查）
    assert data["final"]["evidence_conflict"] is True
    assert data["final"]["score"] == 50.0
    # 2026-11-19：结论按分数档位直述，冲突只体现在 evidence_conflict 与建议里
    assert data["final"]["conclusion"] == "存在明显改动。"
    assert "建议" in data["final"]["advice"]


# ------------------------------------------------- 内核切换（#9「双内核各跑一遍」）
def test_analyze_traditional_only_marks_fallback(fake_providers):
    fake_providers(_deep_ok(), _trad_ok(score=30.0))
    r = _client().post(
        "/api/analyze",
        data={"file": (io.BytesIO(_png_bytes()), "a.png"), "kernel": "traditional"},
        content_type="multipart/form-data",
    )
    data = r.get_json()["data"]
    assert data["kernel"] == "traditional"
    assert data["deep"] == {}                            # 未尝试深度通道
    assert data["final"]["mode"] == "traditional_fallback"
    assert data["final"]["source"] == "fallback"         # §13.3：编排层设置
    assert data["final"]["score"] == 30.0
    # Issue #209：显式选传统 = 本来就没请求深度，不报降级
    assert data["final"]["deep_attempted"] is False
    assert "fallback" not in [n["kind"] for n in data["notices"]]


def test_analyze_deep_unavailable_falls_back(fake_providers):
    fake_providers(_deep_failed(), _trad_ok(score=66.0))
    r = _client().post(
        "/api/analyze",
        data={"file": (io.BytesIO(_png_bytes()), "b.png")},
        content_type="multipart/form-data",
    )
    final = r.get_json()["data"]["final"]
    assert final["mode"] == "traditional_fallback"
    assert final["source"] == "fallback"
    assert final["score"] == 66.0
    assert final["risk_level"] == "高"
    # Issue #209：深度尝试过但失败 → 传统回退算降级，要给标准提示
    assert final["deep_attempted"] is True
    notices = r.get_json()["data"]["notices"]
    assert "fallback" in [n["kind"] for n in notices]


def test_deep_timeout_falls_back_to_traditional(fake_providers, tmp_path):
    """§11.3：深度超时 → failed → 融合回退传统，source=fallback。"""
    fake_providers(_deep_ok(), _trad_ok(score=40.0), deep_delay=0.3)
    img = tmp_path / "slow.png"
    img.write_bytes(_png_bytes())

    result = analysis.run_analysis(str(img), deep_timeout=0.05)
    assert result["deep"]["status"] == "failed"
    assert "超时" in result["deep"]["message"]
    assert result["final"]["mode"] == "traditional_fallback"
    assert result["final"]["source"] == "fallback"


# ------------------------------------------------------------ 入参与守卫（中文提示）
def test_analyze_unknown_kernel_rejected(fake_providers):
    fake_providers(_deep_ok(), _trad_ok())
    r = _client().post(
        "/api/analyze",
        data={"file": (io.BytesIO(_png_bytes()), "a.png"), "kernel": "dfstunet"},
        content_type="multipart/form-data",
    )
    assert r.status_code == 400
    message = r.get_json()["message"]
    assert "未知内核" in message
    # R-3：对外文案只列可选内核，不点名内部通道。
    # 只看「可选 …」那一段 —— 前半句会回显用户传入的未知内核名（本用例的入参本身就含 dfst）。
    offered = message.split("可选", 1)[1] if "可选" in message else message
    for public in ("auto", "ui_unet", "doc_unet", "traditional", "daily_image"):
        assert public in offered, message
    for internal in ("dfst", "open_vmunet", "ai_generated"):
        assert internal not in offered, message


def test_analyze_pixel_limit_rejected(fake_providers, monkeypatch):
    fake_providers(_deep_ok(), _trad_ok())
    monkeypatch.setattr(analysis, "MAX_PIXELS", 100)     # 64×64 = 4096 > 100
    r = _client().post(
        "/api/analyze",
        data={"file": (io.BytesIO(_png_bytes()), "big.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 400
    assert "过大" in r.get_json()["message"]


def test_analyze_requires_input():
    r = _client().post("/api/analyze", data={}, content_type="multipart/form-data")
    assert r.status_code == 400
    assert r.get_json()["success"] is False


def test_analyze_unknown_case_404():
    r = _client().post("/api/analyze", json={"case_id": "nope", "filename": "a.png"})
    assert r.status_code == 404
    assert "不存在" in r.get_json()["message"]


def test_analyze_rejects_path_traversal(fake_providers):
    fake_providers(_deep_ok(), _trad_ok())
    r = _client().post("/api/analyze", json={"case_id": "default", "filename": "../secret.png"})
    assert r.status_code == 400
    assert "非法" in r.get_json()["message"]


def test_both_channels_failed_returns_503(fake_providers):
    fake_providers(_deep_failed(), _trad_failed())
    r = _client().post(
        "/api/analyze",
        data={"file": (io.BytesIO(_png_bytes()), "c.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 503
    body = r.get_json()
    assert body["success"] is False
    assert "失败" in body["message"]
    assert body["data"]["final"]["source"] is None       # §13.4：失败取 None
    assert body["data"]["final"]["score"] is None


# ------------------------------------------------------------ 内核清单 / 尺寸校验
def test_kernels_endpoint_lists_all():
    """内核清单应覆盖全部已注册内核。

    演进：#66 加 doc_unet / #66 路径3 加 ui_unet / #69 加 daily_image → 6 个；
    2026-11-16 移除 teacher 占位 → 5 个；同日加入 dfst（实验室深度内核，内部）→ 6 个；
    2026-11-17 加 ai_generated（整图 AI 生成鉴别）→ 7 个。
    """
    body = _client().get("/api/kernels").get_json()
    assert body["success"] is True
    names = {k["provider"] for k in body["data"]["kernels"]}
    assert names == {"dfst", "open_vmunet", "doc_unet", "ui_unet",
                     "traditional", "daily_image", "ai_generated"}
    assert all("available" in k and "label" in k for k in body["data"]["kernels"])
    # Issue #84（并入 #75）：每个内核都需下发自述的适用域声明 scope_note（供前端展示，不硬编码）
    assert all(k.get("scope_note") for k in body["data"]["kernels"])
    # 2026-11-16：两个自然照片域的深度内核都是内部实现，不进下拉（selectable=False）
    # 2026-11-26：ai_generated 实测不可用（三个开源分类器都分不出生成图与实拍），
    #   代码保留但退出下拉，理由与数据见 #255。
    hidden = {k["provider"] for k in body["data"]["kernels"] if k.get("selectable") is False}
    assert hidden == {"dfst", "open_vmunet", "ai_generated"}


def test_check_image_size_unreadable(tmp_path):
    ok, msg = analysis.check_image_size(str(tmp_path / "missing.png"))
    assert ok is False and msg


def test_check_image_size_ok(tmp_path):
    p = tmp_path / "ok.png"
    p.write_bytes(_png_bytes())
    assert analysis.check_image_size(str(p)) == (True, "ok")


def test_kernels_endpoint_exposes_accepts_params():
    """F09：判读参数的能力边界由后端下发 —— 整图判定类内核不吃参数。"""
    kernels = _client().get("/api/kernels").get_json()["data"]["kernels"]
    flags = {k["provider"]: k.get("accepts_params") for k in kernels}
    assert all(isinstance(v, bool) for v in flags.values()), "每个内核都要有 accepts_params 布尔标记"
    assert flags["daily_image"] is False, "能力包按整图判定出结论，判读参数不适用"
    assert flags["ai_generated"] is False, "整图 AI 生成鉴别只有图像级概率，判读参数不适用"
    for name in ("dfst", "open_vmunet", "doc_unet", "ui_unet", "traditional"):
        assert flags[name] is True, f"{name} 应当吃判读参数"


# ------------------------------------------------ 限额读与请求体上限（F21）

def _big_bytes(size: int) -> bytes:
    """造一段指定大小的假 PNG 字节（够走到大小校验分支即可）。"""
    return b"\x89PNG\r\n\x1a\n" + b"\x00" * (size - 8)


def test_guess_domain_over_20mb_is_rejected():
    """/api/guess_domain 同样受 20MB 限制（限额读，不整份读进内存）。"""
    r = _client().post(
        "/api/guess_domain",
        data={"file": (io.BytesIO(_big_bytes(21 * 1024 * 1024)), "huge.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 400
    body = r.get_json()
    assert body["success"] is False
    assert "20MB" in body["message"]


def test_guess_domain_body_over_24mb_returns_413_json():
    payload = b"\x00" * (25 * 1024 * 1024)
    r = _client().post(
        "/api/guess_domain",
        data={"file": (io.BytesIO(payload), "huge.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 413
    body = r.get_json()
    assert body["success"] is False
    assert "24MB" in body["message"]


def test_analyze_over_20mb_is_rejected():
    r = _client().post(
        "/api/analyze",
        data={"file": (io.BytesIO(_big_bytes(21 * 1024 * 1024)), "huge.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 400
    body = r.get_json()
    assert body["success"] is False
    assert "20MB" in body["message"]


def test_analyze_body_over_24mb_returns_413_json():
    payload = b"\x00" * (25 * 1024 * 1024)
    r = _client().post(
        "/api/analyze",
        data={"file": (io.BytesIO(payload), "huge.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 413
    body = r.get_json()
    assert body["success"] is False
    assert "24MB" in body["message"]
