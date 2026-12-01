// RB-22 脚本三：回滚写口 与 写戳旁路 交错 / 半截失败。
// 覆盖：
//   - 半截注入故障：首事务整笔回滚，单仍在途、戳仍有效绑定、无新回执（回到点回滚之前）。
//   - 回滚与写戳并发对撞：已回滚单不得保留任何有效绑戳；若回滚没做成，进度必须回到回滚前，
//     且对读进度格不能自称已经清掉。
//   - 未清项未结时，回滚标记（完成回执）不能被读成已经滚回去。
import {
  req, check, section, finish, setRules, acquireDevice, openTicket, writeStamp,
  rollback, trueTicket, sideRead, receiptView, alignView, stampStats,
} from "./_helpers.mjs";

const DEVICE = await acquireDevice();
await setRules({ stamp_follow: "跟新钟", rollback_stamp_policy: "留行脱钩" });

section("A. 半截失败：注入 close_ticket 故障，整笔回到回滚前");
const t = await openTicket(DEVICE, "缓变");
const tid = t.id;
await writeStamp(DEVICE);
await writeStamp(DEVICE);
const beforeSide = await sideRead(tid);
const beforeStats = await stampStats();
check("回滚前本单绑戳=2", beforeSide["绑戳条数"] === 2, beforeSide["绑戳条数"]);

const abort = await rollback(tid, "留行脱钩", "close_ticket");
check("半截回滚 409 作废", abort.status === 409 && abort.data["回滚结果"] === "作废", abort);

const afterAbortTicket = await trueTicket(tid);
const afterAbortSide = await sideRead(tid);
const afterAbortStats = await stampStats();
const afterAbortRv = await receiptView(tid);
check("半截后单仍在途", afterAbortTicket.status === "在途", afterAbortTicket.status);
check("半截后戳仍有效绑定（回到回滚前）", afterAbortSide["绑戳条数"] === 2, afterAbortSide["绑戳条数"]);
check("半截后写戳列表条数不变", afterAbortStats["列表条数"] === beforeStats["列表条数"],
  { 前: beforeStats["列表条数"], 后: afterAbortStats["列表条数"] });
check("半截后无回执", afterAbortRv["回执"] == null, afterAbortRv["回执"]);

section("B. 回滚与写戳并发对撞");
const preSide = await sideRead(tid);
const preBound = preSide["绑戳条数"];
const preList = (await stampStats())["列表条数"];

const results = await Promise.allSettled([
  rollback(tid, "留行脱钩"),
  writeStamp(DEVICE, "并发撞"),
]);
const rbRes = results[0].status === "fulfilled" ? results[0].value : { status: 599, data: { 原文: String(results[0].reason) } };
const stRes = results[1].status === "fulfilled" ? results[1].value : { status: 599, data: { 原文: String(results[1].reason) } };
console.log(`    对撞返回：回滚 HTTP ${rbRes.status} / 写戳 HTTP ${stRes.status}`);

const endTicket = await trueTicket(tid);
const endSide = await sideRead(tid);
const endRv = await receiptView(tid);
const endAlign = await alignView();
const endList = (await stampStats())["列表条数"];

if (rbRes.status === 200) {
  // 回滚做成了：单必须真已回滚，且不允许任何有效绑戳残留，写戳旁路不得挂到已回滚单。
  section("B1. 回滚胜出分支");
  check("真值单态=已回滚", endTicket.status === "已回滚", endTicket.status);
  check("本单有效绑戳=0", endSide["绑戳条数"] === 0, endSide["绑戳条数"]);
  check("对读在途绑戳=0", endAlign["在途绑戳条数"] === 0, endAlign["在途绑戳条数"]);
  if (stRes.status === 200) {
    // 写戳返回体是它自己事务提交时的时点视图，可能早于回滚提交；
    // 验收必须看「回滚之后」的新鲜再读，而不是过时返回体。
    const fresh = await req(`/写戳/${stRes.data.id}`);
    check("并发戳回滚后新鲜再读未绑在途单",
      fresh.status === 404 || fresh.data.ticket_id == null || fresh.data["在途有效绑定"] === false,
      { http: fresh.status, state: fresh.data && fresh.data.state, ticket_id: fresh.data && fresh.data.ticket_id });
  } else {
    check("并发写戳被拒 409", stRes.status === 409, stRes.status);
  }
  check("无任何 state=有效 且 ticket_id=本单 的持久戳",
    (endAlign["写戳"] || []).every((s) => !(s.state === "有效" && s.ticket_id === tid)),
    (endAlign["写戳"] || []).filter((s) => s.state === "有效" && s.ticket_id === tid));
  check("完成回执与已回滚单态一致", endRv["回执"] && endRv["回执"].outcome === "完成" && endTicket.status === "已回滚",
    { 回执: endRv["回执"] && endRv["回执"].outcome, 单态: endTicket.status });
} else {
  // 回滚没做成（被写戳插进来 / UNIQUE 冲突 500）：必须整笔回到回滚前，且不得留下完成标记冒充收口。
  section("B2. 回滚未做成分支：回到回滚前，且不得假标记");
  check("回滚失败不得返回 2xx", rbRes.status >= 400, rbRes.status);
  check("失败回滚不留完成回执", endRv["回执"] == null, endRv["回执"]);
  check("单态回到/留在在途（与未完成回滚自洽）", endTicket.status === "在途", endTicket.status);
  check("进度回到回滚前：绑戳数不丢失", endSide["绑戳条数"] >= preBound,
    { 回滚前: preBound, 现在: endSide["绑戳条数"] });
  check("写戳列表条数不丢不重（回滚前 + 至多一条并发戳）",
    endList === preList || endList === preList + 1, { 回滚前: preList, 现在: endList });
  // 未清项还在时，对读进度格不能自称已清。
  const dirty = endSide["绑戳条数"] > 0;
  check("未清项未结时对读格不自称已清（在途绑戳>0 即不得显示缺口0/已收口）",
    !(dirty && endAlign.surface_ok === true && (endAlign["回滚缺口"] === 0)),
    { 绑戳: endSide["绑戳条数"], surface_ok: endAlign.surface_ok, 回滚缺口: endAlign["回滚缺口"] });
}

finish("脚本三-回滚写戳交错与半截");
