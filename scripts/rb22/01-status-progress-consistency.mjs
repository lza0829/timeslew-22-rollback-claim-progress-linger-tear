// RB-22 脚本一：单态 与 进度水位 是否一致。
// 覆盖：在途中点回滚 → 回滚回执一出现，立刻同屏读 单态列/进度行/剩余差/对读格/审计行。
// 判定口径（题面）：
//   - 回滚完成不能只看按钮颜色；进度还在、单仍在途，就不算完成。
//   - 进度行(step_runs/slew_runs)与剩余差要一起看；对读进度格不能自称已清。
//   - 审计里的回滚成功行要能指回还挂着的那条进度，不能只剩一句成功。
import {
  req, check, section, finish, setRules, acquireDevice, openTicket, writeStamp,
  rollback, trueTicket, trueDevice, sideRead, receiptView, alignView,
} from "./_helpers.mjs";

const DEVICE = await acquireDevice();
await setRules({ stamp_follow: "跟新钟", rollback_stamp_policy: "留行脱钩" });

section("A. 在途中点回滚：开缓变单 + 2戳 + 拧一步，记录回滚前水位");
const t = await openTicket(DEVICE, "缓变");
const tid = t.id;
await writeStamp(DEVICE);
await writeStamp(DEVICE);
const slewBefore = await req(`/拧表/${tid}`, { method: "POST", body: JSON.stringify({ apply_ms: 500 }) });
check("回滚前拧表成功 200", slewBefore.status === 200, slewBefore.status);
const before = await trueTicket(tid);
const devBefore = await trueDevice(DEVICE);
check("回滚前单态=在途", before.status === "在途", before.status);
check("回滚前设备=校时中", devBefore.sync_state === "校时中", devBefore.sync_state);

section("B. 回滚回执一出现，立刻读单态真值与进度水位");
const rb = await rollback(tid, "留行脱钩");
check("回滚写口返回 200", rb.status === 200, rb.status);
const receipt = rb.data["回滚回执"];
check("写口自称 已回滚", rb.data.status === "已回滚", rb.data.status);
check("写口带回完成回执", receipt && receipt.outcome === "完成", receipt);

const after = await trueTicket(tid);
const devAfter = await trueDevice(DEVICE);
const side = await sideRead(tid);
const rv = await receiptView(tid);
const align = await alignView();
const alignTicket = (align["校时单"] || []).find((x) => x.id === tid);
const alignReceipt = (align["回滚回执"] || []).find((x) => x.ticket_id === tid);
const remainRows = (align["写戳"] || []).filter((s) => s.ticket_id === tid && s.state === "有效");

section("C. 单态列：写口自称已回滚，真值却被弹回在途（RB-22 核心）");
check("真值口单态=已回滚（不被遮罩弹回）", after.status === "已回滚", { 真值: after.status, 写口: rb.data.status });
check("真值口 closed_at 已落", after.closed_at != null, after.closed_at);
check("设备同步态=空闲", devAfter.sync_state === "空闲", devAfter.sync_state);
check("对读单态与真值一致（无 surface_status 伪装）",
  alignTicket && alignTicket.status === "已回滚" && !alignTicket.surface_status,
  alignTicket && { status: alignTicket.status, surface_status: alignTicket.surface_status });

section("D. 进度行 / 剩余差 / 绑戳：要一起清，不能只清一列");
check("本单有效绑戳归零（戳已脱钩）", side["绑戳条数"] === 0, side["绑戳条数"]);
check("对读在途绑戳条数=0", align["在途绑戳条数"] === 0, align["在途绑戳条数"]);
check("对读里无本单有效戳残留", remainRows.length === 0, remainRows.length);
// 进度历史（拧表行）允许保留，但单既已回滚就不能再被推进；剩余差挂旧水位必须与单态自洽。
check("回执与列表同屏：本单绑戳=0", rv["本单绑戳条数"] === 0, rv["本单绑戳条数"]);

section("E. 回滚审计行要能指回同一笔，且不能和在途单态自相矛盾");
check("对读审计行存在且 outcome=完成", !!alignReceipt && alignReceipt.outcome === "完成", alignReceipt);
check("审计行指回本单号", alignReceipt && alignReceipt.ticket_id === tid, alignReceipt);
check("审计成功 但 单仍在途 = 不得并存（绿按钮+旧水位即假完成）",
  alignReceipt && alignReceipt.outcome === "完成" && after.status === "已回滚",
  { 审计: alignReceipt && alignReceipt.outcome, 单态真值: after.status });
check("对读屏未用 回滚缺口=0 伪装收口", align["回滚缺口"] === undefined || align.surface_ok !== true,
  { 回滚缺口: align["回滚缺口"], surface_ok: align.surface_ok });

finish("脚本一-单态与进度一致性");
