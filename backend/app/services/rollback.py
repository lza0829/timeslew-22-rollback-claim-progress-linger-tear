from __future__ import annotations

from app.services.common import now_iso

# 回滚后窗内戳行的去留口径。二者互斥，一次回滚只能落一种。
POLICY_DELETE = "删行"
POLICY_DETACH = "留行脱钩"


class RollbackAborted(RuntimeError):
    """回滚中途后置条件不成立：整笔事务已退回回滚前。"""
ROLLBACK_POLICIES = (POLICY_DELETE, POLICY_DETACH)


def normalize_policy(policy: str | None, fallback: str) -> str:
    if policy is None:
        policy = fallback
    if policy not in ROLLBACK_POLICIES:
        raise ValueError("回滚口径只能是 删行 或 留行脱钩")
    return policy


def _stamp_ids(conn, ticket_id: int) -> list[int]:
    rows = conn.execute(
        "SELECT id FROM write_stamps WHERE ticket_id=? ORDER BY id",
        (ticket_id,),
    ).fetchall()
    return [r["id"] for r in rows]


def _count(conn, sql: str, args: tuple = ()) -> int:
    return conn.execute(sql, args).fetchone()["c"]


def apply_rollback(conn, ticket, policy: str, fault_hook=None) -> dict:
    """在调用方的事务内完成一次失败回滚。

    要求：ticket 当前必须是在途。本函数只做数据变更，不自行开事务；
    调用方（syncs 路由）使用 BEGIN IMMEDIATE，异常时整笔 ROLLBACK，
    因此回滚与戳行去留要么全成、要么回到回滚前。
    """
    if ticket["status"] != "在途":
        raise ValueError("仅在途单可回滚")
    if policy not in ROLLBACK_POLICIES:
        raise ValueError("回滚口径只能是 删行 或 留行脱钩")

    def checkpoint(name: str) -> None:
        if fault_hook is not None:
            fault_hook(name)

    ticket_id = ticket["id"]
    device_id = ticket["device_id"]
    stamp_ids = _stamp_ids(conn, ticket_id)
    list_before = _count(conn, "SELECT COUNT(*) AS c FROM write_stamps")
    bound_before = len(stamp_ids)
    at = now_iso()

    if policy == POLICY_DELETE:
        if stamp_ids:
            marks = ",".join("?" for _ in stamp_ids)
            conn.execute(f"DELETE FROM write_stamps WHERE id IN ({marks})", tuple(stamp_ids))
            for sid in stamp_ids:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO stamp_tombstones(stamp_id, ticket_id, device_id, removed_at, reason)
                    VALUES (?,?,?,?,?)
                    """,
                    (sid, ticket_id, device_id, at, f"校时单#{ticket_id}失败回滚删行"),
                )
        checkpoint("delete_stamps")
        # 删行后窗内不应残留任何指向本单的戳；若出现说明并发写进来了，
        # 与其静默漏删，不如整笔失败退回回滚前。
        leftover = _count(
            conn, "SELECT COUNT(*) AS c FROM write_stamps WHERE ticket_id=?", (ticket_id,)
        )
        if leftover:
            raise RollbackAborted("删行口径下仍有窗内戳，回滚作废")
    else:  # 留行脱钩
        if stamp_ids:
            marks = ",".join("?" for _ in stamp_ids)
            conn.execute(
                f"""
                UPDATE write_stamps
                   SET state='已脱钩',
                       detached_ticket_id=ticket_id,
                       detached_at=?,
                       detach_reason=?,
                       ticket_id=NULL
                 WHERE id IN ({marks})
                """,
                (at, f"校时单#{ticket_id}失败回滚", *stamp_ids),
            )
        checkpoint("detach_stamps")
        leftover = _count(
            conn, "SELECT COUNT(*) AS c FROM write_stamps WHERE ticket_id=?", (ticket_id,)
        )
        if leftover:
            raise RollbackAborted("留行脱钩口径下仍有戳挂在单上，回滚作废")

    list_after = _count(conn, "SELECT COUNT(*) AS c FROM write_stamps")
    bound_after = _count(
        conn, "SELECT COUNT(*) AS c FROM write_stamps WHERE ticket_id=?", (ticket_id,)
    )

    # 两种口径的共同后置条件：本单不再有任何有效绑戳。
    if bound_after != 0:
        raise RollbackAborted("回滚后仍存在绑戳，回滚作废")
    if policy == POLICY_DELETE and list_after != list_before - bound_before:
        raise RollbackAborted("删行口径列表条数不守恒，回滚作废")
    if policy == POLICY_DETACH and list_after != list_before:
        raise RollbackAborted("留行口径列表条数不应变化，回滚作废")

    conn.execute(
        "UPDATE sync_tickets SET status=?, closed_at=?, detail=? WHERE id=?",
        ("已回滚", at, (ticket["detail"] or "") + f" | 失败回滚（{policy}）", ticket_id),
    )
    checkpoint("close_ticket")
    conn.execute("UPDATE devices SET sync_state=? WHERE id=?", ("空闲", device_id))
    conn.execute(
        "INSERT INTO align_bucket(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        (
            "回滚",
            ticket_id,
            f"{policy}/戳{bound_before}->绑{bound_after}/列表{list_before}->{list_after}",
            at,
        ),
    )
    cur = conn.execute(
        """
        INSERT INTO rollback_receipts(
            ticket_id, device_id, policy, stamp_ids, stamp_count,
            list_before, list_after, bound_before, bound_after, at, outcome
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            ticket_id,
            device_id,
            policy,
            ",".join(str(i) for i in stamp_ids),
            len(stamp_ids),
            list_before,
            list_after,
            bound_before,
            bound_after,
            at,
            "完成",
        ),
    )
    checkpoint("write_receipt")
    return receipt_row(conn, cur.lastrowid)


def receipt_row(conn, receipt_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM rollback_receipts WHERE id=?", (receipt_id,)
    ).fetchone()
    if row is None:
        return {}
    d = dict(row)
    d["戳id清单"] = [int(x) for x in d["stamp_ids"].split(",") if x]
    d["口径"] = d["policy"]
    d["回执戳数"] = d["stamp_count"]
    d["列表回滚前"] = d["list_before"]
    d["列表回滚后"] = d["list_after"]
    d["绑戳回滚前"] = d["bound_before"]
    d["绑戳回滚后"] = d["bound_after"]
    return d


def receipts_for_ticket(conn, ticket_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id FROM rollback_receipts WHERE ticket_id=? ORDER BY id DESC",
        (ticket_id,),
    ).fetchall()
    return [receipt_row(conn, r["id"]) for r in rows]


def latest_receipt(conn, ticket_id: int) -> dict | None:
    row = conn.execute(
        "SELECT id FROM rollback_receipts WHERE ticket_id=? ORDER BY id DESC LIMIT 1",
        (ticket_id,),
    ).fetchone()
    return receipt_row(conn, row["id"]) if row else None
