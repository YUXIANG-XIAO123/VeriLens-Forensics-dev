"""pytest 根配置：确保仓库根在 sys.path（使 import app / import forensics 稳定可用）。

背景：直接调用 pytest 时（而非 python -m pytest），仓库根不会自动加入 sys.path，
会导致 tests 里 import app.* 失败。根目录存在 conftest.py 后，pytest 会将其所在
目录加入 sys.path，从而消除这一环境差异。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
