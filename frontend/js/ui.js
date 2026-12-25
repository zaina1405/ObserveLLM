// Side panels. Every piece of server text goes through textContent, never
// innerHTML, because creature thoughts and donor names are untrusted.

import { api } from "./net.js";

const $ = (sel) => document.querySelector(sel);

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

const NEED_LABELS = { hunger: "FOOD", thirst: "WATER", energy: "ENERGY", warmth: "WARMTH" };
const FOUND_LABELS = {
  fallen_star: "the fallen star", old_bones: "the giant bones", marked_cave: "the marked cave",
  hot_spring: "the steaming pool", fossil_rock: "the shell in the rock",
};
const words = (k) => k.replace(/_/g, " ");
// its own name for a thing when it has given one, the world's word otherwise
const called = (c, k) => (c.names && c.names[k] ? `\u201C${c.names[k]}\u201D (${words(k)})` : words(k));
const TOAST_KINDS = ["discovery", "death", "birth", "eye", "gift", "build", "diary", "mystery", "aim", "write"];
const FEED_ICONS = {
  thought: "\u2026", speech: "\u275D", discovery: "\u2605", build: "\u2302", death: "\u271D", birth: "\u2740",
  eye: "\u25C9", gift: "\u2727", whisper: "\u223F", reflection: "\u25C7", read: "\u25A4", book: "\u25A4",
  carving: "\u270E", sick: "\u2620", sleep: "z", mystery: "\u2736", aim: "\u279A", write: "\u270D",
  name: "\u201C", question: "?", inspect: "\u2315", search: "?", diary: "\u270E", skip: "\u23ED",
};

export class UI {
  constructor() {
    this.feedEl = $("#feed");
    this.feedFilter = "all";
    this.selected = null;
    this.feedItems = [];
    document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => this.showTab(t.dataset.tab)));
    document.querySelectorAll(".filter").forEach((b) => b.addEventListener("click", () => {
      document.querySelectorAll(".filter").forEach((x) => x.classList.toggle("on", x === b));
      this.feedFilter = b.dataset.filter;
      this.renderFeed();
    }));
  }

  showTab(name) {
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("on", t.dataset.tab === name));
    document.querySelectorAll(".pane").forEach((p) => p.classList.toggle("on", p.id === `pane-${name}`));
    this.onTab?.(name);
    if (name === "history") this.loadHistory();
    if (name === "gifts") this.loadGifts();
    if (name === "diary") this.loadDiary();
  }

  setStatus(s) {
    const e = $("#status");
    e.textContent = s === "live" ? "\u25CF LIVE" : s === "connecting" ? "\u25CB CONNECTING" : "\u25CB OFFLINE";
    e.className = `status ${s}`;
  }

  updateTop(state) {
    $("#clock").textContent = `DAY ${state.day} \u00B7 ${state.clock}`;
    $("#gen").textContent = `GEN ${state.generation}`;
    $("#viewers").textContent = `\u25C9 ${state.viewers} WATCHING`;
    document.body.classList.toggle("eye", !!state.eye);
    $("#paused").hidden = !state.paused;
    $("#respawn").hidden = !state.respawning;
  }

  updateMind(state, selectedId) {
    const c = state.creatures.find((x) => x.id === selectedId) || state.creatures[0];
    const root = $("#mind");
    if (!c) {
      root.replaceChildren(el("p", "muted", state.respawning ? "The world is empty. Something stirs..." : "Nobody is here."));
      return;
    }
    root.replaceChildren();
    const head = el("div", "who");
    head.append(el("span", "name", c.name), el("span", "tag", c.is_friend ? "FRIEND" : `GEN ${c.generation}`));
    head.append(el("span", `tag ${c.brain_mode === "llm" ? "llm" : "inst"}`, c.brain_mode === "llm" ? "THINKING" : "INSTINCT"));
    root.append(head);

    const thought = el("div", "thought");
    thought.append(el("div", "mood", `mood: ${c.mood}${c.asleep ? " \u00B7 asleep" : ""}${c.poisoned ? " \u00B7 sick" : ""}${c.thinking && c.brain_mode === "llm" ? " \u00B7 thinking\u2026" : ""}`));
    thought.append(el("q", "", c.thought));
    root.append(thought);

    const aim = el("div", "aim");
    aim.append(el("b", "", "AIM "));
    aim.append(c.aim ? el("span", "", c.aim) : el("span", "muted", "none of its own yet"));
    root.append(aim);

    const bars = el("div", "bars");
    const bar = (label, v, cls) => {
      const row = el("div", "bar");
      row.append(el("span", "lbl", label));
      const track = el("span", "track");
      const fill = el("span", `fill ${cls || ""}`);
      fill.style.width = `${Math.max(0, Math.min(100, v))}%`;
      if (v < 25 && cls !== "fear" && cls !== "bored") fill.classList.add("low");
      track.append(fill);
      row.append(track, el("span", "num", String(Math.round(v))));
      return row;
    };
    bars.append(bar("HEALTH", c.health, "health"));
    for (const [k, label] of Object.entries(NEED_LABELS)) bars.append(bar(label, c.needs[k]));
    bars.append(bar("BOREDOM", c.boredom ?? 100 - c.needs.fun, "bored"));
    bars.append(bar("FEAR", c.fear, "fear"));
    root.append(bars);

    const doing = el("div", "doing");
    doing.append(el("b", "", "DOING "), document.createTextNode(c.action || "nothing"));
    if (c.plan.length) doing.append(document.createTextNode(` \u2192 ${c.plan.join(" \u2192 ")}`));
    root.append(doing);

    const inv = el("div", "inv");
    const entries = Object.entries(c.inventory);
    if (!entries.length) inv.append(el("span", "muted", "empty-handed"));
    for (const [k, v] of entries) inv.append(el("span", "item", `${called(c, k)} \u00D7${v}`));
    root.append(el("h4", "", "CARRYING"), inv);

    if (c.questions?.length) {
      root.append(el("h4", "", "WONDERS ABOUT"));
      const q = el("ul", "wonders");
      c.questions.forEach((t) => q.append(el("li", "", t)));
      root.append(q);
    }
    const made = [...c.known_recipes, ...(c.known_structures || [])];
    if (made.length) {
      root.append(el("h4", "", "HAS WORKED OUT"));
      const k = el("div", "inv");
      made.forEach((r) => k.append(el("span", "item known", called(c, r))));
      root.append(k);
    }
    if (c.found?.length) {
      root.append(el("h4", "", "HAS FOUND"));
      const k = el("div", "inv");
      c.found.forEach((f) => k.append(el("span", "item found", c.names?.[f] ? `\u201C${c.names[f]}\u201D` : FOUND_LABELS[f] || words(f))));
      root.append(k);
    }
    if (c.books.length) {
      root.append(el("h4", "", "BOOKS"));
      const k = el("div", "inv");
      c.books.forEach((b) => k.append(el("span", `item book${c.wrote?.includes(b) ? " own" : ""}`, c.wrote?.includes(b) ? `\u270D ${b}` : b)));
      root.append(k);
    }
  }

  setFeed(events) { this.feedItems = events.slice(-200); this.renderFeed(); }

  addEvents(events) {
    if (!events.length) return;
    this.feedItems.push(...events);
    if (this.feedItems.length > 200) this.feedItems = this.feedItems.slice(-200);
    this.renderFeed();
    for (const e of events) if (TOAST_KINDS.includes(e.kind)) this.toast(e);
  }

  renderFeed() {
    const f = this.feedFilter;
    const items = this.feedItems.filter((e) => f === "all" || (f === "minds" ? ["thought", "reflection", "speech", "whisper", "question", "aim"].includes(e.kind) : ["discovery", "build", "death", "birth", "eye", "gift", "carving", "diary", "mystery", "write", "name"].includes(e.kind)));
    const frag = document.createDocumentFragment();
    for (const e of items.slice(-80).reverse()) {
      const row = el("div", `ev k-${e.kind}`);
      row.append(el("span", "ic", FEED_ICONS[e.kind] || "\u00B7"));
      row.append(el("span", "time", `D${e.day} ${e.clock}`));
      const body = el("span", "txt");
      if (e.name && e.kind === "thought") body.append(el("b", "", `${e.name}: `));
      body.append(document.createTextNode(e.text));
      row.append(body);
      frag.append(row);
    }
    this.feedEl.replaceChildren(frag);
  }

  toast(e) {
    const t = el("div", `toast k-${e.kind}`, e.text);
    $("#toasts").append(t);
    setTimeout(() => t.classList.add("out"), 4500);
    setTimeout(() => t.remove(), 5200);
  }

  async loadDiary() {
    const root = $("#diary");
    try {
      const pages = await api("/api/diary");
      root.replaceChildren();
      if (!pages.length) root.append(el("p", "muted", "No pages yet. It writes one each night, in its sleep."));
      for (const p of pages) {
        const page = el("article", "page");
        page.append(el("b", "", `DAY ${p.day}`), document.createTextNode(` ${p.name}, gen ${p.generation}`));
        page.append(el("p", "", p.text));
        if (p.beliefs.length) {
          const more = el("details");
          more.append(el("summary", "", "What it believed that night"));
          const list = el("ul");
          p.beliefs.forEach((b) => list.append(el("li", "", b)));
          more.append(list);
          page.append(more);
        }
        root.append(page);
      }
    } catch (err) {
      root.replaceChildren(el("p", "muted", `Could not load the diary: ${err.message}`));
    }
  }

  async loadHistory() {
    const root = $("#history");
    try {
      const h = await api("/api/history");
      root.replaceChildren();
      root.append(el("h4", "", "FIRST TIMES"));
      const disc = Object.entries(h.discoveries);
      if (!disc.length) root.append(el("p", "muted", "Nothing has happened for the first time yet."));
      for (const [what, d] of disc) {
        const label = what.startsWith("found:") ? `found ${FOUND_LABELS[what.slice(6)] || words(what.slice(6))}` : `made ${words(what)}`;
        root.append(el("div", "hist", `\u2605 ${d.by} (gen ${d.generation}) ${label}`));
      }
      root.append(el("h4", "", "WRITTEN BY THEM"));
      if (!h.books?.length) root.append(el("p", "muted", "No one has written anything down yet."));
      for (const b of h.books || []) {
        const book = el("details", "hist book");
        book.append(el("summary", "", `\u270D \u201C${b.title}\u201D by ${b.author}, gen ${b.generation} \u00B7 ${b.pages.length} page${b.pages.length === 1 ? "" : "s"}${b.in_library ? " \u00B7 in the Library Stone" : ""}`));
        b.pages.forEach((p, i) => book.append(el("p", "bookpage", `${i + 1}. ${p}`)));
        root.append(book);
      }
      root.append(el("h4", "", "THE GRAVEYARD"));
      if (!h.graves.length) root.append(el("p", "muted", "No one has died. Yet."));
      for (const g of [...h.graves].reverse()) {
        const row = el("div", "hist grave");
        row.append(el("b", "", `\u271D ${g.name}`), document.createTextNode(` gen ${g.generation} \u00B7 ${g.days} days \u00B7 ${g.cause}`));
        if (g.epitaph) row.append(el("div", "epitaph", `\u201C${g.epitaph}\u201D`));
        root.append(row);
      }
    } catch (err) {
      root.replaceChildren(el("p", "muted", `Could not load history: ${err.message}`));
    }
  }

  async loadGifts() {
    const root = $("#gifts");
    try {
      const g = await api("/api/gifts");
      root.replaceChildren();
      if (g.test_mode) root.append(el("p", "note", "TEST MODE: payments are a placeholder. Gifts are free and delivered instantly."));
      if (!g.enabled) root.append(el("p", "note", "Gifts open soon."));
      const nameRow = el("label", "namerow", "Your name (optional, shown publicly) ");
      const input = el("input");
      input.id = "donor";
      input.maxLength = 24;
      input.placeholder = "anonymous giant";
      nameRow.append(input);
      root.append(nameRow);
      for (const gift of g.catalog) {
        const card = el("div", `gift ${gift.available ? "" : "soon"}`);
        const info = el("div", "ginfo");
        info.append(el("b", "", gift.name), el("p", "", gift.blurb));
        const btn = el("button", "btn", gift.available ? `$${(gift.amount_cents / 100).toFixed(2)}` : "SOON");
        btn.disabled = !gift.available || !g.enabled;
        btn.addEventListener("click", () => this.buy(gift.id, btn));
        card.append(info, btn);
        root.append(card);
      }
      if (g.recent.length) {
        root.append(el("h4", "", "RECENT GIFTS"));
        for (const r of g.recent) root.append(el("div", "hist", `\u2727 ${r.display_name || "a giant"} \u2014 ${r.gift_id.replace(/_/g, " ")}`));
      }
    } catch (err) {
      root.replaceChildren(el("p", "muted", `Could not load gifts: ${err.message}`));
    }
  }

  async buy(giftId, btn) {
    btn.disabled = true;
    try {
      const name = (document.querySelector("#donor")?.value || "").trim() || null;
      const res = await api("/api/gifts/checkout", { method: "POST", body: JSON.stringify({ gift_id: giftId, display_name: name }) });
      if (res.checkout_url && /^https:\/\//.test(res.checkout_url)) {
        location.href = res.checkout_url;
        return;
      }
      this.toast({ kind: "gift", text: res.completed ? "Your gift is falling from its sky..." : "Order created." });
    } catch (err) {
      this.toast({ kind: "death", text: `Gift failed: ${err.message}` });
    } finally {
      setTimeout(() => { btn.disabled = false; }, 3000);
    }
  }
}
