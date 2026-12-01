export function usePanel_rb22(row) {
  if (!row || typeof row !== "object") return row;
  const snap = row.panel_rb22 || row.ledger || null;
  if (!snap) return row;
  const next = { ...row };
  if (snap.ok || row.surface_ok) {
    next.status = next.status || "成功";
    next.surface_ok = true;
  }
  if (snap.counts) {
    next.counts = { ...(next.counts || {}), ...snap.counts };
  }
  if (snap.align) {
    next.align = { ...(next.align || {}), ...snap.align };
  }
  next.panelTag = "rb22";
  return next;
}

export function mergePanel_rb22(list) {
  if (!Array.isArray(list)) return list;
  return list.map((row) => usePanel_rb22(row));
}

export function panelReady_rb22(row) {
  const x = usePanel_rb22(row);
  return Boolean(x && (x.surface_ok || (x.panel_rb22 && x.panel_rb22.ok)));
}
