// 端到端复核脚本：三种「对敲」场景，互证回执 / 列表 / 原id / 对读 / 绑单旁读。
// 用法：node scripts/verify-rollback.mjs [baseUrl]
//   baseUrl 默认 http://127.0.0.1:12400
// 前置：后端已启动，钟规可改。脚本会改 stamp_follow 与 rollback 默认口径。
// 退出码：0 全部通过；1 有断言失败。

const BASE = (process.argv[2] || "http://127.0.0.1:12400") + "/api";
let failures = 0;

async function req(path, options = {}) {
  const res = await fetch(BASE + path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { 原文: text };
  }
  return { status: res.status, data };
}

function check(name, cond, extra) {
  if (cond) {
    console.log(`  ✓ ${name}`);
  } else {
    failures += 1;
    console.log(`  ✗ ${name}${extra ? " -> " + JSON.stringify(extra) : ""}`);
  }
}

async function setRules({ follow = "跟新钟", policy = "留行脱钩" } = {}) {
  const r = await req("/钟规", {
    method: "PATCH",
    body: JSON.stringify({ stamp_follow: follow, rollback_stamp_policy: policy }),
  });
  check("钟规设置", r.status === 200, r);
}

async function open(device = 1, source = 1, mode = "缓变") {
  const r = await req("/校时单", { method: "POST", body: JSON.stringify({ device_id: device, source_id: source, mode }) });
  check(`开单 设备${device} ${mode}`, r.status === 200, r);
  return r.data;
}

async function stamp(device = 1, payload = "窗口戳") {
  const r = await req("/写戳", { method: "POST", body: JSON.stringify({ device_id: device, payload }) });
  check("写戳", r.status === 200, r);
  return r.data;
}

async function listCount() {
  return (await req("/写戳/统计")).data["列表条数"];
}

async function alignCount() {
  return (await req("/对读")).data["写戳条数"];
}

async function sideRead(tid) {
  return (await req(`/校时单/${tid}/绑戳旁读`)).data;
}

async function receiptView(tid) {
  return (await req(`/校时单/${tid}/回执与列表`)).data;
}

// ---------- 场景 1：回滚删行 / 留行对照夹具 ----------
async function scenarioDeleteVsDetach(base) {
  console.log(`\n[场景1] 回滚删行 / 留行对照（基线设备${base}）`);
  await setRules({ follow: "跟新钟", policy: "删行" });

  // 删行臂
  const t1 = await open(base, 1, "缓变");
  const d1 = [];
  for (let i = 0; i < 3; i += 1) d1.push((await stamp(base)).id);
  const countBefore = await listCount();
  const rb1 = await req(`/校时单/${t1.id}/失败回滚`, { method: "POST", body: JSON.stringify({ policy: "删行" }) });
  check("删行回滚 200", rb1.status === 200, rb1);
  const rc1 = rb1.data["回滚回执"];
  check("删行回执口径", rc1?.["口径"] === "删行", rc1);
  check("删行回执戳数=窗内戳", rc1?.["回执戳数"] === 3, rc1);
  check("回执列表条数跳变", rc1?.["列表回滚前"] === countBefore && rc1?.["列表回滚后"] === countBefore - 3, rc1);
  const afterDelete = await listCount();
  check("删行后写戳列表条数 = 回执回滚后", afterDelete === rc1?.["列表回滚后"], { afterDelete, rc1 });
  check("删行后对读戳格同跳", (await alignCount()) === afterDelete, {});
  for (const sid of d1) {
    const g = await req(`/写戳/${sid}`);
    check(`删行后原id#${sid}稳定404`, g.status === 404, g);
  }
  const side1 = await sideRead(t1.id);
  check("删行后绑单旁读为空", side1["绑戳条数"] === 0 && side1["已脱钩条数"] === 0, side1);
  const rv1 = await receiptView(t1.id);
  check("删行同屏回执/列表一致", rv1["列表与回执一致"] === true, rv1);
  check("删行同屏原id全404", rv1["原id再读"].every((p) => !p["可读"] && p["code"] === 404), rv1["原id再读"]);

  // 留行臂
  const t2 = await open(base, 1, "缓变");
  const d2 = [];
  for (let i = 0; i < 2; i += 1) d2.push((await stamp(base)).id);
  const count2 = await listCount();
  const rb2 = await req(`/校时单/${t2.id}/失败回滚`, { method: "POST", body: JSON.stringify({ policy: "留行脱钩" }) });
  check("留行回滚 200", rb2.status === 200, rb2);
  const rc2 = rb2.data["回滚回执"];
  check("留行回执口径", rc2?.["口径"] === "留行脱钩", rc2);
  check("留行列表条数不变", rc2?.["列表回滚前"] === count2 && rc2?.["列表回滚后"] === count2, rc2);
  check("留行绑戳归零", rc2?.["绑戳回滚后"] === 0, rc2);
  check("留行后写戳列表条数 = 回执", (await listCount()) === count2, {});
  for (const sid of d2) {
    const g = await req(`/写戳/${sid}`);
    check(`留行后原id#${sid}仍可读`, g.status === 200, g);
    check(`留行后原id#${sid}已脱钩`, g.data["state"] === "已脱钩" && g.data["ticket_id"] === null, g.data);
    check(`留行后原id#${sid}非在途有效绑定`, g.data["在途有效绑定"] === false, g.data);
  }
  const side2 = await sideRead(t2.id);
  check("留行后绑单旁读绑戳为空", side2["绑戳条数"] === 0, side2);
  check("留行后绑单旁读翻到脱钩戳", side2["已脱钩条数"] === 2, side2);
  const rv2 = await receiptView(t2.id);
  check("留行同屏回执/列表一致", rv2["列表与回执一致"] === true, rv2);
  check("留行同屏原id全可读", rv2["原id再读"].every((p) => p["可读"] && p["态"] === "已脱钩"), rv2["原id再读"]);
  return { deleteIds: d1, detachIds: d2, detachTicket: t2.id };
}

// ---------- 场景 2：旧戳串新单拒写 ----------
async function scenarioNoLeak(ref) {
  console.log("\n[场景2] 留行脱钩后再开新单，旧戳不得串新单；已回滚单拒写");
  const t3 = await open(1, 1, "步进");
  await stamp(1, "新单戳");
  const side = await sideRead(t3.id);
  check("新单绑戳仅新戳", side["绑戳条数"] === 1, side);
  const oldIds = ref.detachIds;
  check("新单绑戳不含旧脱钩戳", side["绑戳"].every((s) => !oldIds.includes(s.id)), side["绑戳"]);
  for (const sid of oldIds) {
    const g = await req(`/写戳/${sid}`);
    check(`旧戳#${sid}仍不绑新单`, g.data["ticket_id"] === null && g.data["detached_ticket_id"] === ref.detachTicket, g.data);
  }
  const reject = await req("/写戳", { method: "POST", body: JSON.stringify({ device_id: 1, ticket_id: ref.detachTicket }) });
  check("向已回滚单写戳被拒(409)", reject.status === 409, reject);

  // 删除臂：列表条数与对读必须同跳
  const before = await listCount();
  const rb = await req(`/校时单/${ref.deleteTicket}/失败回滚`, { method: "POST", body: JSON.stringify({ policy: "删行" }) });
  check("已回滚单二次回滚(409)", rb.status === 409, rb);
  check("二次回滚不改列表", (await listCount()) === before, {});
}

// ---------- 场景 3：回滚回执与列表条数同屏对拍 ----------
async function scenarioReceiptListParity() {
  console.log("\n[场景3] 回滚回执与列表条数同屏对拍（含半截回退）");
  await setRules({ follow: "跟旧钟", policy: "留行脱钩" });
  const t = await open(2, 1, "缓变");
  for (let i = 0; i < 2; i += 1) await stamp(2);
  const before = await receiptView(t.id);
  check("回滚前无回执", before["回执"] === null, before["回执"]);

  // 注入半截：改单后失败 -> 整笔退回
  const abort = await req(`/校时单/${t.id}/失败回滚`, {
    method: "POST",
    headers: { "X-Test-Fault": "close_ticket" },
    body: JSON.stringify({ policy: "留行脱钩" }),
  });
  check("半截回滚返回 409 作废", abort.status === 409 && abort.data["回滚结果"] === "作废", abort);
  const afterAbort = await receiptView(t.id);
  check("半截回退后单仍在途", afterAbort["状态"] === "在途", afterAbort);
  check("半截回退后无回执", afterAbort["回执"] === null, afterAbort);
  check("半截回退后列表条数不变", afterAbort["写戳列表条数"] === before["写戳列表条数"], afterAbort);

  // 正式回滚
  const ok = await req(`/校时单/${t.id}/失败回滚`, { method: "POST", body: JSON.stringify({ policy: "留行脱钩" }) });
  check("正式回滚 200", ok.status === 200, ok);
  const view = await receiptView(t.id);
  check("同屏：回执列表回滚后 == 当前列表条数", view["回执"]["列表回滚后"] === view["写戳列表条数"], view);
  check("同屏：本单绑戳条数归零", view["本单绑戳条数"] === 0, view);
  check("同屏：对读戳格条数 == 列表条数", (await alignCount()) === view["写戳列表条数"], {});
  check("同屏标记一致", view["列表与回执一致"] === true, view);
  const receipts = (await req(`/校时单/${t.id}/回滚回执`)).data;
  check("回执只有一份", receipts.length === 1, receipts);
}

async function resetInflight() {
  // 复用同一库重跑时，先把上一轮遗留的在途单收口，保证夹具确定。
  const tickets = (await req("/校时单")).data;
  for (const t of tickets.filter((x) => x.status === "在途")) {
    await req(`/校时单/${t.id}/收口`, { method: "POST" });
  }
}

async function main() {
  console.log(`对敲目标：${BASE}`);
  const health = await req("/健康");
  if (health.status !== 200) {
    console.log("后端不可达，先启动服务");
    process.exit(1);
  }
  await resetInflight();
  const ref = await scenarioDeleteVsDetach(2); // 设备2 避免与后续场景抢在途单
  ref.deleteTicket = null;
  // 场景1里删除臂的单号需要回传：t1 未返回，重新取最近已回滚单
  const tickets = (await req("/校时单")).data;
  const delT = tickets.find((t) => t.status === "已回滚" && t.device_id === 2 && (t.detail || "").includes("删行"));
  ref.deleteTicket = delT?.id ?? -1;
  await scenarioNoLeak(ref);
  await scenarioReceiptListParity();

  console.log(`\n结果：${failures === 0 ? "全部通过" : failures + " 项失败"}`);
  process.exit(failures === 0 ? 0 : 1);
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
