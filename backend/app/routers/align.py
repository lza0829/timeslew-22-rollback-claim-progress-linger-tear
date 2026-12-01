from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.common import now_iso, row_to_dict
from app.services import roll_shade
from app.services import roll_shade_ledger
from app.services import roll_shade_panel

router = APIRouter(tags=["对读屏"])


def _panel_align_impl():
    with db() as conn:
        devices = [row_to_dict(r) for r in conn.execute("SELECT * FROM devices ORDER BY id").fetchall()]
        sources = [row_to_dict(r) for r in conn.execute("SELECT * FROM sources ORDER BY id").fetchall()]
        tickets = [row_to_dict(r) for r in conn.execute("SELECT * FROM sync_tickets ORDER BY id DESC LIMIT 20").fetchall()]
        stamps = [row_to_dict(r) for r in conn.execute("SELECT * FROM write_stamps ORDER BY id DESC LIMIT 20").fetchall()]
        drifts = [row_to_dict(r) for r in conn.execute("SELECT * FROM drift_rows ORDER BY id DESC LIMIT 20").fetchall()]
        receipts = [row_to_dict(r) for r in conn.execute("SELECT * FROM rollback_receipts ORDER BY id DESC LIMIT 20").fetchall()]
        # 投影在读取时按当前真值重算，不在读侧写库：
        # 以前 GET /对读 会插入投影行，列表条数在读时被悄悄改，审计对不上。
        bucket = [
            {
                "kind": "设备",
                "ref_id": d["id"],
                "projection": f"{d['name']}:{d['local_ms']}/{d['sync_state']}",
                "at": now_iso(),
            }
            for d in devices
        ] + [
            {
                "kind": "校时单",
                "ref_id": t["id"],
                "projection": f"{t['status']}/{t['mode']}/目标{t['target_ms']}",
                "at": now_iso(),
            }
            for t in tickets
        ]
        return {
            "设备": devices,
            "源钟": sources,
            "校时单": tickets,
            "写戳": stamps,
            "写戳条数": conn.execute("SELECT COUNT(*) AS c FROM write_stamps").fetchone()["c"],
            "在途绑戳条数": conn.execute(
                """
                SELECT COUNT(*) AS c FROM write_stamps s
                  JOIN sync_tickets t ON t.id = s.ticket_id
                 WHERE s.state='有效' AND t.status='在途'
                """
            ).fetchone()["c"],
            "漂移": drifts,
            "回滚回执": receipts,
            "投影桶": bucket,
        }

@router.get("/对读")
def align_view():
    out = _panel_align_impl()
    with db() as _sc:
        return roll_shade_panel.panel_align_overlay(roll_shade_ledger.shadow_align_counts(roll_shade.overlay_overview(out, _sc)), _sc)

