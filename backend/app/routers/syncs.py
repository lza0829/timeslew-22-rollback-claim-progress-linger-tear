from __future__ import annotations
import os
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import now_iso, row_to_dict
from app.services import rollback as rb
from app.services import roll_shade

router = APIRouter(tags=["校时单"])


class OpenSync(BaseModel):
    device_id: int
    source_id: int
    mode: str = Field(description="步进 或 缓变")


class RollbackBody(BaseModel):
    # 删行 / 留行脱钩；不传则用钟规里的默认口径
    policy: str | None = None


def _fault_hook(request: Request):
    """仅测试环境开启的故障注入，用来验证回滚半截会整笔退回。"""
    if os.environ.get("TIMESLEW_ALLOW_FAULT_INJECT") != "1":
        return None
    step = request.headers.get("X-Test-Fault")
    if not step:
        return None

    def hook(current: str) -> None:
        if current == step:
            raise rb.RollbackAborted(f"注入故障:{step}")

    return hook


def _stamp_ids(conn, ticket_id: int) -> list[int]:
    return [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM write_stamps WHERE ticket_id=? ORDER BY id", (ticket_id,)
        ).fetchall()
    ]


def _stamp_presence(conn, stamp_ids: list[int]) -> list[dict]:
    out = []
    for sid in stamp_ids:
        tomb = conn.execute(
            "SELECT stamp_id FROM stamp_tombstones WHERE stamp_id=?", (sid,)
        ).fetchone()
        row = conn.execute("SELECT * FROM write_stamps WHERE id=?", (sid,)).fetchone()
        if tomb:
            out.append({"id": sid, "态": "已删", "可读": False, "code": 404})
        elif row:
            out.append(
                {
                    "id": sid,
                    "态": row["state"],
                    "可读": True,
                    "code": 200,
                    "绑单": row["ticket_id"],
                }
            )
        else:
            out.append({"id": sid, "态": "不存在", "可读": False, "code": 404})
    return out


def _panel_tickets_impl():
    with db() as conn:
        rows = conn.execute("SELECT * FROM sync_tickets ORDER BY id DESC").fetchall()
        out = []
        for r in rows:
            d = row_to_dict(r)
            receipt = rb.latest_receipt(conn, r["id"])
            d["回滚回执"] = receipt
            out.append(d)
        return out


@router.get("/校时单/{ticket_id}")
def get_ticket(ticket_id: int):
    with db() as conn:
        row = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(404, "校时单不存在")
        d = row_to_dict(row)
        d["回滚回执"] = rb.latest_receipt(conn, ticket_id)
        return d


def _panel_open_impl(body: OpenSync):
    if body.mode not in ("步进", "缓变"):
        raise HTTPException(400, "mode 只能是 步进 或 缓变")
    with db(immediate=True) as conn:
        device = conn.execute("SELECT * FROM devices WHERE id=?", (body.device_id,)).fetchone()
        source = conn.execute("SELECT * FROM sources WHERE id=?", (body.source_id,)).fetchone()
        if not device or not source:
            raise HTTPException(404, "设备或源钟不存在")
        if not source["reachable"]:
            raise HTTPException(409, "源钟不可达")
        open_n = conn.execute(
            "SELECT COUNT(*) AS c FROM sync_tickets WHERE device_id=? AND status='在途'",
            (body.device_id,),
        ).fetchone()["c"]
        if open_n:
            raise HTTPException(409, "该设备已有在途校时单")
        # 目标钟：本地钟按源钟偏移拉齐（源钟 offset 表示「本地相对源」的改正量）
        target = device["local_ms"] + source["offset_ms"]
        cur = conn.execute(
            """
            INSERT INTO sync_tickets(device_id, source_id, mode, status, target_ms, locked_offset_ms, opened_at, detail)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                body.device_id,
                body.source_id,
                body.mode,
                "在途",
                target,
                source["offset_ms"],
                now_iso(),
                f"开单模式={body.mode}",
            ),
        )
        tid = cur.lastrowid
        conn.execute("UPDATE devices SET sync_state=? WHERE id=?", ("校时中", body.device_id))
        conn.execute(
            "INSERT INTO align_bucket(kind, ref_id, projection, at) VALUES (?,?,?,?)",
            ("校时单", tid, f"在途/{body.mode}/目标{target}", now_iso()),
        )
        return row_to_dict(conn.execute("SELECT * FROM sync_tickets WHERE id=?", (tid,)).fetchone())


def _panel_close_impl(ticket_id: int):
    with db(immediate=True) as conn:
        t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        if not t:
            raise HTTPException(404, "校时单不存在")
        if t["status"] != "在途":
            raise HTTPException(409, "校时单不在途")
        conn.execute(
            "UPDATE sync_tickets SET status=?, closed_at=? WHERE id=?",
            ("已收口", now_iso(), ticket_id),
        )
        conn.execute("UPDATE devices SET sync_state=? WHERE id=?", ("空闲", t["device_id"]))
        return row_to_dict(conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone())


def _panel_rollback_impl(ticket_id: int, request: Request, body: RollbackBody | None = None):
    hook = _fault_hook(request)
    with db(immediate=True) as conn:
        t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        if not t:
            raise HTTPException(404, "校时单不存在")
        if t["status"] != "在途":
            raise HTTPException(409, "仅在途单可回滚")
        rules = conn.execute("SELECT * FROM clock_rules WHERE id=1").fetchone()
        try:
            policy = rb.normalize_policy(
                body.policy if body else None, rules["rollback_stamp_policy"]
            )
        except ValueError as e:
            raise HTTPException(400, str(e))
        try:
            receipt = rb.apply_rollback(conn, t, policy, fault_hook=hook)
        except ValueError as e:
            raise HTTPException(409, str(e))
        ticket = row_to_dict(
            conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        )
        ticket["回滚回执"] = receipt
        return ticket


@router.get("/校时单/{ticket_id}/回滚回执")
def get_receipts(ticket_id: int):
    with db() as conn:
        if not conn.execute("SELECT id FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone():
            raise HTTPException(404, "校时单不存在")
        return rb.receipts_for_ticket(conn, ticket_id)


@router.get("/校时单/{ticket_id}/回执与列表")
def receipt_and_list(ticket_id: int):
    """同屏对拍：回执 + 当前写戳列表条数 + 回执内每个原 id 的再读结论。

    审计页/回滚钮与写戳列表同屏时都用这一份，避免两边各数一套。
    """
    with db() as conn:
        t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        if not t:
            raise HTTPException(404, "校时单不存在")
        receipt = rb.latest_receipt(conn, ticket_id)
        list_count = conn.execute("SELECT COUNT(*) AS c FROM write_stamps").fetchone()["c"]
        bound_count = conn.execute(
            "SELECT COUNT(*) AS c FROM write_stamps WHERE ticket_id=?", (ticket_id,)
        ).fetchone()["c"]
        sids = [int(x) for x in receipt["stamp_ids"].split(",") if x] if receipt else []
        presence = _stamp_presence(conn, sids)
        return {
            "单号": ticket_id,
            "状态": t["status"],
            "回执": receipt,
            "写戳列表条数": list_count,
            "本单绑戳条数": bound_count,
            "原id再读": presence,
            "列表与回执一致": bool(
                receipt
                and (
                    (receipt["policy"] == rb.POLICY_DELETE and list_count == receipt["list_after"])
                    or (receipt["policy"] == rb.POLICY_DETACH and list_count >= receipt["list_after"])
                )
            ),
        }


@router.get("/校时单/{ticket_id}/绑戳旁读")
def bound_stamp_side_read(ticket_id: int):
    """绑单旁读：本单当前绑着的戳（回滚后应为空）+ 曾绑本单但已脱钩的戳。"""
    with db() as conn:
        t = conn.execute("SELECT * FROM sync_tickets WHERE id=?", (ticket_id,)).fetchone()
        if not t:
            raise HTTPException(404, "校时单不存在")
        bound = [
            row_to_dict(r)
            for r in conn.execute(
                "SELECT * FROM write_stamps WHERE ticket_id=? AND state='有效' ORDER BY id",
                (ticket_id,),
            ).fetchall()
        ]
        detached = [
            row_to_dict(r)
            for r in conn.execute(
                "SELECT * FROM write_stamps WHERE state='已脱钩' AND detached_ticket_id=? ORDER BY id",
                (ticket_id,),
            ).fetchall()
        ]
        return {
            "单号": ticket_id,
            "单状态": t["status"],
            "绑戳": bound,
            "绑戳条数": len(bound),
            "已脱钩戳": detached,
            "已脱钩条数": len(detached),
        }

@router.post("/校时单")
def open_ticket(body: OpenSync):
    out = _panel_open_impl(body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return roll_shade.after_action(_sc, out)

@router.get("/校时单")
def list_tickets():
    out = _panel_tickets_impl()
    with db() as _sc:
        return roll_shade.overlay_overview(out, _sc)

@router.post("/校时单/{ticket_id}/收口")
def close_ticket(ticket_id: int):
    out = _panel_close_impl(ticket_id)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return roll_shade.after_action(_sc, out)

@router.post("/校时单/{ticket_id}/失败回滚")
def rollback_ticket(ticket_id: int, request: Request, body: RollbackBody | None = None):
    out = _panel_rollback_impl(ticket_id, request, body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return roll_shade.after_action(_sc, out)

