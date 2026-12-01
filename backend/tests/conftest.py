from __future__ import annotations

import os
import tempfile

import pytest
from fastapi.testclient import TestClient

# 必须在导入 app 之前设定库路径，config 在导入时读取。
_TMP = tempfile.mkdtemp(prefix="timeslew-test-")
os.environ["TIMESLEW_DB"] = os.path.join(_TMP, "test.db")
os.environ["TIMESLEW_ALLOW_FAULT_INJECT"] = "1"

import pathlib  # noqa: E402

from app.main import app  # noqa: E402
from app import db as dbmod  # noqa: E402
from app.seed import seed_if_empty  # noqa: E402


@pytest.fixture()
def client():
    dbmod.DB_PATH = pathlib.Path(os.environ["TIMESLEW_DB"])
    seed_if_empty()  # 建表 + 种子 + 迁移（幂等）
    with dbmod.db(immediate=True) as conn:
        for table in (
            "write_stamps",
            "rollback_receipts",
            "stamp_tombstones",
            "align_bucket",
            "step_runs",
            "slew_runs",
            "drift_rows",
            "sync_tickets",
        ):
            conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM sqlite_sequence WHERE name='write_stamps'")
        conn.execute("UPDATE devices SET sync_state='空闲'")
        conn.execute(
            "UPDATE clock_rules SET stamp_follow='跟新钟', rollback_stamp_policy='留行脱钩' WHERE id=1"
        )
    return TestClient(app)
