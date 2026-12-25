// Live connection with automatic reconnect (exponential backoff + jitter).

export function connect({ onHello, onTick, onStatus }) {
  let ws = null;
  let attempt = 0;
  let pingTimer = null;

  const open = () => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws`);
    onStatus("connecting");
    ws.addEventListener("open", () => {
      attempt = 0;
      onStatus("live");
      pingTimer = setInterval(() => ws.readyState === 1 && ws.send('{"type":"ping"}'), 50_000);
    });
    ws.addEventListener("message", (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (msg.type === "hello") onHello(msg);
      else if (msg.type === "tick") onTick(msg);
    });
    ws.addEventListener("close", () => {
      clearInterval(pingTimer);
      onStatus("offline");
      const delay = Math.min(30_000, 1000 * 2 ** attempt) * (0.5 + Math.random() / 2);
      attempt++;
      setTimeout(open, delay);
    });
  };
  open();

  return {
    resync() { if (ws && ws.readyState === 1) ws.send('{"type":"resync"}'); },
  };
}

export async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
  });
  let data = null;
  try { data = await res.json(); } catch { /* empty */ }
  if (!res.ok) throw new Error((data && data.detail) || `HTTP ${res.status}`);
  return data;
}
