// RB-22 脚本四（独立场面）：没有在途单时点回滚 —— 空闲误点。
// 题面：没有在途单时去点回滚，不能冒充这题的结论。
// 期望：不存在单 404；已收口/已回滚单 409；任何被拒动作都不得写回执、不得改单态/设备态。
import {
  req, check, section, finish, acquireDevice, openTicket, writeStamp, rollback,
  trueTicket, trueDevice,
} from "./_helpers.mjs";

section("A. 回滚一个不存在的单号 -> 404，无任何副作用");
const ghost = await rollback(999999, "留行脱钩");
check("不存在单回滚 -> 404", ghost.status === 404, { http: ghost.status, body: ghost.data });

section("B. 设备空闲、无在途单：开单后立即收口，再回滚 -> 必须 409");
const devB = await acquireDevice();
const t = await openTicket(devB, "缓变");
const tid = t.id;
await writeStamp(devB);
const close = await req(`/校时单/${tid}/收口`, { method: "POST" });
check("收口 200", close.status === 200, close.status);
const devIdle = await trueDevice(devB);
check("收口后设备空闲", devIdle.sync_state === "空闲", devIdle.sync_state);

const rb = await rollback(tid, "留行脱钩");
check("空闲（已收口）单回滚 -> 409", rb.status === 409, { http: rb.status, body: rb.data });

section("C. 被拒回滚不得留下任何痕迹");
const tk = await trueTicket(tid);
check("单态仍是已收口（没被改成在途/已回滚）", tk.status === "已收口", tk.status);
const receipts = await req(`/校时单/${tid}/回滚回执`);
check("无回执产生", Array.isArray(receipts.data) && receipts.data.length === 0, receipts.data);
const dev = await trueDevice(devB);
check("设备仍空闲", dev.sync_state === "空闲", dev.sync_state);

section("D. 已回滚单再次回滚 -> 409（二次回滚不重复记账）");
const devD = await acquireDevice([devB]);
const t2 = await openTicket(devD, "缓变");
await writeStamp(devD);
const rb1 = await rollback(t2.id, "留行脱钩");
check("首次回滚 200", rb1.status === 200, rb1.status);
const rb2 = await rollback(t2.id, "留行脱钩");
check("二次回滚 409", rb2.status === 409, { http: rb2.status, body: rb2.data });
const rcpts = await req(`/校时单/${t2.id}/回滚回执`);
check("回执仍只有一份", Array.isArray(rcpts.data) && rcpts.data.length === 1, rcpts.data);

finish("脚本四-空闲误点回滚");
