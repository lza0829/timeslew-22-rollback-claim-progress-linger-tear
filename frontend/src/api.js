export async function api(path, options = {}) {
  // headers 放在 ...options 之后，避免调用方传的 headers 被整个覆盖掉。
  const res = await fetch(`/api${path}`, {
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
  if (!res.ok) {
    const msg = (data && (data.detail || data.消息)) || text || res.statusText;
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return data;
}

