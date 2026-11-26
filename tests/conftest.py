"""测试环境初始化：避免导入 app.main 时迁移/写入仓库内 data/exhibition.db。"""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault(
    "APP_DB",
    os.path.join(tempfile.gettempdir(), "exhibition-pytest-import.db"),
)
