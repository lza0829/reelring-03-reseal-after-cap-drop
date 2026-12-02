import os
import tempfile
from pathlib import Path

# 必须在导入 app 之前指定独立的库文件。
_TMP = Path(tempfile.mkdtemp(prefix="reelring-test-"))
os.environ["REELRING_DB"] = str(_TMP / "reelring.db")

import pytest  # noqa: E402

from app import seed  # noqa: E402
from app.config import DB_PATH  # noqa: E402


@pytest.fixture()
def fresh_db():
    """每个核对都从同一份种子状态起步：环规 4 帧、后挡一段已封口、前挡 0/1 已封口 + 槽 2 一帧在写。"""
    for suffix in ("", "-wal", "-shm"):
        try:
            Path(str(DB_PATH) + suffix).unlink()
        except FileNotFoundError:
            pass
    seed.seed_if_empty()
    yield
