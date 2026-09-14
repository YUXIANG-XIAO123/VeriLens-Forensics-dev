"""result_cache 模块单元测试（Issue #24：SHA256 精确缓存兜底）。"""
import json

import pytest

from forensics import result_cache


def test_sha256_of_file_stable(tmp_path):
    p = tmp_path / "a.bin"
    p.write_bytes(b"hello world")
    assert result_cache.sha256_of_file(str(p)) == result_cache.sha256_of_file(str(p))


def test_sha256_differs_by_content(tmp_path):
    a = tmp_path / "a.bin"
    b = tmp_path / "b.bin"
    a.write_bytes(b"hello world")
    b.write_bytes(b"hello worlD")
    assert result_cache.sha256_of_file(str(a)) != result_cache.sha256_of_file(str(b))


def test_get_miss(tmp_path):
    assert result_cache.get("nonexistent", cache_dir=tmp_path) is None


def test_put_get_roundtrip(tmp_path):
    result_cache.put("k1", {"score": 88.5, "status": "ok"}, cache_dir=tmp_path)
    got = result_cache.get("k1", cache_dir=tmp_path)
    assert got == {"score": 88.5, "status": "ok"}


def test_get_corrupted_returns_none(tmp_path):
    # 写入非法 JSON → get 应返回 None（防脏读）
    (tmp_path / "bad.json").write_text("{not valid json", encoding="utf-8")
    assert result_cache.get("bad", cache_dir=tmp_path) is None


def test_clear(tmp_path):
    result_cache.put("k1", {"a": 1}, cache_dir=tmp_path)
    result_cache.put("k2", {"b": 2}, cache_dir=tmp_path)
    result_cache.clear(cache_dir=tmp_path)
    assert result_cache.get("k1", cache_dir=tmp_path) is None
    assert result_cache.get("k2", cache_dir=tmp_path) is None
