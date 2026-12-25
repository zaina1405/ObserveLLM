// 2.5D renderer: isometric pixel tiles with height, depth-sorted sprites,
// day/night lighting, firelight, fog over land the creature has not seen
// yet, and the Eye. Everything is drawn at low
// resolution and scaled up with nearest-neighbour for the chunky retro look.

import { sprite, drawCreature } from "./sprites.js";

const TW = 16, TH = 8; // tile diamond size in pixels
const ELEV = { w: 0, s: 2, g: 3, f: 3, d: 3, r: 7 };
const TOP = {
  w: ["#2f6fa8", "#3a7fbb"], s: ["#d8c27a", "#cdb56b"], g: ["#6aa84f", "#5f9a46"],
  f: ["#3f7a37", "#366c30"], d: ["#9a7b55", "#8d6f4b"], r: ["#8b8f96", "#7d8188"],
};
const SIDE = {
  w: ["#1f4f7d", "#265d8f"], s: ["#a8924f", "#b9a35c"], g: ["#5a4a33", "#6b5940"],
  f: ["#4a3d2a", "#5a4a33"], d: ["#6a5236", "#7a6142"], r: ["#5d626b", "#6d727b"],
};

function hash(x, y) {
  let h = (x * 374761393 + y * 668265263) | 0;
  h = (h ^ (h >>> 13)) * 1274126177;
  return ((h ^ (h >>> 16)) >>> 0) / 4294967295;
}

export class Renderer {
  constructor(canvas, overlay) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.overlay = overlay;
    this.buf = document.createElement("canvas");
    this.bctx = this.buf.getContext("2d");
    this.dark = document.createElement("canvas");
    this.dctx = this.dark.getContext("2d");
    this.zoom = 3;
    this.cam = { x: 0, y: 0 };
    this.follow = true;
    this.selected = null;
    this.world = null;
    this.objects = new Map();
    this.state = null;
    this.anim = new Map(); // creature id -> {fx, fy, tx, ty, t0, facing}
    this.frame = 0;
    this.bubbles = new Map();
    this.tickMs = 1000;
    this.fogBits = null; // what the current creature has seen; null = no fog
    this.showFog = true;
    this.fogDirty = false;
    this.fogBakedAt = 0;
    this._bindInput();
  }

  setWorld(world, objects) {
    this.world = world;
    this.objects = new Map(objects.map((o) => [o.id, o]));
    this._bakeTerrain();
    this.fogDirty = true;
  }

  // ----------------------------------------------------------------- fog
  setFog(fog) {
    if (!fog || !this.world) { this.fogBits = null; this.fog = null; return; }
    const raw = atob(fog.bits);
    const bits = new Uint8Array(Math.ceil((this.world.width * this.world.height) / 8));
    for (let i = 0; i < Math.min(raw.length, bits.length); i++) bits[i] = raw.charCodeAt(i);
    this.fogBits = bits;
    this.fogCid = fog.cid;
    this.fogDirty = true;
  }

  reveal(r) {
    if (!this.fogBits || r.cid !== this.fogCid) return;
    for (const i of r.idx) this.fogBits[i >> 3] |= 1 << (i & 7);
    this.fogDirty = true;
  }

  seen(x, y) {
    if (!this.fogBits || !this.showFog) return true;
    if (x >= (this.world.shore_x ?? this.world.width)) return true;
    const i = y * this.world.width + x;
    return !!(this.fogBits[i >> 3] & (1 << (i & 7)));
  }

  _bakeFog() {
    const { width: W, height: H, tiles } = this.world;
    const shore = this.world.shore_x ?? W;
    const cv = this.fog || document.createElement("canvas");
    cv.width = this.terrain.width;
    cv.height = this.terrain.height;
    const ctx = cv.getContext("2d");
    ctx.clearRect(0, 0, cv.width, cv.height);
    const col = "#17141f";
    for (let s = 0; s < W + H - 1; s++) {
      for (let y = 0; y < H; y++) {
        const x = s - y;
        if (x < 0 || x >= shore || this.seen(x, y)) continue;
        const e = ELEV[tiles[y][x]] ?? 3;
        const p = this.iso(x, y, 0);
        for (let k = 0; k <= e + 3; k += 2) this._diamond(ctx, p.x, p.y + 3 - k, col, col);
        this._diamond(ctx, p.x, p.y - e, col, col);
      }
    }
    this.fog = cv;
    this.fogDirty = false;
  }

  applyObjects(diff) {
    for (const o of diff.upsert || []) this.objects.set(o.id, o);
    for (const id of diff.remove || []) this.objects.delete(id);
  }

  setState(state) {
    const now = performance.now();
    for (const c of state.creatures) {
      const a = this.anim.get(c.id);
      if (!a) {
        this.anim.set(c.id, { fx: c.x, fy: c.y, tx: c.x, ty: c.y, t0: now, facing: 1 });
      } else if (a.tx !== c.x || a.ty !== c.y) {
        const p = this._lerp(a, now);
        const dx = (c.x - c.y) - (a.tx - a.ty);
        this.anim.set(c.id, { fx: p.x, fy: p.y, tx: c.x, ty: c.y, t0: now, facing: dx === 0 ? a.facing : Math.sign(dx) });
      }
    }
    const alive = new Set(state.creatures.map((c) => c.id));
    for (const id of [...this.anim.keys()]) if (!alive.has(id)) this.anim.delete(id);
    if (this.selected === null || !alive.has(this.selected)) {
      const main = state.creatures.find((c) => !c.is_friend) || state.creatures[0];
      this.selected = main ? main.id : null;
    }
    this.state = state;
  }

  // ---------------------------------------------------------------- math
  iso(x, y, elev = 0) {
    return { x: (x - y) * (TW / 2) + this.originX, y: (x + y) * (TH / 2) - elev + this.originY };
  }

  elevAt(x, y) {
    if (!this.world) return 0;
    const t = this.world.tiles[Math.max(0, Math.min(this.world.height - 1, Math.round(y)))]?.[Math.max(0, Math.min(this.world.width - 1, Math.round(x)))];
    return ELEV[t] ?? 3;
  }

  _lerp(a, now) {
    const k = Math.min(1, (now - a.t0) / this.tickMs);
    return { x: a.fx + (a.tx - a.fx) * k, y: a.fy + (a.ty - a.fy) * k };
  }

  // -------------------------------------------------------------- terrain
  _bakeTerrain() {
    const { width: W, height: H, tiles } = this.world;
    const pw = (W + H) * (TW / 2) + TW * 2;
    const ph = (W + H) * (TH / 2) + 40;
    this.originX = H * (TW / 2) + TW;
    this.originY = 24;
    const cv = document.createElement("canvas");
    cv.width = pw;
    cv.height = ph;
    const ctx = cv.getContext("2d");
    for (let s = 0; s < W + H - 1; s++) {
      for (let y = 0; y < H; y++) {
        const x = s - y;
        if (x < 0 || x >= W) continue;
        const t = tiles[y][x];
        const e = ELEV[t] ?? 3;
        const p = this.iso(x, y, 0);
        // side walls, from the ground up
        for (let k = 0; k <= e + 3; k++) this._diamond(ctx, p.x, p.y + 3 - k, SIDE[t][0], SIDE[t][1]);
        const v = hash(x, y);
        const top = TOP[t][v > 0.5 ? 1 : 0];
        this._diamond(ctx, p.x, p.y - e, top, top);
        // speckles for texture
        ctx.fillStyle = "rgba(255,255,255,0.08)";
        if (v > 0.3) ctx.fillRect(Math.round(p.x - 3 + v * 6), Math.round(p.y - e + 3), 1, 1);
        ctx.fillStyle = "rgba(0,0,0,0.10)";
        if (v < 0.7) ctx.fillRect(Math.round(p.x + 2 - v * 6), Math.round(p.y - e + 5), 1, 1);
        if (t === "g" && v > 0.75) { ctx.fillStyle = "#86c066"; ctx.fillRect(Math.round(p.x - 1), Math.round(p.y - e + 2), 1, 2); }
      }
    }
    this.terrain = cv;
    const c = this.iso(W / 2, H / 2);
    this.cam = { x: c.x, y: c.y };
  }

  _diamond(ctx, cx, top, left, right) {
    for (let i = 0; i < TH; i++) {
      const half = i < TH / 2 ? (i + 1) * 2 : (TH - i) * 2;
      ctx.fillStyle = left;
      ctx.fillRect(Math.round(cx - half), Math.round(top + i), half, 1);
      ctx.fillStyle = right;
      ctx.fillRect(Math.round(cx), Math.round(top + i), half, 1);
    }
  }

  // ---------------------------------------------------------------- input
  _bindInput() {
    let drag = null;
    this.canvas.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, y: e.clientY, cx: this.cam.x, cy: this.cam.y, moved: false }; });
    window.addEventListener("pointerup", (e) => {
      if (drag && !drag.moved) this._pick(e);
      drag = null;
    });
    window.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const dx = (e.clientX - drag.x) / this.zoom, dy = (e.clientY - drag.y) / this.zoom;
      if (Math.abs(dx) + Math.abs(dy) > 2) { drag.moved = true; this.follow = false; }
      this.cam.x = drag.cx - dx;
      this.cam.y = drag.cy - dy;
    });
    this.canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      this.setZoom(this.zoom + (e.deltaY < 0 ? 1 : -1));
    }, { passive: false });
  }

  setZoom(z) { this.zoom = Math.max(2, Math.min(6, z)); }

  _pick(e) {
    if (!this.state) return;
    const r = this.canvas.getBoundingClientRect();
    const mx = (e.clientX - r.left) / this.zoom, my = (e.clientY - r.top) / this.zoom;
    let best = null, bd = 14;
    for (const c of this.state.creatures) {
      const p = this._screenOf(c.id);
      if (!p) continue;
      const d = Math.hypot(p.x - mx, p.y - 6 - my);
      if (d < bd) { bd = d; best = c; }
    }
    if (best) { this.selected = best.id; this.follow = true; this.onSelect?.(best.id); }
  }

  _screenOf(id) {
    const a = this.anim.get(id);
    if (!a) return null;
    const p = this._lerp(a, performance.now());
    const w = this.iso(p.x, p.y, this.elevAt(p.x, p.y));
    return { x: w.x - this.view.x, y: w.y + TH / 2 - this.view.y };
  }

  // ---------------------------------------------------------------- draw
  draw(now) {
    if (!this.world || !this.state) return;
    this.frame = Math.floor(now / 160);
    const cw = this.canvas.clientWidth, ch = this.canvas.clientHeight;
    if (this.canvas.width !== cw || this.canvas.height !== ch) { this.canvas.width = cw; this.canvas.height = ch; }
    const bw = Math.ceil(cw / this.zoom), bh = Math.ceil(ch / this.zoom);
    if (this.buf.width !== bw || this.buf.height !== bh) {
      this.buf.width = bw; this.buf.height = bh; this.dark.width = bw; this.dark.height = bh;
    }
    if (this.follow && this.selected !== null) {
      const a = this.anim.get(this.selected);
      if (a) {
        const p = this._lerp(a, now);
        const t = this.iso(p.x, p.y);
        this.cam.x += (t.x - this.cam.x) * 0.08;
        this.cam.y += (t.y - this.cam.y) * 0.08;
      }
    }
    this.view = { x: Math.round(this.cam.x - bw / 2), y: Math.round(this.cam.y - bh / 2) };
    const ctx = this.bctx;
    ctx.imageSmoothingEnabled = false;
    ctx.fillStyle = "#14121c";
    ctx.fillRect(0, 0, bw, bh);
    ctx.drawImage(this.terrain, -this.view.x, -this.view.y);
    this._drawWater(ctx, now);
    if (this.fogBits && this.showFog) {
      if (this.fogDirty && now - this.fogBakedAt > 700) { this._bakeFog(); this.fogBakedAt = now; }
      if (this.fog) {
        ctx.globalAlpha = 0.7;
        ctx.drawImage(this.fog, -this.view.x, -this.view.y);
        ctx.globalAlpha = 1;
      }
    }
    this._drawPlots(ctx, now);
    this._drawThings(ctx, now);
    this._drawNight(ctx, bw, bh, now);
    if (this.state.eye) this._drawEye(ctx, bw, bh, now);
    const out = this.ctx;
    out.imageSmoothingEnabled = false;
    out.drawImage(this.buf, 0, 0, bw * this.zoom, bh * this.zoom);
    this._drawBubbles();
  }

  _drawWater(ctx, now) {
    const { width: W, height: H, tiles } = this.world;
    const t = Math.floor(now / 400);
    ctx.fillStyle = "rgba(220,240,255,0.55)";
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      if (tiles[y][x] !== "w") continue;
      const v = hash(x + t, y * 3 + t);
      if (v > 0.82) {
        const p = this.iso(x, y, 0);
        ctx.fillRect(Math.round(p.x - this.view.x - 2 + v * 4), Math.round(p.y - this.view.y + 3), 2, 1);
      }
    }
  }

  // Land across the river, held for later: fenced, signed and under mist.
  _drawPlots(ctx, now) {
    for (const o of this.objects.values()) {
      if (o.kind !== "plot") continue;
      const { w, h } = o.data;
      const at = (x, y) => {
        const p = this.iso(x, y, ELEV.g);
        return { x: Math.round(p.x - this.view.x), y: Math.round(p.y - this.view.y) };
      };
      const n = at(o.x, o.y), e = at(o.x + w, o.y), s = at(o.x + w, o.y + h), v = at(o.x, o.y + h);
      if (e.x < 0 || v.x > this.buf.width || s.y < 0 || n.y > this.buf.height) continue;
      const area = () => {
        ctx.beginPath();
        ctx.moveTo(n.x, n.y); ctx.lineTo(e.x, e.y); ctx.lineTo(s.x, s.y); ctx.lineTo(v.x, v.y);
        ctx.closePath();
      };
      ctx.fillStyle = "rgba(60,48,34,0.28)";
      area();
      ctx.fill();
      ctx.save();
      area();
      ctx.clip();
      for (let i = 0; i < 5; i++) {
        const drift = Math.sin(now / 5000 + o.id + i * 1.7) * 14;
        const y = n.y + ((s.y - n.y) * (i + 0.5)) / 5;
        ctx.fillStyle = "rgba(226,232,240,0.16)";
        ctx.fillRect(Math.round(v.x + drift), Math.round(y - 5), e.x - v.x, 9);
      }
      ctx.restore();
      ctx.fillStyle = "#6b4a2b";
      for (let i = 0; i <= w; i++) for (const y of [0, h]) { const p = at(o.x + i, o.y + y); ctx.fillRect(p.x, p.y - 3, 1, 4); }
      for (let i = 1; i < h; i++) for (const x of [0, w]) { const p = at(o.x + x, o.y + i); ctx.fillRect(p.x, p.y - 3, 1, 4); }
      ctx.drawImage(sprite("plot_sign"), v.x + 9, v.y - 3);
    }
  }

  _drawThings(ctx, now) {
    const items = [];
    // things on land it has never seen stay hidden until it gets there
    for (const o of this.objects.values()) if (o.kind !== "plot" && this.seen(o.x, o.y)) items.push({ d: o.x + o.y, o });
    for (const c of this.state.creatures) {
      const a = this.anim.get(c.id);
      if (!a) continue;
      const p = this._lerp(a, now);
      items.push({ d: p.x + p.y + 0.6, c, p, a });
    }
    items.sort((a, b) => a.d - b.d);
    for (const it of items) {
      if (it.o) this._drawObject(ctx, it.o);
      else this._drawCreature(ctx, it.c, it.p, it.a);
    }
  }

  _spriteFor(o) {
    const d = o.data || {};
    switch (o.kind) {
      case "tree": return d.stump ? "stump" : "tree";
      case "berry_bush": return d.berries > 0 ? "berry_bush" : "bush_empty";
      case "campfire": return d.fuel > 0 ? (this.frame % 2 ? "fire_a" : "fire_b") : "ashes";
      case "item_pile": return d.gift ? "gift_pile" : "item_pile";
      default: return o.kind;
    }
  }

  _drawObject(ctx, o) {
    const img = sprite(this._spriteFor(o));
    if (!img) return;
    const p = this.iso(o.x, o.y, this.elevAt(o.x, o.y));
    const x = Math.round(p.x - this.view.x - img.width / 2);
    const y = Math.round(p.y - this.view.y + TH / 2 + 1 - img.height);
    if (x > this.buf.width || y > this.buf.height || x + img.width < 0 || y + img.height < 0) return;
    ctx.drawImage(img, x, y);
    if (o.kind === "item_pile" && o.data?.gift && this.frame % 6 < 3) {
      ctx.fillStyle = "#ffe08a";
      ctx.fillRect(x + img.width, y - 2, 1, 1);
    }
  }

  _drawCreature(ctx, c, p, a) {
    const w = this.iso(p.x, p.y, this.elevAt(p.x, p.y));
    const x = w.x - this.view.x, y = w.y - this.view.y + TH / 2 + 1;
    const moving = Math.abs(a.tx - p.x) + Math.abs(a.ty - p.y) > 0.02;
    drawCreature(ctx, x, y, {
      frame: moving ? this.frame : Math.floor(this.frame / 3),
      asleep: c.asleep, fear: c.fear, friend: c.is_friend, facing: a.facing,
      stare: this.state.eye || (c.fear > 70 && this.frame % 40 < 12), sick: c.poisoned,
    });
    if (c.id === this.selected) {
      ctx.fillStyle = "#f2c14e";
      ctx.fillRect(Math.round(x), Math.round(y - 15 - (this.frame % 4 < 2 ? 0 : 1)), 1, 2);
    }
    if (c.asleep && this.frame % 8 < 5) {
      ctx.fillStyle = "#e9e1d0";
      const zz = this.frame % 8;
      ctx.fillRect(Math.round(x + 4 + zz * 0.5), Math.round(y - 10 - zz), 2, 1);
    }
    if (c.thinking && this.frame % 6 < 4) {
      ctx.fillStyle = "#f4efe6";
      for (let i = 0; i < 3; i++) ctx.fillRect(Math.round(x - 2 + i * 2), Math.round(y - 15), 1, 1);
    }
  }

  _drawNight(ctx, bw, bh, now) {
    const dl = this.state.daylight;
    const alpha = Math.max(0, 0.72 - dl * 0.95);
    if (alpha <= 0.01) return;
    const d = this.dctx;
    d.globalCompositeOperation = "source-over";
    d.clearRect(0, 0, bw, bh);
    d.fillStyle = `rgba(10,12,40,${alpha})`;
    d.fillRect(0, 0, bw, bh);
    d.globalCompositeOperation = "destination-out";
    const flick = 1 + Math.sin(now / 90) * 0.05;
    const light = (wx, wy, r) => {
      const g = d.createRadialGradient(wx, wy, 1, wx, wy, r * flick);
      g.addColorStop(0, "rgba(0,0,0,1)");
      g.addColorStop(1, "rgba(0,0,0,0)");
      d.fillStyle = g;
      d.beginPath(); d.arc(wx, wy, r * flick, 0, Math.PI * 2); d.fill();
    };
    for (const o of this.objects.values()) {
      if (o.kind === "campfire" && o.data?.fuel > 0) {
        const p = this.iso(o.x, o.y, this.elevAt(o.x, o.y));
        light(p.x - this.view.x, p.y - this.view.y, 46);
      } else if (o.kind === "hot_spring" && this.seen(o.x, o.y)) {
        const p = this.iso(o.x, o.y, this.elevAt(o.x, o.y));
        light(p.x - this.view.x, p.y - this.view.y, 14);
      }
    }
    for (const c of this.state.creatures) {
      const s = this._screenOf(c.id);
      if (s) light(s.x, s.y - 6, c.inventory?.torch ? 34 : 10);
    }
    ctx.drawImage(this.dark, 0, 0);
    // warm glow on top of fires
    ctx.globalCompositeOperation = "lighter";
    for (const o of this.objects.values()) {
      if (o.kind === "campfire" && o.data?.fuel > 0) {
        const p = this.iso(o.x, o.y, this.elevAt(o.x, o.y));
        const gx = p.x - this.view.x, gy = p.y - this.view.y;
        const g = ctx.createRadialGradient(gx, gy, 1, gx, gy, 30 * flick);
        g.addColorStop(0, `rgba(255,140,50,${0.35 * alpha + 0.05})`);
        g.addColorStop(1, "rgba(255,140,50,0)");
        ctx.fillStyle = g;
        ctx.fillRect(gx - 32, gy - 32, 64, 64);
      }
    }
    ctx.globalCompositeOperation = "source-over";
  }

  _drawEye(ctx, bw, bh, now) {
    ctx.fillStyle = "rgba(80,0,10,0.18)";
    ctx.fillRect(0, 0, bw, bh);
    const cx = Math.round(bw / 2), cy = 26, rw = 34, rh = 14;
    const open = Math.min(1, 0.6 + Math.sin(now / 700) * 0.4);
    for (let y = -rh; y <= rh; y++) {
      const half = Math.round(rw * Math.sqrt(Math.max(0, 1 - (y / (rh * open)) ** 2)));
      if (!half) continue;
      ctx.fillStyle = "#e9e1d0";
      ctx.fillRect(cx - half, cy + y, half * 2, 1);
    }
    // pupil tracks the selected creature
    const s = this.selected !== null ? this._screenOf(this.selected) : null;
    const dx = s ? Math.max(-14, Math.min(14, (s.x - cx) / 6)) : 0;
    const dy = s ? Math.max(-4, Math.min(5, (s.y - cy) / 14)) : 0;
    ctx.fillStyle = "#8e1f28";
    ctx.beginPath(); ctx.arc(cx + dx, cy + dy, 9 * open, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#1b1b1f";
    ctx.beginPath(); ctx.arc(cx + dx, cy + dy, 4 * open, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#f4efe6";
    ctx.fillRect(Math.round(cx + dx - 3), Math.round(cy + dy - 4), 2, 2);
  }

  _drawBubbles() {
    const seen = new Set();
    for (const c of this.state.creatures) {
      if (!c.speech) continue;
      seen.add(c.id);
      let el = this.bubbles.get(c.id);
      if (!el) {
        el = document.createElement("div");
        el.className = "bubble";
        this.overlay.appendChild(el);
        this.bubbles.set(c.id, el);
      }
      if (el.textContent !== c.speech) el.textContent = c.speech; // textContent only: never HTML
      const p = this._screenOf(c.id);
      if (p) {
        el.style.left = `${p.x * this.zoom}px`;
        el.style.top = `${(p.y - 18) * this.zoom}px`;
      }
    }
    for (const [id, el] of this.bubbles) {
      if (!seen.has(id)) { el.remove(); this.bubbles.delete(id); }
    }
  }
}
