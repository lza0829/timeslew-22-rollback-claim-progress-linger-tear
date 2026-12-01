from __future__ import annotations

import os

os.environ.setdefault("TIMESLEW_ALLOW_FAULT_INJECT", "1")


def _setup(client, follow="跟新钟", policy="留行脱钩"):
    r = client.patch("/api/钟规", json={"stamp_follow": follow, "rollback_stamp_policy": policy})
    assert r.status_code == 200, r.text


def _open(client, device_id=1, source_id=1, mode="缓变"):
    r = client.post("/api/校时单", json={"device_id": device_id, "source_id": source_id, "mode": mode})
    assert r.status_code == 200, r.text
    return r.json()


def _stamp(client, device_id=1, payload="窗内"):
    r = client.post("/api/写戳", json={"device_id": device_id, "payload": payload})
    assert r.status_code == 200, r.text
    return r.json()


def _list_count(client):
    return client.get("/api/写戳/统计").json()["列表条数"]


def _align_count(client):
    return client.get("/api/对读").json()["写戳条数"]


def _rollback(client, tid, policy):
    return client.post(f"/api/校时单/{tid}/失败回滚", json={"policy": policy})


# ---- 删行臂 ---------------------------------------------------------------

def test_delete_policy_stamp_gone_list_drops_404_stable(client):
    _setup(client)
    t = _open(client)
    ids = [_stamp(client)["id"] for _ in range(3)]
    assert _list_count(client) == 3
    assert _align_count(client) == 3

    r = _rollback(client, t["id"], "删行")
    assert r.status_code == 200, r.text
    receipt = r.json()["回滚回执"]
    assert receipt["口径"] == "删行"
    assert receipt["戳id清单"] == ids
    assert receipt["列表回滚前"] == 3 and receipt["列表回滚后"] == 0

    # 原 id 再读必须稳定 404
    for sid in ids:
        assert client.get(f"/api/写戳/{sid}").status_code == 404

    # 列表条数与对读戳格同跳变空
    assert _list_count(client) == 0
    assert _align_count(client) == 0

    # 绑单旁读为空
    side = client.get(f"/api/校时单/{t['id']}/绑戳旁读").json()
    assert side["绑戳条数"] == 0
    assert side["已脱钩条数"] == 0


def test_delete_policy_receipt_list_and_reread_same_screen(client):
    _setup(client)
    t = _open(client)
    _stamp(client)
    _stamp(client)
    _rollback(client, t["id"], "删行")
    view = client.get(f"/api/校时单/{t['id']}/回执与列表").json()
    assert view["列表与回执一致"] is True
    assert view["写戳列表条数"] == view["回执"]["列表回滚后"]
    assert all(not p["可读"] and p["code"] == 404 for p in view["原id再读"])


def test_delete_then_new_stamp_never_reuses_old_id(client):
    """删行口径下按原 id 读稳定 404：新写戳不能复用被删 id。"""
    _setup(client)
    t = _open(client)
    ids = [_stamp(client)["id"] for _ in range(2)]
    _rollback(client, t["id"], "删行")

    t2 = _open(client)
    new = _stamp(client, payload="新单戳")
    assert new["id"] not in ids
    for sid in ids:
        assert client.get(f"/api/写戳/{sid}").status_code == 404
    # 新行可读，旧 id 仍 404：不存在幽灵行
    assert client.get(f"/api/写戳/{new['id']}").status_code == 200


# ---- 留行臂 ---------------------------------------------------------------

def test_detach_policy_stamp_stays_but_unbound(client):
    _setup(client)
    t = _open(client)
    ids = [_stamp(client)["id"] for _ in range(2)]
    r = _rollback(client, t["id"], "留行脱钩")
    assert r.status_code == 200, r.text
    receipt = r.json()["回滚回执"]
    assert receipt["列表回滚后"] == 2
    assert receipt["绑戳回滚后"] == 0

    assert _list_count(client) == 2
    assert _align_count(client) == 2
    for sid in ids:
        g = client.get(f"/api/写戳/{sid}")
        assert g.status_code == 200
        body = g.json()
        assert body["state"] == "已脱钩"
        assert body["ticket_id"] is None
        assert body["在途有效绑定"] is False

    side = client.get(f"/api/校时单/{t['id']}/绑戳旁读").json()
    assert side["绑戳条数"] == 0
    assert side["已脱钩条数"] == 2


def test_detach_then_reopen_old_stamps_never_leak_into_new_ticket(client):
    _setup(client)
    t = _open(client)
    old_ids = [_stamp(client)["id"] for _ in range(2)]
    _rollback(client, t["id"], "留行脱钩")

    t2 = _open(client, mode="步进")
    _stamp(client, payload="新单戳")
    side = client.get(f"/api/校时单/{t2['id']}/绑戳旁读").json()
    assert side["绑戳条数"] == 1
    assert all(s["id"] not in old_ids for s in side["绑戳"])

    # 旧戳 id 不得串进新单
    for sid in old_ids:
        body = client.get(f"/api/写戳/{sid}").json()
        assert body["ticket_id"] is None
        assert body["detached_ticket_id"] == t["id"]

    # 旧已回滚单拒收新戳
    r = client.post("/api/写戳", json={"device_id": 1, "ticket_id": t["id"]})
    assert r.status_code == 409


# ---- 半截 / 回滚作废必须回到回滚前 ------------------------------------------

def _snapshot(client, tid):
    ticket = client.get(f"/api/校时单/{tid}").json()
    stamps = client.get("/api/写戳").json()
    device = client.get("/api/设备/1").json()
    return {
        "status": ticket["status"],
        "detail": ticket["detail"],
        "receipt": ticket["回滚回执"],
        "stamp_ids": sorted(s["id"] for s in stamps),
        "stamp_states": {s["id"]: s["state"] for s in stamps},
        "stamp_tickets": {s["id"]: s["ticket_id"] for s in stamps},
        "device_state": device["sync_state"],
    }


def test_halfway_rollback_returns_to_pre_rollback(client):
    _setup(client)
    for fault in ("delete_stamps", "close_ticket", "write_receipt"):
        t = _open(client)
        ids = [_stamp(client)["id"] for _ in range(2)]
        before = _snapshot(client, t["id"])

        r = client.post(
            f"/api/校时单/{t['id']}/失败回滚",
            json={"policy": "删行"},
            headers={"X-Test-Fault": fault},
        )
        assert r.status_code == 409, (fault, r.text)
        assert r.json()["回滚结果"] == "作废"

        after = _snapshot(client, t["id"])
        assert after["status"] == "在途", fault
        assert after["receipt"] == before["receipt"] is None, fault
        for sid in ids:
            assert sid in after["stamp_ids"], fault
            assert after["stamp_states"][sid] == "有效", fault
            assert after["stamp_tickets"][sid] == t["id"], fault
        assert after["device_state"] == "校时中", fault
        # 半截回退后仍可按原 id 读到戳
        for sid in ids:
            assert client.get(f"/api/写戳/{sid}").status_code == 200
        # 清理，下一轮夹具用新设备状态
        client.post(f"/api/校时单/{t['id']}/收口")


def test_halfway_rollback_detach_arm_returns_to_pre_rollback(client):
    _setup(client)
    t = _open(client)
    ids = [_stamp(client)["id"] for _ in range(2)]
    r = client.post(
        f"/api/校时单/{t['id']}/失败回滚",
        json={"policy": "留行脱钩"},
        headers={"X-Test-Fault": "detach_stamps"},
    )
    assert r.status_code == 409
    for sid in ids:
        body = client.get(f"/api/写戳/{sid}").json()
        assert body["state"] == "有效"
        assert body["ticket_id"] == t["id"]
    assert client.get(f"/api/校时单/{t['id']}").json()["status"] == "在途"


def test_rollback_only_inflight_and_single_receipt(client):
    _setup(client)
    t = _open(client)
    _stamp(client)
    assert _rollback(client, t["id"], "删行").status_code == 200
    # 二次回滚 409，不产生第二份回执
    assert _rollback(client, t["id"], "删行").status_code == 409
    receipts = client.get(f"/api/校时单/{t['id']}/回滚回执").json()
    assert len(receipts) == 1


# ---- 回滚与写戳交错并发 -----------------------------------------------------

def test_rollback_vs_write_interleave_never_double_books(client):
    _setup(client)
    t = _open(client)
    for _ in range(5):
        _stamp(client)

    # 回滚与写戳交错：无论写戳落在回滚前还是回滚后，
    # 已回滚单都不允许保留有效绑戳，列表条数与回执账要合得上。
    import threading

    results = []

    def writer():
        results.append(client.post("/api/写戳", json={"device_id": 1, "payload": "并发"}))

    def roller():
        results.append(_rollback(client, t["id"], "留行脱钩"))

    th1 = threading.Thread(target=writer)
    th2 = threading.Thread(target=roller)
    th1.start()
    th2.start()
    th1.join()
    th2.join()

    side = client.get(f"/api/校时单/{t['id']}/绑戳旁读").json()
    assert side["绑戳条数"] == 0
    rl = client.get(f"/api/校时单/{t['id']}/回执与列表").json()
    assert rl["本单绑戳条数"] == 0
    assert rl["列表与回执一致"] is True
    # 回执清单里的每个原 id 再读都必须可读且已脱钩
    for p in rl["原id再读"]:
        assert p["可读"] and p["态"] == "已脱钩"


# ---- 步进 / 缓变 模式另立 ---------------------------------------------------

def test_rollback_in_step_mode_keeps_step_history_and_blocks_new_step(client):
    _setup(client)
    t = _open(client, mode="步进")
    _stamp(client)
    assert client.post(f"/api/拨表/{t['id']}").status_code == 200
    assert len(client.get("/api/拨表").json()) == 1

    r = _rollback(client, t["id"], "删行")
    assert r.status_code == 200
    # 拨表历史保留，但已回滚单不能再拨/再拧
    assert len(client.get("/api/拨表").json()) == 1
    assert client.post(f"/api/拨表/{t['id']}").status_code == 409
    assert client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500}).status_code == 409
    assert _list_count(client) == 0


def test_rollback_in_slew_mode_keeps_slew_history_and_frees_device(client):
    _setup(client)
    t = _open(client, mode="缓变")
    _stamp(client)
    _stamp(client)
    assert client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500}).status_code == 200
    assert client.get("/api/设备/1").json()["sync_state"] == "校时中"

    r = _rollback(client, t["id"], "留行脱钩")
    assert r.status_code == 200
    assert len(client.get("/api/拧表").json()) == 1
    # 设备同步态旁读：回滚后不得仍显示挂在途
    assert client.get("/api/设备/1").json()["sync_state"] == "空闲"
    side = client.get(f"/api/校时单/{t['id']}/绑戳旁读").json()
    assert side["绑戳条数"] == 0
