// RB-22 脚本二：回滚「完成」后仍能再拧一步 / 有人改了单态后回滚标记会不会又挂上。
// 覆盖：
//   - 已回滚单必须 409 拒绝再拧（缓变）、再拨（步进）。
//   - 已收口（非在途）单点回滚必须 409，不得产生「完成」回执（遮罩层会架空这道护栏）。
//   - 回滚标记（回执 outcome=完成）只能挂在真正 已回滚 的单上；单态被改回在途后，标记不能被读成已滚回去。
import {
  req, check, section, finish, setRules, acquireDevice, openTicket, writeStamp,
  rollback, trueTicket, sideRead, receiptView,
} from "./_helpers.mjs";

await setRules({ stamp_follow: "跟新钟", rollback_stamp_policy: "留行脱钩" });

section("A. 缓变单回滚后，再拧必须 409");
const devA = await acquireDevice();
const t = await openTicket(devA, "缓变");
const tid = t.id;
await writeStamp(devA);
await writeStamp(devA);
await req(`/拧表/${tid}`, { method: "POST", body: JSON.stringify({ apply_ms: 500 }) });
const rb = await rollback(tid, "留行脱钩");
check("回滚写口 200", rb.status === 200, rb.status);

const againSlew = await req(`/拧表/${tid}`, { method: "POST", body: JSON.stringify({ apply_ms: 500 }) });
check("已回滚单再拧 -> 409", againSlew.status === 409, { http: againSlew.status, body: againSlew.data });
const againRb = await rollback(tid, "留行脱钩");
check("已回滚单二次回滚 -> 409", againRb.status === 409, againRb.status);

const after = await trueTicket(tid);
const receipts = await req(`/校时单/${tid}/回滚回执`);
check("真值单态=已回滚", after.status === "已回滚", after.status);
check("回执仅一份（不重复记账）", Array.isArray(receipts.data) && receipts.data.length === 1, receipts.data);

section("B. 步进单回滚后，再拨必须 409，拨表历史保留");
const devB = await acquireDevice([devA]);
const t2 = await openTicket(devB, "步进");
const tid2 = t2.id;
await writeStamp(devB);
const step = await req(`/拨表/${tid2}`, { method: "POST" });
check("步进执行 200", step.status === 200, step.status);
const rb2 = await rollback(tid2, "删行");
check("步进单回滚 200", rb2.status === 200, rb2.status);
const againStep = await req(`/拨表/${tid2}`, { method: "POST" });
check("已回滚单再拨 -> 409", againStep.status === 409, { http: againStep.status, body: againStep.data });

section("C. 已收口（非在途）单点回滚必须 409，不得写完成回执（空闲/假完成护栏）");
const devC = await acquireDevice([devA, devB]);
const t3 = await openTicket(devC, "缓变");
const tid3 = t3.id;
await writeStamp(devC);
const close = await req(`/校时单/${tid3}/收口`, { method: "POST" });
check("收口 200", close.status === 200, close.status);
const closedView = await receiptView(tid3);
check("收口后无回滚回执", closedView["回执"] == null, closedView["回执"]);
const rbClosed = await rollback(tid3, "留行脱钩");
check("对已收口单回滚 -> 409（不是 200 假完成）", rbClosed.status === 409, { http: rbClosed.status, body: rbClosed.data });
const afterClosed = await trueTicket(tid3);
check("已收口单态不被回滚动作改成在途/已回滚", afterClosed.status === "已收口", afterClosed.status);
const closedReceipts = await req(`/校时单/${tid3}/回滚回执`);
check("被拒回滚不产生任何回执", Array.isArray(closedReceipts.data) && closedReceipts.data.length === 0, closedReceipts.data);

section("D. 回滚标记与单态互斥校验：完成回执不得挂在在途单上");
for (const [label, id] of [["缓变单", tid], ["步进单", tid2]]) {
  const tk = await trueTicket(id);
  const rv = await receiptView(id);
  const hasDone = rv["回执"] && rv["回执"].outcome === "完成";
  check(`${label}#${id}: 完成回执 与 在途态 不并存`,
    hasDone === true && tk.status === "已回滚",
    { 单态: tk.status, 回执: hasDone ? "完成" : null });
  const side = await sideRead(id);
  check(`${label}#${id}: 旁读单状态与单态列一致`, side["单状态"] === tk.status, { 旁读: side["单状态"], 单态列: tk.status });
}

finish("脚本二-完成后再拧与单态护栏");
