from __future__ import annotations

# RB-22 回归：回滚收口一致性。
# 不变量（题面口径）：
#   1. 回滚完成只以真值为准——单态=已回滚、设备=空闲、有效绑戳=0，不能只看写口返回。
#   2. 回滚后不得再拨/再拧，非在途单不得回滚，被拒动作不留回执、不改单态。
#   3. 半截失败整笔回到回滚前；回滚与写戳交错后不残留任何有效绑戳。
#   4. 对读屏与列表口读的是真值，不存在 surface_ok / surface_status 之类的遮罩字段。
import threading


def _setup(client, policy="留行脱钩"):
    r = client.patch("/api/钟规", json={"stamp_follow": "跟新钟", "rollback_stamp_policy": policy})
    assert r.status_code == 200, r.text


def _open(client, device=1, mode="缓变"):
    return client.post("/api/校时单", json={"device_id": device, "source_id": 1, "mode": mode}).json()


def _stamp(client, device=1, payload="窗内"):
    return client.post("/api/写戳", json={"device_id": device, "payload": payload}).json()


def _rb(client, tid, policy="留行脱钩", fault=None):
    headers = {"X-Test-Fault": fault} if fault else {}
    return client.post(f"/api/校时单/{tid}/失败回滚", json={"policy": policy}, headers=headers)


def _true_ticket(client, tid):
    return client.get(f"/api/校时单/{tid}").json()


def test_rollback_completion_judged_by_true_state_not_button(client):
    """在途回滚：写口返回与真值必须同为已回滚，进度水位一起清。"""
    _setup(client)
    t = _open(client)
    _stamp(client), _stamp(client)
    client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500})

    r = _rb(client, t["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "已回滚"
    assert body["回滚回执"]["outcome"] == "完成"

    # 真值口（不经任何遮罩）
    ticket = _true_ticket(client, t["id"])
    assert ticket["status"] == "已回滚"
    assert ticket["closed_at"] is not None
    assert client.get("/api/设备/1").json()["sync_state"] == "空闲"

    side = client.get(f"/api/校时单/{t['id']}/绑戳旁读").json()
    assert side["绑戳条数"] == 0 and side["单状态"] == "已回滚"

    align = client.get("/api/对读").json()
    row = next(x for x in align["校时单"] if x["id"] == t["id"])
    assert row["status"] == "已回滚"
    assert "surface_status" not in row and "surface_ok" not in align
    assert align["在途绑戳条数"] == 0
    # 审计行指回同一笔，且与单态不矛盾
    receipt = next(x for x in align["回滚回执"] if x["ticket_id"] == t["id"])
    assert receipt["outcome"] == "完成" and receipt["bound_after"] == 0


def test_list_endpoints_return_plain_truth_after_rollback(client):
    """回滚后各列表口正常返回数组真值，不再 500、不掺遮罩字段。"""
    _setup(client)
    t = _open(client)
    _stamp(client)
    assert _rb(client, t["id"]).status_code == 200

    tickets = client.get("/api/校时单")
    assert tickets.status_code == 200 and isinstance(tickets.json(), list)
    assert all("surface_status" not in x for x in tickets.json())
    slews = client.get("/api/拧表")
    assert slews.status_code == 200 and isinstance(slews.json(), list)
    stamps = client.get("/api/写戳")
    assert stamps.status_code == 200 and isinstance(stamps.json(), list)
    assert all("surface_ok" not in s for s in stamps.json())


def test_rolled_back_ticket_rejects_more_step_and_slew(client):
    """完成后仍去拧/拨：已回滚单必须 409，进度历史保留。"""
    _setup(client)
    # 缓变臂
    t = _open(client, mode="缓变")
    _stamp(client)
    assert client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500}).status_code == 200
    assert _rb(client, t["id"]).status_code == 200
    assert client.post(f"/api/拧表/{t['id']}", json={"apply_ms": 500}).status_code == 409
    assert len(client.get("/api/拧表").json()) == 1  # 历史保留

    # 步进臂（用设备2，设备1已无在途单）
    t2 = _open(client, device=2, mode="步进")
    _stamp(client, device=2)
    assert client.post(f"/api/拨表/{t2['id']}").status_code == 200
    assert _rb(client, t2["id"], policy="删行").status_code == 200
    assert client.post(f"/api/拨表/{t2['id']}").status_code == 409
    assert len(client.get("/api/拨表").json()) == 1


def test_non_inflight_ticket_rollback_is_rejected_without_side_effects(client):
    """已收口单回滚必须 409，不写回执、不改单态/设备态（空闲误点不冒充结论）。"""
    _setup(client)
    t = _open(client)
    _stamp(client)
    assert client.post(f"/api/校时单/{t['id']}/收口").status_code == 200
    assert client.get("/api/设备/1").json()["sync_state"] == "空闲"

    r = _rb(client, t["id"])
    assert r.status_code == 409, r.text
    assert _true_ticket(client, t["id"])["status"] == "已收口"
    assert client.get(f"/api/校时单/{t['id']}/回滚回执").json() == []
    assert client.get("/api/设备/1").json()["sync_state"] == "空闲"
    # 不存在的单 404
    assert _rb(client, 999999).status_code == 404


def test_halfway_failure_rolls_back_to_pre_rollback(client):
    """半截注入故障：整笔退回，单仍在途、戳仍绑定、无回执。"""
    _setup(client)
    t = _open(client)
    ids = [_stamp(client)["id"], _stamp(client)["id"]]

    r = _rb(client, t["id"], fault="close_ticket")
    assert r.status_code == 409 and r.json()["回滚结果"] == "作废"

    assert _true_ticket(client, t["id"])["status"] == "在途"
    assert _true_ticket(client, t["id"])["回滚回执"] is None
    side = client.get(f"/api/校时单/{t['id']}/绑戳旁读").json()
    assert side["绑戳条数"] == 2
    for sid in ids:
        g = client.get(f"/api/写戳/{sid}").json()
        assert g["state"] == "有效" and g["ticket_id"] == t["id"]


def test_rollback_vs_stamp_interleave_leaves_no_bound_stamp(client):
    """回滚与写戳并发：结束后不允许任何有效绑戳，对读格不自称已清却残留。"""
    _setup(client)
    t = _open(client)
    for _ in range(5):
        _stamp(client)

    barrier = threading.Barrier(2)

    def writer():
        barrier.wait()
        client.post("/api/写戳", json={"device_id": 1, "payload": "并发"})

    def roller():
        barrier.wait()
        _rb(client, t["id"])

    th = [threading.Thread(target=writer), threading.Thread(target=roller)]
    for x in th:
        x.start()
    for x in th:
        x.join()

    side = client.get(f"/api/校时单/{t['id']}/绑戳旁读").json()
    assert side["绑戳条数"] == 0
    align = client.get("/api/对读").json()
    assert align["在途绑戳条数"] == 0
    leftover = [s for s in align["写戳"] if s["state"] == "有效" and s["ticket_id"] == t["id"]]
    assert leftover == []
    # 回滚做成则单态=已回滚；无论哪种次序，完成回执都不得挂在在途单上
    status = _true_ticket(client, t["id"])["status"]
    assert status == "已回滚"
