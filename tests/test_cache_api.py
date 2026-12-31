"""案例/结果缓存清除功能测试（W6 运维接口）。

覆盖：
- `GET /api/cache` 现状统计
- `POST /api/cache/clear` 全清 / 按 case_id 只清该案例（不误伤其它案例）
- 清缓存后同一张图再分析 → 重新走 live（不再命中缓存），且缓存被重建
- 未知案例 → 404 + 中文原因；case_id 类型非法 → 400

不依赖权重/GPU：provider 用替身注入（结论仍由真实 `fuse()` 产出）。

运行：pytest tests/test_cache_api.py -q
"""
import io
import json
import re
import re

import pytest
from PIL import Image

from app.app import create_app
from app.services import analysis, storage
from forensics import result_cache


# ------------------------------------------------------------------ 替身与隔离
class _FakeProvider:
    def __init__(self, result):
        self._result = result

    def available(self):
        return True

    def analyze(self, image_path):
        return self._result


class _CachingDeepProvider(_FakeProvider):
    """带 SHA256 缓存的深度替身：行为对齐 `provider_open`（命中 → cached；否则写缓存 → live）。

    真实缓存逻辑另有专测（`tests/test_open_kernel.py::test_analyze_cache_hit`）；
    这里只为实现「清缓存后再分析应回到 live」的端到端断言提供可控环境。
    """

    def analyze(self, image_path):
        from forensics.kernels.provider_open import _cache_key

        key = _cache_key(image_path)
        hit = result_cache.get(key)
        if isinstance(hit, dict):
            out = dict(hit)
            out["source"] = "cached"
            return out
        out = dict(self._result)
        out["source"] = "live"
        result_cache.put(key, out)
        return out


def _deep_ok(score=80.0):
    return {"provider": "open_vmunet", "status": "ok", "message": "深度内核分析完成", "score": score,
            "mask_path": None, "heatmap_path": None, "overlay_path": None, "type_hint": "unknown",
            "elapsed_ms": 1, "source": "live", "meta": {}}


def _trad_ok(score=60.0):
    return {"provider": "traditional", "status": "ok", "message": "传统取证线索分析完成", "score": score,
            "mask_path": None, "heatmap_path": None, "overlay_path": None, "type_hint": None,
            "elapsed_ms": 1, "source": "live", "meta": {"regions": 1}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    """隔离上传目录与缓存目录，并注入假 provider；返回测试客户端。"""
    monkeypatch.setattr(storage, "DEFAULT_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(result_cache, "DEFAULT_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(analysis, "get_provider", lambda name=None: (
        _CachingDeepProvider(_deep_ok()) if name == analysis.DEEP_PROVIDER else _FakeProvider(_trad_ok())))
    return create_app().test_client()


def _png_bytes(color=(120, 130, 140)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (48, 48), color).save(buf, format="PNG")
    return buf.getvalue()


def _upload(client, name="a.png", case_id="c1", color=(120, 130, 140)) -> dict:
    r = client.post("/api/upload", data={"file": (io.BytesIO(_png_bytes(color)), name),
                                         "case_id": case_id},
                    content_type="multipart/form-data")
    assert r.status_code == 200, r.get_json()
    return r.get_json()["data"]


def _analyze(client, case_id, filename, kernel="auto"):
    return client.post("/api/analyze", json={"case_id": case_id, "filename": filename,
                                             "kernel": kernel})


# --------------------------------------------------------------- 统计与全清
def test_cache_stats_empty(env):
    body = env.get("/api/cache").get_json()
    assert body["success"] is True
    assert body["data"]["entries"] == 0
    assert body["data"]["bytes"] == 0


def test_analyze_fills_cache_then_clear_all(env):
    up = _upload(env)
    first = _analyze(env, "c1", up["filename"]).get_json()["data"]
    assert first["final"]["source"] == "live"          # 首次实跑

    stats = env.get("/api/cache").get_json()["data"]
    assert stats["entries"] == 1 and stats["bytes"] > 0

    second = _analyze(env, "c1", up["filename"]).get_json()["data"]
    assert second["final"]["source"] == "cached"       # 第二次命中缓存

    cleared = env.post("/api/cache/clear", json={}).get_json()["data"]
    assert cleared["scope"] == "all" and cleared["removed"] == 1 and cleared["freed_bytes"] > 0
    assert env.get("/api/cache").get_json()["data"]["entries"] == 0

    third = _analyze(env, "c1", up["filename"]).get_json()["data"]
    assert third["final"]["source"] == "live"          # 清完缓存 → 重新真推理
    assert env.get("/api/cache").get_json()["data"]["entries"] == 1


# --------------------------------------------------------- 按案例清除（精准）
def test_clear_only_target_case(env):
    a = _upload(env, name="a.png", case_id="caseA", color=(10, 20, 30))
    b = _upload(env, name="b.png", case_id="caseB", color=(200, 100, 50))
    _analyze(env, "caseA", a["filename"])
    _analyze(env, "caseB", b["filename"])
    assert env.get("/api/cache").get_json()["data"]["entries"] == 2

    out = env.post("/api/cache/clear", json={"case_id": "caseA"}).get_json()["data"]
    assert out["scope"] == "case" and out["case_id"] == "caseA" and out["removed"] == 1
    assert env.get("/api/cache").get_json()["data"]["entries"] == 1   # 只清掉 caseA

    # caseB 仍命中缓存（未被误伤），caseA 需重新推理
    assert _analyze(env, "caseB", b["filename"]).get_json()["data"]["final"]["source"] == "cached"
    assert _analyze(env, "caseA", a["filename"]).get_json()["data"]["final"]["source"] == "live"


def test_clear_case_without_cache_entries_is_ok(env):
    _upload(env, name="none.png", case_id="c9")      # 上传但没分析 → 无缓存条目
    out = env.post("/api/cache/clear", json={"case_id": "c9"}).get_json()["data"]
    assert out["removed"] == 0 and out["case_id"] == "c9"


def test_clear_unknown_case_returns_404(env):
    r = env.post("/api/cache/clear", json={"case_id": "nope"})
    assert r.status_code == 404
    assert "不存在" in r.get_json()["message"]


def test_clear_case_id_wrong_type_400(env):
    r = env.post("/api/cache/clear", json={"case_id": 123})
    assert r.status_code == 400
    assert "case_id" in r.get_json()["message"]


# ------------------------------------------------------------------ 服务层直调
def test_service_clear_all_reports_scope(env, tmp_path):
    up = _upload(env)
    _analyze(env, "c1", up["filename"])
    r = analysis.clear_cache()
    assert r["success"] is True
    assert r["data"]["scope"] == "all" and r["data"]["case_id"] is None

    r2 = analysis.clear_cache(case_id="c1")
    assert r2["success"] is True and r2["data"]["removed"] == 0   # 已经清空


def test_cache_stats_counts_files(env):
    # 手工塞一条缓存，验证统计（条目数 / 字节 / 最近写入）
    d = result_cache.DEFAULT_CACHE_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / "deadbeef-vmunet_v2.pth-1-1.json").write_text(json.dumps({"score": 1}), encoding="utf-8")
    stats = analysis.cache_stats()
    assert stats["entries"] == 1 and stats["bytes"] > 0 and stats["latest_write"]


# ------------------------------------------------------------------ R-1 脱敏
def test_cache_dir_is_redacted(env):
    """R-1：/api/cache 与 /api/cache/clear 的 cache_dir 不得泄露部署绝对路径。

    改前形如 `F://…//outputs//cache`（或 pytest 的临时目录绝对路径）；
    改后只剩相对名（生产即 `outputs\\cache`，注入临时目录时退化为末段 `cache`）。
    断言不写死盘符，只要求：无盘符冒号、不以根斜杠开头、末段为 cache。
    """
    stats = env.get("/api/cache").get_json()["data"]
    cleared = env.post("/api/cache/clear", json={}).get_json()["data"]

    for value in (stats["cache_dir"], cleared["cache_dir"]):
        assert isinstance(value, str) and value, value
        assert ":" not in value, "不应出现盘符：" + value
        assert ":" not in value, "不应出现盘符：" + value
        norm = value.replace("\\", "/")
        assert ":" not in value, "不应出现盘符：" + value
        assert not norm.startswith("/"), "不应是绝对路径：" + value
        assert not re.match(r"^[A-Za-z]:", norm), "不应以盘符开头：" + value
        assert norm.endswith("cache") and len(norm) < 64, value
        assert norm.endswith("cache"), "末段应为 cache：" + value
        assert len(norm) < 64, value
