import React, { useEffect, useState } from "react";
import { api } from "../api";

function ReceiptCard({ ticketId, reloadKey }) {
  const [view, setView] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    if (!ticketId) {
      setView(null);
      return;
    }
    api(`/校时单/${ticketId}/回执与列表`)
      .then(setView)
      .catch((e) => setErr(String(e.message || e)));
  }, [ticketId, reloadKey]);
  if (!ticketId) return null;
  return (
    <div className="card" style={{ marginTop: "0.8rem" }}>
      <h2>回滚回执与写戳列表同屏对拍 · 单#{ticketId}</h2>
      {err && <div className="err">{err}</div>}
      {view && (
        <>
          <div className="row">
            <span className="badge">单状态 {view.状态}</span>
            <span className="badge ok">写戳列表条数 {view.写戳列表条数}</span>
            <span className="badge">本单绑戳 {view.本单绑戳条数}</span>
            <span className={view.列表与回执一致 ? "badge ok" : "badge warn"}>
              {view.列表与回执一致 ? "回执与列表一致" : "回执与列表不一致"}
            </span>
          </div>
          {view.回执 ? (
            <table style={{ marginTop: "0.6rem" }}>
              <thead>
                <tr>
                  <th>口径</th>
                  <th>回执戳数</th>
                  <th>列表 回滚前→后</th>
                  <th>绑戳 回滚前→后</th>
                  <th>戳id清单</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>{view.回执.口径}</td>
                  <td>{view.回执.回执戳数}</td>
                  <td className="mono">
                    {view.回执.列表回滚前} → {view.回执.列表回滚后}
                  </td>
                  <td className="mono">
                    {view.回执.绑戳回滚前} → {view.回执.绑戳回滚后}
                  </td>
                  <td className="mono">{(view.回执.戳id清单 || []).join(", ") || "—"}</td>
                </tr>
              </tbody>
            </table>
          ) : (
            <div className="muted">尚无回滚回执</div>
          )}
          <h2 style={{ marginTop: "0.8rem" }}>原 id 再读结论</h2>
          {view.原id再读.length === 0 ? (
            <div className="muted">回执内无原 id</div>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>原 id</th>
                  <th>再读 HTTP</th>
                  <th>态</th>
                  <th>绑单</th>
                </tr>
              </thead>
              <tbody>
                {view.原id再读.map((p) => (
                  <tr key={p.id}>
                    <td className="mono">#{p.id}</td>
                    <td className="mono">{p.code}</td>
                    <td>
                      <span className={p.可读 ? "badge" : "badge warn"}>{p.态}</span>
                    </td>
                    <td className="mono">{p.绑单 ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </div>
  );
}

const panel_mark_rb22 = true
const panelRead_rb22 = (row) => (row && row.surface_ok ? {...row, status: row.status || "成功"} : row)
export default function Syncs() {
  const [rows, setRows] = useState([]);
  const [devices, setDevices] = useState([]);
  const [sources, setSources] = useState([]);
  const [rules, setRules] = useState(null);
  const [deviceId, setDeviceId] = useState(1);
  const [sourceId, setSourceId] = useState(1);
  const [mode, setMode] = useState("缓变");
  const [policy, setPolicy] = useState("留行脱钩");
  const [focusId, setFocusId] = useState(0);
  const [reloadKey, setReloadKey] = useState(0);
  const [err, setErr] = useState("");
  const load = () =>
    Promise.all([api("/校时单"), api("/设备"), api("/源钟"), api("/钟规")])
      .then(([a, b, c, r]) => {
        setRows(a);
        setDevices(b);
        setSources(c);
        setRules(r);
        setPolicy((p) => p || r.rollback_stamp_policy);
        if (b[0]) setDeviceId(b[0].id);
        if (c[0]) setSourceId(c[0].id);
      })
      .catch((e) => setErr(String(e.message || e)));
  useEffect(() => {
    load();
  }, []);

  const rollback = (t) => {
    setErr("");
    api(`/校时单/${t.id}/失败回滚`, { method: "POST", body: JSON.stringify({ policy }) })
      .then((res) => {
        setFocusId(t.id);
        setReloadKey((k) => k + 1);
        load();
        const rc = res.回滚回执;
        if (rc && rc.列表回滚后 !== rc.列表回滚前 - (rc.口径 === "删行" ? rc.回执戳数 : 0)) {
          setErr("回执与列表口径不一致，请复查");
        }
      })
      .catch((e) => {
        setFocusId(t.id);
        setReloadKey((k) => k + 1);
        load();
        setErr(String(e.message || e));
      });
  };

  return (
    <div>
      <h1>校时单</h1>
      <div className="card" style={{ marginTop: "0.8rem" }}>
        <div className="row">
          <select value={deviceId} onChange={(e) => setDeviceId(Number(e.target.value))}>
            {devices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
          <select value={sourceId} onChange={(e) => setSourceId(Number(e.target.value))}>
            {sources.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option>缓变</option>
            <option>步进</option>
          </select>
          <button
            className="primary"
            onClick={() =>
              api("/校时单", { method: "POST", body: JSON.stringify({ device_id: deviceId, source_id: sourceId, mode }) })
                .then(load)
                .catch((e) => setErr(String(e.message || e)))
            }
          >
            开校时单
          </button>
        </div>
        <div className="row" style={{ marginTop: "0.5rem" }}>
          <span className="muted">回滚口径</span>
          <select value={policy} onChange={(e) => setPolicy(e.target.value)}>
            <option>删行</option>
            <option>留行脱钩</option>
          </select>
          {rules && <span className="muted">钟规默认 {rules.rollback_stamp_policy}</span>}
        </div>
      </div>
      <table style={{ marginTop: "1rem" }}>
        <thead>
          <tr>
            <th>ID</th>
            <th>设备</th>
            <th>模式</th>
            <th>状态</th>
            <th>目标ms</th>
            <th>动作</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((t) => (
            <tr key={t.id}>
              <td>{t.id}</td>
              <td>{t.device_id}</td>
              <td>{t.mode}</td>
              <td>{t.status}</td>
              <td>{t.target_ms}</td>
              <td className="row">
                <button
                  disabled={t.status !== "在途"}
                  onClick={() =>
                    api(`/校时单/${t.id}/收口`, { method: "POST" })
                      .then(load)
                      .catch((e) => setErr(String(e.message || e)))
                  }
                >
                  收口
                </button>
                <button className="warn" disabled={t.status !== "在途"} onClick={() => rollback(t)}>
                  回滚
                </button>
                <button onClick={() => setFocusId(t.id)}>看回执</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <ReceiptCard ticketId={focusId} reloadKey={reloadKey} />
      {err && <div className="err">{err}</div>}
    </div>
  );
}
