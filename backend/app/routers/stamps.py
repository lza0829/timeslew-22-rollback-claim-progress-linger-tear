from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services.common import now_iso, row_to_dict
from app.services import roll_shade
from app.services import roll_shade_ledger

router = APIRouter(tags=["在途写戳"])

FOLLOW_VALUES = ("跟新钟", "跟旧钟")


class StampWrite(BaseModel):
    device_id: int
    payload: str = "业务事件"
    # 可选显式绑单：用于核验「已回滚单不得再收新戳」。
    ticket_id: int | None = None


def _ticket_state(conn, row) -> dict | None:
    if not row or row["ticket_id"] is None:
        return None
    t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (row["ticket_id"],)).fetchone()
    if not t:
        return None
    return {"id": t["id"], "status": t["status"], "mode": t["mode"], "device_id": t["device_id"]}


def _stamp_view(conn, row) -> dict:
    d = row_to_dict(row)
    t = _ticket_state(conn, row)
    d["绑单"] = t
    d["在途有效绑定"] = bool(
        d.get("state") == "有效" and d.get("ticket_id") is not None and t and t["status"] == "在途"
    )
    return d


def _tombstone(conn, stamp_id: int):
    return conn.execute(
        "SELECT * FROM stamp_tombstones WHERE stamp_id=?", (stamp_id,)
    ).fetchone()


def _panel_stamps_list_impl():
    with db() as conn:
        rows = conn.execute("SELECT * FROM write_stamps ORDER BY id DESC").fetchall()
        return [_stamp_view(conn, r) for r in rows]


@router.get("/写戳/统计")
def stamp_stats():
    with db() as conn:
        total = conn.execute("SELECT COUNT(*) AS c FROM write_stamps").fetchone()["c"]
        bound = conn.execute(
            """
            SELECT COUNT(*) AS c FROM write_stamps s
              JOIN sync_tickets t ON t.id = s.ticket_id
             WHERE s.state='有效' AND t.status='在途'
            """
        ).fetchone()["c"]
        return {"列表条数": total, "在途绑戳条数": bound}


@router.get("/写戳/{stamp_id}")
def get_stamp(stamp_id: int):
    with db() as conn:
        if _tombstone(conn, stamp_id):
            # 删行口径下按原 id 再读必须稳定 404，哪怕后来新行用了别的 id。
            raise HTTPException(404, "写戳已随回滚删除")
        row = conn.execute("SELECT * FROM write_stamps WHERE id=?", (stamp_id,)).fetchone()
        if not row:
            raise HTTPException(404, "写戳不存在")
        return _stamp_view(conn, row)


def _panel_stamp_impl(body: StampWrite):
    with db(immediate=True) as conn:
        d = conn.execute("SELECT * FROM devices WHERE id=?", (body.device_id,)).fetchone()
        if not d:
            raise HTTPException(404, "设备不存在")
        rules = conn.execute("SELECT * FROM clock_rules WHERE id=1").fetchone()

        if body.ticket_id is not None:
            ticket = conn.execute(
                "SELECT * FROM sync_tickets WHERE id=?", (body.ticket_id,)
            ).fetchone()
            if not ticket:
                raise HTTPException(404, "校时单不存在")
            if ticket["device_id"] != body.device_id:
                raise HTTPException(409, "校时单不属于该设备")
            if ticket["status"] != "在途":
                raise HTTPException(409, f"拒绝写戳：校时单已{ticket['status']}")
        else:
            ticket = conn.execute(
                "SELECT * FROM sync_tickets WHERE device_id=? AND status='在途' ORDER BY id DESC LIMIT 1",
                (body.device_id,),
            ).fetchone()

        follow = rules["stamp_follow"]
        if follow not in FOLLOW_VALUES:
            raise HTTPException(409, "写戳跟随口径非法")

        if ticket and follow == "跟新钟":
            stamp_ms = ticket["target_ms"]
            tid = ticket["id"]
        elif ticket and follow == "跟旧钟":
            stamp_ms = d["local_ms"]
            tid = ticket["id"]
        else:
            stamp_ms = d["local_ms"]
            tid = None
        cur = conn.execute(
            "INSERT INTO write_stamps(device_id, ticket_id, stamp_ms, follow, at, payload, state) "
            "VALUES (?,?,?,?,?,?, '有效')",
            (body.device_id, tid, stamp_ms, follow, now_iso(), body.payload),
        )
        row = conn.execute("SELECT * FROM write_stamps WHERE id=?", (cur.lastrowid,)).fetchone()
        return _stamp_view(conn, row)

@router.post("/写戳")
def write_stamp(body: StampWrite):
    out = _panel_stamp_impl(body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return roll_shade_ledger.mirror_receipt(_sc, roll_shade.after_action(_sc, out))

@router.get("/写戳")
def list_stamps():
    out = _panel_stamps_list_impl()
    with db() as _sc:
        return roll_shade.overlay_overview(out, _sc)

