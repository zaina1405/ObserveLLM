import { Renderer } from "./render.js";
import { UI } from "./ui.js";
import { connect, api } from "./net.js";
import { ECG } from "./ecg.js";
import { BrainView } from "./brain.js";

const canvas = document.querySelector("#world");
const renderer = new Renderer(canvas, document.querySelector("#overlay"));
const ui = new UI();
let lastState = null;
let lastVersion = -1;
const ecg = new ECG(document.querySelector("#ecg"), document.querySelector("#bpm"));
const brain = new BrainView(document.querySelector("#pane-brain"));
ui.onTab = (name) => brain.show(name === "brain", renderer.selected);

function updateBody(state) {
  const c = state.creatures.find((x) => x.id === renderer.selected);
  ecg.set(c ? c.heart_rate : 0, !c);
  brain.setCreature(renderer.selected);
}

renderer.onSelect = () => { if (lastState) { ui.updateMind(lastState, renderer.selected); updateBody(lastState); } };

const net = connect({
  onStatus: (s) => ui.setStatus(s),
  onHello: (msg) => {
    if (msg.site) {
      document.title = `${msg.site} \u2014 a small mind, alone in a world`;
      document.querySelector("#site").textContent = msg.site.toUpperCase();
    }
    renderer.setWorld(msg.world, msg.objects);
    renderer.setFog(msg.fog);
    renderer.setState(msg.state);
    lastVersion = msg.state.world_version;
    lastState = msg.state;
    ui.updateTop(msg.state);
    ui.updateMind(msg.state, renderer.selected);
    updateBody(msg.state);
    ui.setFeed(msg.feed);
  },
  onTick: (msg) => {
    if (msg.objects) renderer.applyObjects(msg.objects);
    if (msg.fog) renderer.setFog(msg.fog);
    if (msg.reveal) renderer.reveal(msg.reveal);
    renderer.setState(msg.state);
    lastVersion = msg.state.world_version;
    lastState = msg.state;
    ui.updateTop(msg.state);
    ui.updateMind(msg.state, renderer.selected);
    updateBody(msg.state);
    ui.addEvents(msg.events);
  },
});

document.querySelector("#fog").addEventListener("click", (e) => {
  renderer.showFog = !renderer.showFog;
  renderer.fogDirty = true;
  e.currentTarget.classList.toggle("on", !renderer.showFog);
  e.currentTarget.title = renderer.showFog ? "Showing only what it has seen. Click to see the whole land." : "Showing the whole land. Click to see only what it has seen.";
});
document.querySelector("#zin").addEventListener("click", () => renderer.setZoom(renderer.zoom + 1));
document.querySelector("#zout").addEventListener("click", () => renderer.setZoom(renderer.zoom - 1));
document.querySelector("#follow").addEventListener("click", () => { renderer.follow = true; });

function loop(now) {
  renderer.draw(now);
  ecg.draw(now);
  brain.draw(now);
  requestAnimationFrame(loop);
}
requestAnimationFrame(loop);

// keep `api` reachable for quick debugging from the console in dev
window.__sandbox = { api, renderer };
