import React, { useEffect, useState } from "react";
import { api } from "../api";

function StampDetail({ stampId }) {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    if (!stampId) return;
    setData(null);
    setErr("");
    api(`/写戳/${stampId}`)
      .then(setData)
      .catch((e) => setErr(String(e.message || e)));
  }, [stampId]);
  if (!stampId) return null;
  return (
    <div className="card" style={{ marginTop: "0.8rem" }}>
      <h2>写戳详情 #{stampId}</h2>
      {err && <div className="err">{err}</div>}
      {data && (
        <>
          <div className="row">
            <span className={data.state === "已脱钩" ? "badge warn" : "badge ok"}>态 {data.state}</span>
            <span className="badge">{data.在途有效绑定 ? "在途有效绑定" : "非在途有效绑定"}</span>
          </div>
          <div className="mono">设备 {data.device_id} · 戳 {data.stamp_ms}ms · 跟随 {data.follow}</div>
          <div className="mono">
            绑单 {data.ticket_id ?? "无"}
            {data.绑单 ? `（${data.绑单.status}）` : ""}
            {data.detached_ticket_id ? ` · 原绑单#${data.detached_ticket_id}` : ""}
          </div>
          {data.detach_reason && <div className="muted">{data.detach_reason}</div>}
        </>
      )}
    </div>
  );
}

export default function Stamps() {
  const [rows, setRows] = useState([]);
  const [devices, setDevices] = useState([]);
  const [deviceId, setDeviceId] = useState(1);
  const [detailId, setDetailId] = useState(0);
  const [err, setErr] = useState("");
  const load = () =>
    Promise.all([api("/写戳"), api("/设备")])
      .then(([a, b]) => {
        setRows(a);
        setDevices(b);
        if (b[0]) setDeviceId(b[0].id);
      })
      .catch((e) => setErr(String(e.message || e)));
  useEffect(() => {
    load();
  }, []);
  return (
    <div>
      <h1>在途写戳</h1>
      <p className="muted">
        校时窗内业务写时间戳：跟旧钟还是跟新钟，看钟规。失败回滚后，戳行按口径要么删、要么留行脱钩。
      </p>
      <div className="row" style={{ marginTop: "0.8rem" }}>
        <select value={deviceId} onChange={(e) => setDeviceId(Number(e.target.value))}>
          {devices.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name}
            </option>
          ))}
        </select>
        <button
          className="primary"
          onClick={() =>
            api("/写戳", { method: "POST", body: JSON.stringify({ device_id: deviceId, payload: "现场事件" }) })
              .then(load)
              .catch((e) => setErr(String(e.message || e)))
          }
        >
          写下一条戳
        </button>
        <button onClick={load}>刷新列表</button>
        <span className="badge">列表条数 {rows.length}</span>
      </div>
      <table style={{ marginTop: "1rem" }}>
        <thead>
          <tr>
            <th>ID</th>
            <th>设备</th>
            <th>戳ms</th>
            <th>跟随</th>
            <th>单</th>
            <th>态</th>
            <th>动作</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{r.id}</td>
              <td>{r.device_id}</td>
              <td>{r.stamp_ms}</td>
              <td>{r.follow}</td>
              <td>{r.ticket_id || "-"}</td>
              <td>
                <span className={r.state === "已脱钩" ? "badge warn" : "badge ok"}>{r.state}</span>
              </td>
              <td>
                <button onClick={() => setDetailId(r.id)}>按原id读</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <StampDetail stampId={detailId} />
      {err && <div className="err">{err}</div>}
    </div>
  );
}
