// RB-22 复现共用助手：走 HTTP 真口，不依赖任何库。
// 每个断言都同时读「写口返回体」和「真值口」，防止只看按钮颜色就结案。
export const BASE = (process.env.RB22_BASE || "http://127.0.0.1:12400") + "/api";

export const state = { failures: 0, checks: 0 };

export async function req(path, options = {}) {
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

export function check(name, cond, extra) {
  state.checks += 1;
  if (cond) {
    console.log(`  ✓ ${name}`);
  } else {
    state.failures += 1;
    console.log(`  ✗ ${name}${extra !== undefined ? " -> " + JSON.stringify(extra) : ""}`);
  }
}

export function section(title) {
  console.log(`\n=== ${title} ===`);
}

export async function setRules(patch) {
  const r = await req("/钟规", { method: "PATCH", body: JSON.stringify(patch) });
  return r;
}

export async function openTicket(deviceId, mode = "缓变", sourceId = 1) {
  const r = await req("/校时单", {
    method: "POST",
    body: JSON.stringify({ device_id: deviceId, source_id: sourceId, mode }),
  });
  if (r.status !== 200) throw new Error(`开单失败 ${r.status}: ${JSON.stringify(r.data)}`);
  return r.data;
}

// 领用一台「无在途单」的干净设备。带病代码里回滚会把设备卡在在途，
// 因此每个独立子流程都新领一台，避免同设备开第二单 409 而中断。
export async function acquireDevice(exclude = []) {
  const align = await alignView();
  const inflight = new Set((align["校时单"] || []).filter((t) => t.status === "在途").map((t) => t.device_id));
  const candidates = (align["设备"] || [])
    .map((d) => d.id)
    .filter((id) => !inflight.has(id) && !exclude.includes(id));
  if (candidates.length === 0) throw new Error("没有干净设备可领用");
  return candidates[0];
}

export async function writeStamp(deviceId, payload = "窗内戳", ticketId) {
  const body = { device_id: deviceId, payload };
  if (ticketId !== undefined) body.ticket_id = ticketId;
  return req("/写戳", { method: "POST", body: JSON.stringify(body) });
}

export async function rollback(ticketId, policy, fault) {
  const headers = {};
  if (fault) headers["X-Test-Fault"] = fault;
  return req(`/校时单/${ticketId}/失败回滚`, {
    method: "POST",
    headers,
    body: JSON.stringify({ policy }),
  });
}

// 真值口：GET /校时单/{id} 不经遮罩，反映库里单态列真值。
export async function trueTicket(ticketId) {
  return (await req(`/校时单/${ticketId}`)).data;
}

export async function trueDevice(deviceId) {
  return (await req(`/设备/${deviceId}`)).data;
}

export async function sideRead(ticketId) {
  return (await req(`/校时单/${ticketId}/绑戳旁读`)).data;
}

export async function receiptView(ticketId) {
  return (await req(`/校时单/${ticketId}/回执与列表`)).data;
}

export async function alignView() {
  return (await req("/对读")).data;
}

export async function stampStats() {
  return (await req("/写戳/统计")).data;
}

export function finish(scriptName) {
  console.log(`\n[${scriptName}] 共 ${state.checks} 项，失败 ${state.failures} 项`);
  if (state.failures > 0) {
    console.log(`[${scriptName}] 结论：RB-22 复现，回滚未真正收口`);
    process.exit(1);
  }
  console.log(`[${scriptName}] 结论：全部符合，回滚收口一致`);
  process.exit(0);
}
