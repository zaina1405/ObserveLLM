// The Brain tab: a live map of the creature's memories, lighting up the ones
// that were recalled into its latest thought, plus the full decision trace.
//
// This is not the language model's neurons (no API exposes those). It is
// the part of the mind this app builds around the model: what it sensed,
// what it remembered, what it decided, and what the world let it do.

import { api } from "./net.js";

const KIND_COLORS = {
  observation: "#8fd3e0", action: "#9a93ad", thought: "#d6cfe6", reflection: "#b9a3f0",
  discovery: "#f2c14e", knowledge: "#6aa84f", social: "#d97757",
};

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

const key = (m) => `${m.tick}|${m.text}`;

export class BrainView {
  constructor(root) {
    this.root = root;
    this.canvas = root.querySelector("#neurons");
    this.ctx = this.canvas.getContext("2d");
    this.tip = root.querySelector("#neuron-tip");
    this.detail = root.querySelector("#trace");
    this.list = root.querySelector("#trace-list");
    this.visible = false;
    this.creatureId = null;
    this.data = null;
    this.selected = 0;
    this.nodes = [];
    this.pulseStart = 0;
    this.lastTraceTick = null;
    this.canvas.addEventListener("pointermove", (e) => this._hover(e));
    this.canvas.addEventListener("pointerleave", () => { this.tip.hidden = true; });
    setInterval(() => this.refresh(), 2500);
  }

  show(visible, creatureId) {
    this.visible = visible;
    if (creatureId !== undefined) this.creatureId = creatureId;
    if (visible) this.refresh();
  }

  setCreature(id) {
    if (id !== this.creatureId) {
      this.creatureId = id;
      this.selected = 0;
      this.lastTraceTick = null;
      if (this.visible) this.refresh();
    }
  }

  async refresh() {
    if (!this.visible || this.creatureId === null) return;
    try {
      this.data = await api(`/api/creatures/${this.creatureId}/brain?limit=15`);
    } catch {
      return;
    }
    const newest = this.data.traces[0];
    if (newest && newest.tick !== this.lastTraceTick) {
      this.lastTraceTick = newest.tick;
      this.selected = 0;
      this.pulseStart = performance.now();
    }
    this._layout();
    this._renderList();
    this._renderTrace();
  }

  _trace() { return this.data?.traces[this.selected]; }

  _layout() {
    const mem = this.data.memory_map;
    const t = this._trace();
    const recalled = new Set((t?.recalled || []).map(key));
    const beliefs = new Set((t?.beliefs || []).map(key));
    const recent = new Set((t?.recent || []).map(key));
    const n = mem.length;
    this.nodes = mem.map((m, i) => {
      const age = n - 1 - i; // 0 = newest
      const a = age * 2.39996; // golden angle
      const r = 26 + Math.sqrt(age) * 13;
      const k = key(m);
      return {
        m, a, r,
        role: beliefs.has(k) ? "belief" : recalled.has(k) ? "recalled" : recent.has(k) ? "recent" : "idle",
      };
    });
  }

  draw(now) {
    if (!this.visible || !this.data) return;
    const cv = this.canvas;
    const w = (cv.width = cv.clientWidth), h = (cv.height = cv.clientHeight);
    const ctx = this.ctx;
    const cx = w / 2, cy = h / 2;
    const scale = Math.min(w, h) / 2 / (26 + Math.sqrt(Math.max(1, this.nodes.length)) * 13 + 8);
    ctx.fillStyle = "#0e0c14";
    ctx.fillRect(0, 0, w, h);
    const since = (now - this.pulseStart) / 1000;
    for (const nd of this.nodes) {
      nd.x = cx + Math.cos(nd.a) * nd.r * scale;
      nd.y = cy + Math.sin(nd.a) * nd.r * scale;
    }
    // edges: active memories feed the central thought
    for (const nd of this.nodes) {
      if (nd.role === "idle") continue;
      const strong = nd.role !== "recent";
      ctx.strokeStyle = nd.role === "belief" ? "rgba(185,163,240,0.55)" : strong ? "rgba(242,193,78,0.55)" : "rgba(214,207,230,0.15)";
      ctx.lineWidth = strong ? 1.5 : 1;
      ctx.beginPath(); ctx.moveTo(nd.x, nd.y); ctx.lineTo(cx, cy); ctx.stroke();
      if (strong) {
        // signals travel toward the thought: a burst after each new thought, then a slow idle pulse
        const p = since < 1.5 ? since / 1.5 : ((now / 1600 + nd.a) % 1);
        ctx.fillStyle = since < 1.5 ? "#fff3c4" : "rgba(255,243,196,0.5)";
        ctx.fillRect(nd.x + (cx - nd.x) * p - 1.5, nd.y + (cy - nd.y) * p - 1.5, 3, 3);
      }
    }
    // nodes
    for (const nd of this.nodes) {
      const size = 2 + nd.m.importance * 0.6;
      const lit = nd.role !== "idle";
      ctx.globalAlpha = lit ? 1 : 0.38;
      ctx.fillStyle = KIND_COLORS[nd.m.kind] || "#888";
      ctx.fillRect(Math.round(nd.x - size / 2), Math.round(nd.y - size / 2), Math.round(size), Math.round(size));
      if (nd.role === "recalled" || nd.role === "belief") {
        ctx.strokeStyle = "#fff3c4";
        ctx.lineWidth = 1;
        ctx.strokeRect(Math.round(nd.x - size / 2) - 2.5, Math.round(nd.y - size / 2) - 2.5, Math.round(size) + 5, Math.round(size) + 5);
      }
    }
    ctx.globalAlpha = 1;
    // the thought itself
    const glow = since < 1.5 ? 1 - since / 1.5 : 0.25 + 0.15 * Math.sin(now / 400);
    const g = ctx.createRadialGradient(cx, cy, 2, cx, cy, 26);
    g.addColorStop(0, `rgba(217,119,87,${0.6 + glow * 0.4})`);
    g.addColorStop(1, "rgba(217,119,87,0)");
    ctx.fillStyle = g;
    ctx.fillRect(cx - 28, cy - 28, 56, 56);
    ctx.fillStyle = "#d97757";
    ctx.fillRect(cx - 6, cy - 6, 12, 12);
    ctx.strokeStyle = "#000";
    ctx.strokeRect(cx - 6.5, cy - 6.5, 13, 13);
  }

  _hover(e) {
    const r = this.canvas.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    let best = null, bd = 10;
    for (const nd of this.nodes) {
      const d = Math.hypot(nd.x - mx, nd.y - my);
      if (d < bd) { bd = d; best = nd; }
    }
    if (!best) {
      const dc = Math.hypot(this.canvas.clientWidth / 2 - mx, this.canvas.clientHeight / 2 - my);
      if (dc < 12 && this._trace()) {
        this.tip.textContent = `THOUGHT: ${this._trace().thought}`;
      } else { this.tip.hidden = true; return; }
    } else {
      this.tip.textContent = `${best.m.kind.toUpperCase()} \u00B7 importance ${best.m.importance}${best.role !== "idle" ? ` \u00B7 ${best.role}` : ""}\n${best.m.text}`;
    }
    this.tip.hidden = false;
    this.tip.style.left = `${Math.min(mx + 12, this.canvas.clientWidth - 230)}px`;
    this.tip.style.top = `${my + 12}px`;
  }

  _renderList() {
    const frag = document.createDocumentFragment();
    this.data.traces.forEach((t, i) => {
      const b = el("button", `tl ${i === this.selected ? "on" : ""}`, `${t.clock} \u00B7 ${t.reason}`);
      b.addEventListener("click", () => { this.selected = i; this._layout(); this._renderList(); this._renderTrace(); });
      frag.append(b);
    });
    this.list.replaceChildren(frag);
  }

  _renderTrace() {
    const t = this._trace();
    const root = this.detail;
    if (!t) {
      root.replaceChildren(el("p", "muted", "No thoughts recorded yet. It thinks when something changes."));
      return;
    }
    root.replaceChildren();
    const step = (n, title, body) => {
      const s = el("div", "step");
      s.append(el("div", "sn", n), el("div", "st", title));
      const b = el("div", "sb");
      if (typeof body === "string") b.textContent = body; else b.append(body);
      s.append(b);
      root.append(s);
    };
    const meta = el("div", "meta");
    meta.append(
      el("span", `tag ${t.source === "llm" ? "llm" : "inst"}`, t.source === "llm" ? (t.model || "llm") : t.source.toUpperCase()),
      el("span", "tag", `D${t.day} ${t.clock}`),
      el("span", "tag", `\u2665 ${t.body.heart_rate}`),
    );
    if (t.source === "llm") meta.append(el("span", "tag", `${t.latency_ms} ms`), el("span", "tag", `${t.tokens_in}\u2192${t.tokens_out} tok`));
    root.append(meta);

    step("1", "TRIGGER", t.reason);
    const senses = el("details");
    senses.append(el("summary", "", "what it sensed (the exact prompt it read)"), el("pre", "", t.perception));
    step("2", "SENSES", senses);
    const rec = el("div");
    const lines = [...t.beliefs.map((m) => ["belief", m]), ...t.recalled.map((m) => ["recalled", m])];
    if (!lines.length) rec.append(el("span", "muted", "nothing older came to mind"));
    for (const [role, m] of lines) {
      const row = el("div", `mrow ${role}`);
      const dot = el("span", "dot");
      dot.style.background = KIND_COLORS[m.kind] || "#888";
      row.append(dot, el("span", "", m.text));
      rec.append(row);
    }
    step("3", "MEMORY", rec);
    const th = el("div");
    th.append(el("q", "", t.thought), el("div", "muted", `mood: ${t.mood}${t.remember ? ` \u00B7 note to self: ${t.remember}` : ""}`));
    step("4", "THOUGHT", th);
    const plan = el("div");
    const fmt = (p) => [p.action, p.target, (p.items || []).join("+"), p.text ? `"${p.text}"` : "", p.x !== undefined ? `(${p.x},${p.y})` : ""].filter(Boolean).join(" ");
    t.accepted.forEach((p, i) => plan.append(el("div", "pstep", `${i + 1}. ${fmt(p)}`)));
    if (t.rejected_steps) plan.append(el("div", "rej", `${t.rejected_steps} proposed step(s) rejected by the world's rules`));
    step("5", "PLAN", plan);
  }
}
