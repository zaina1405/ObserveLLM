// A scrolling heart monitor. The server sends beats-per-minute once a tick;
// the waveform (P wave, QRS spike, T wave) is synthesized here at that rate.

export class ECG {
  constructor(canvas, label) {
    this.cv = canvas;
    this.ctx = canvas.getContext("2d");
    this.label = label;
    this.bpm = 0;
    this.phase = 0;
    this.last = performance.now();
    this.trace = [];
    this.dead = false;
  }

  set(bpm, dead = false) {
    this.bpm = bpm;
    this.dead = dead;
    this.label.textContent = dead ? "\u2665 --- BPM" : `\u2665 ${Math.round(bpm)} BPM`;
    this.label.className = `bpm ${bpm > 140 ? "fast" : bpm < 45 ? "slow" : ""}`;
  }

  // amplitude of one heartbeat at position t in [0,1)
  static wave(t) {
    const bump = (c, w, h) => h * Math.exp(-(((t - c) / w) ** 2));
    return bump(0.12, 0.025, 0.12) - bump(0.28, 0.008, 0.15) + bump(0.3, 0.01, 1.0) - bump(0.33, 0.01, 0.3) + bump(0.55, 0.05, 0.25);
  }

  draw(now) {
    const w = (this.cv.width = this.cv.clientWidth);
    const h = (this.cv.height = this.cv.clientHeight);
    const dt = Math.min(0.1, (now - this.last) / 1000);
    this.last = now;
    const speed = 60; // pixels per second
    const samples = Math.max(1, Math.round(dt * speed));
    for (let i = 0; i < samples; i++) {
      const beatsPerSample = this.dead ? 0 : this.bpm / 60 / speed;
      this.phase = (this.phase + beatsPerSample) % 1;
      this.trace.push(this.dead ? 0 : ECG.wave(this.phase));
    }
    if (this.trace.length > w) this.trace.splice(0, this.trace.length - w);
    const ctx = this.ctx;
    ctx.fillStyle = "#0b0f0c";
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = "rgba(80,255,140,0.08)";
    for (let x = 0; x < w; x += 10) { ctx.beginPath(); ctx.moveTo(x + 0.5, 0); ctx.lineTo(x + 0.5, h); ctx.stroke(); }
    for (let y = 0; y < h; y += 10) { ctx.beginPath(); ctx.moveTo(0, y + 0.5); ctx.lineTo(w, y + 0.5); ctx.stroke(); }
    ctx.strokeStyle = this.dead ? "#c8323c" : this.bpm > 140 ? "#ffb347" : "#5cff9a";
    ctx.lineWidth = 2;
    ctx.beginPath();
    const base = h * 0.62;
    const off = w - this.trace.length;
    this.trace.forEach((v, i) => {
      const y = Math.round(base - v * h * 0.5);
      if (i === 0) ctx.moveTo(off + i, y); else ctx.lineTo(off + i, y);
    });
    ctx.stroke();
    // bright head of the trace
    const lastV = this.trace[this.trace.length - 1] || 0;
    ctx.fillStyle = "#e8ffe8";
    ctx.fillRect(w - 3, Math.round(base - lastV * h * 0.5) - 1, 3, 3);
  }
}
