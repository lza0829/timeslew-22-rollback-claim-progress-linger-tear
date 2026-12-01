from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


def connect() -> sqlite3.Connection:
    # 事务由 db() 显式 BEGIN / COMMIT 管理，避免隐式 DEFERRED 事务
    # 导致「先读单、后写戳」的间隙被并发请求插进来。
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def db(immediate: bool = False):
    """一个请求一个事务。

    immediate=True 用于所有写请求：先拿 SQLite 写锁，回滚、写戳、开单等
    互相不可穿插。中途任何异常都会整笔 ROLLBACK，回到事务前。
    """
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _add_column(conn: sqlite3.Connection, table: str, declaration: str) -> None:
    name = declaration.split()[0]
    if name not in _columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {declaration}")


def _rebuild_write_stamps(conn: sqlite3.Connection) -> None:
    """旧库的 write_stamps 没有 AUTOINCREMENT：删掉最大 id 后，
    下一条新戳会复用该 id，按原 id 再读就会读到「幽灵行」。
    有墓碑表兜底还不够（新行确实可读），所以整表重建一次。
    """
    stamps_sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='write_stamps'"
    ).fetchone()["sql"]
    if "AUTOINCREMENT" in stamps_sql.upper():
        return
    conn.execute("ALTER TABLE write_stamps RENAME TO write_stamps_old")
    conn.executescript(
        """
        CREATE TABLE write_stamps (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          device_id INTEGER NOT NULL,
          ticket_id INTEGER,
          stamp_ms INTEGER NOT NULL,
          follow TEXT NOT NULL,
          at TEXT NOT NULL,
          payload TEXT,
          state TEXT NOT NULL DEFAULT '有效',
          detached_ticket_id INTEGER,
          detached_at TEXT,
          detach_reason TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id),
          FOREIGN KEY(ticket_id) REFERENCES sync_tickets(id)
        );
        """
    )
    conn.execute(
        """
        INSERT INTO write_stamps(id, device_id, ticket_id, stamp_ms, follow, at, payload,
                                 state, detached_ticket_id, detached_at, detach_reason)
        SELECT id, device_id, ticket_id, stamp_ms, follow, at, payload,
               state, detached_ticket_id, detached_at, detach_reason
          FROM write_stamps_old
        """
    )
    conn.execute("DROP TABLE write_stamps_old")


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS devices (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          local_ms INTEGER NOT NULL,
          drift_ppm INTEGER NOT NULL DEFAULT 0,
          sync_state TEXT NOT NULL DEFAULT '空闲',
          note TEXT
        );
        CREATE TABLE IF NOT EXISTS sources (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          reachable INTEGER NOT NULL DEFAULT 1,
          offset_ms INTEGER NOT NULL DEFAULT 0,
          weight INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS sync_tickets (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          source_id INTEGER NOT NULL,
          mode TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT '在途',
          target_ms INTEGER NOT NULL,
          locked_offset_ms INTEGER,
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          detail TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id),
          FOREIGN KEY(source_id) REFERENCES sources(id)
        );
        CREATE TABLE IF NOT EXISTS step_runs (
          id INTEGER PRIMARY KEY,
          ticket_id INTEGER NOT NULL,
          before_ms INTEGER NOT NULL,
          after_ms INTEGER NOT NULL,
          at TEXT NOT NULL,
          result TEXT NOT NULL,
          FOREIGN KEY(ticket_id) REFERENCES sync_tickets(id)
        );
        CREATE TABLE IF NOT EXISTS slew_runs (
          id INTEGER PRIMARY KEY,
          ticket_id INTEGER NOT NULL,
          rate_ppm INTEGER NOT NULL,
          remain_ms INTEGER NOT NULL,
          at TEXT NOT NULL,
          result TEXT NOT NULL,
          FOREIGN KEY(ticket_id) REFERENCES sync_tickets(id)
        );
        CREATE TABLE IF NOT EXISTS write_stamps (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          device_id INTEGER NOT NULL,
          ticket_id INTEGER,
          stamp_ms INTEGER NOT NULL,
          follow TEXT NOT NULL,
          at TEXT NOT NULL,
          payload TEXT,
          state TEXT NOT NULL DEFAULT '有效',
          detached_ticket_id INTEGER,
          detached_at TEXT,
          detach_reason TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id),
          FOREIGN KEY(ticket_id) REFERENCES sync_tickets(id)
        );
        CREATE TABLE IF NOT EXISTS drift_rows (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          ticket_id INTEGER,
          status TEXT NOT NULL DEFAULT '待核',
          gap_ms INTEGER NOT NULL,
          at TEXT NOT NULL,
          note TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS align_bucket (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref_id INTEGER NOT NULL,
          projection TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS clock_rules (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          default_mode TEXT NOT NULL DEFAULT '缓变',
          step_threshold_ms INTEGER NOT NULL DEFAULT 5000,
          slew_rate_ppm INTEGER NOT NULL DEFAULT 200,
          stamp_follow TEXT NOT NULL DEFAULT '跟新钟',
          rollback_stamp_policy TEXT NOT NULL DEFAULT '留行脱钩'
        );
        CREATE TABLE IF NOT EXISTS rollback_receipts (
          id INTEGER PRIMARY KEY,
          ticket_id INTEGER NOT NULL UNIQUE,
          device_id INTEGER NOT NULL,
          policy TEXT NOT NULL,
          stamp_ids TEXT NOT NULL,
          stamp_count INTEGER NOT NULL,
          list_before INTEGER NOT NULL,
          list_after INTEGER NOT NULL,
          bound_before INTEGER NOT NULL,
          bound_after INTEGER NOT NULL,
          at TEXT NOT NULL,
          outcome TEXT NOT NULL DEFAULT '完成',
          FOREIGN KEY(ticket_id) REFERENCES sync_tickets(id)
        );
        CREATE TABLE IF NOT EXISTS stamp_tombstones (
          stamp_id INTEGER PRIMARY KEY,
          ticket_id INTEGER NOT NULL,
          device_id INTEGER NOT NULL,
          removed_at TEXT NOT NULL,
          reason TEXT NOT NULL
        );
        """
    )
    # 旧库补列（新库 CREATE 时已有）
    _add_column(conn, "write_stamps", "state TEXT NOT NULL DEFAULT '有效'")
    _add_column(conn, "write_stamps", "detached_ticket_id INTEGER")
    _add_column(conn, "write_stamps", "detached_at TEXT")
    _add_column(conn, "write_stamps", "detach_reason TEXT")
    _add_column(conn, "clock_rules", "rollback_stamp_policy TEXT NOT NULL DEFAULT '留行脱钩'")

    _rebuild_write_stamps(conn)
