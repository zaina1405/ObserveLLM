// Pixel-art sprites, drawn once into small offscreen canvases.
// Each sprite is a list of strings; each char is a palette key ('.' = clear).

const PAL = {
  g: "#4f8a3c", G: "#2f5f2a", h: "#7bb35a", t: "#6b4a2b", T: "#4a3220",
  r: "#c8323c", R: "#8e1f28", s: "#8a8f98", S: "#5d626b", L: "#b5bac2",
  y: "#d8c27a", Y: "#a8924f", c: "#a8603f", C: "#7c4128", w: "#f4efe6",
  k: "#1b1b1f", f: "#ffb347", F: "#ff6b35", e: "#ffe08a", a: "#5a5560",
  m: "#e9e1d0", M: "#b9a88c", b: "#3b6ea8", B: "#26476e", p: "#d97757",
  P: "#a8543a", q: "#f2c14e", n: "#6d5a8a", x: "#3a3a44",
};

const ART = {
  tree: [
    "....GGGG....",
    "..GGgggGGG..",
    ".GgghhgggGG.",
    "GgghhhggggGG",
    "GgghhgggggGG",
    ".GgggggggGG.",
    "GGgggggggGGG",
    "GgghggggggGG",
    ".GGgggggGGG.",
    "..GGGGGGGG..",
    ".....tT.....",
    ".....tT.....",
    ".....tT.....",
    "....ttTT....",
  ],
  stump: [
    "..tttt..",
    ".tyyyyT.",
    ".tttttT.",
    "TtttttTT",
  ],
  berry_bush: [
    "..GGGGG...",
    ".GgrgggGG.",
    "GggggrgggG",
    "GgrggggrgG",
    ".GggrgggG.",
    "..GGGGGG..",
  ],
  bush_empty: [
    "..GGGGG...",
    ".GggggggG.",
    "GgghgggggG",
    "GggggggggG",
    ".GggggggG.",
    "..GGGGGG..",
  ],
  rock: [
    "...LLLL...",
    "..LssssS..",
    ".LssLsssS.",
    "LsssssssSS",
    "SSsssssSSS",
  ],
  reeds: [
    ".h..h.h.",
    ".g.hg.g.",
    "hg.gg.gh",
    "gg.gG.gg",
    "gGggGggG",
  ],
  clay_patch: [
    "..cccccc..",
    ".cCccccCc.",
    "cccCcccccC",
    ".CcccCccC.",
  ],
  mushroom_patch: [
    ".mm....mm.",
    "mmmm..mmmm",
    ".Mw....wM.",
    "..w..mm.w.",
    "....mmmm..",
    ".....w....",
  ],
  fire_a: [
    "...e....",
    "..efe...",
    "..fFfe..",
    ".fFFFf..",
    ".fFkFf..",
    "TtTtTtT.",
  ],
  fire_b: [
    "....e...",
    "...efe..",
    "..efFf..",
    "..fFFFf.",
    ".fFFkFf.",
    ".TtTtTtT",
  ],
  ashes: [
    "........",
    "..aaa...",
    ".aSaSa..",
    "TtTtTtT.",
  ],
  shelter: [
    "......tT......",
    ".....tTtT.....",
    "....tTyYtT....",
    "...tTyYyYtT...",
    "..tTyYyYyYtT..",
    ".tTyYyYyYyYtT.",
    "tTyYykkkkyYytT",
    "TyYyYkkkkYyYyT",
  ],
  totem: [
    ".qtq.",
    "tTkTt",
    ".tTt.",
    ".wkw.",
    ".tTt.",
    ".tRt.",
    ".tTt.",
    "tkTkt",
    ".tTt.",
    ".tTt.",
    "SsssS",
  ],
  storage: [
    "t......t",
    "tTTTTTTt",
    "t.yy.c.t",
    "tTTTTTTt",
    "t.s.yy.t",
    "t......t",
  ],
  billboard: [
    "TTTTTTTTTTTTTTTTTTTT",
    "TmmmmmmmmmmmmmmmmmmT",
    "TmwwwwwwwwwwwwwwwwmT",
    "TmwwwwwwwwwwwwwwwwmT",
    "TmwwwwwwwwwwwwwwwwmT",
    "TmwwwwwwwwwwwwwwwwmT",
    "TmwwwwwwwwwwwwwwwwmT",
    "TmmmmmmmmmmmmmmmmmmT",
    "TTTTTTTTTTTTTTTTTTTT",
    "...tT..........tT...",
    "...tT..........tT...",
    "...tT..........tT...",
    "...tT..........tT...",
    "...tT..........tT...",
  ],
  plot_sign: [
    "tttttt",
    "tyyyyT",
    "tyTTyT",
    "tttttT",
    "..tT..",
    "..tT..",
  ],
  grave: [
    "..LLL...",
    "..LkL...",
    "LLLkLLL.",
    "..LkL...",
    "..LkL...",
    ".cCcCc..",
    "cCcCcCc.",
  ],
  carving: [
    ".LLLL..",
    "LsksSL.",
    "LskksS.",
    "LsskkS.",
    "LsksSS.",
    "SSSSSS.",
  ],
  item_pile: [
    "..c..",
    ".cCc.",
    "cCyCc",
    "CcccC",
  ],
  gift_pile: [
    "e.q.e",
    ".nqn.",
    "nnqnn",
    "nnqnn",
    "BnqnB",
  ],
  log_home: [
    "..........TT..........",
    "........TTyyTT........",
    "......TTyYYYyyTT......",
    "....TTyYYyyyYYyyTT....",
    "..TTyYYyyYYYyyYYyyTT..",
    "TTyYYyyYYyyyYYyyYYyyTT",
    ".TtttttttttttttttttT..",
    ".tTTTTTTTTTTTTTTTTTt..",
    ".tttttttttttttttttTt..",
    ".tTTTeeTTTTTTkkTTTTt..",
    ".tttteettttttkktttTt..",
    ".tTTTTTTTTTTTkkTTTTt..",
    ".tttttttttttttkktttTt.",
    ".SSSSSSSSSSSSSSSSSSS..",
  ],
  fallen_star: [
    "..............",
    ".....kkkk.....",
    "....kxaaxk....",
    "...kxaxxaxk...",
    "..LkxxaxxxkL..",
    ".LyYkkkkkkYyL.",
    "YyYCYyyyyYCYyY",
    ".YCYYyyyyYYCY.",
    "..YYYCYYCYYY..",
  ],
  old_bones: [
    "...mmmm.........",
    "..mMkkMm........",
    ".mMkmmkMm...m...",
    ".mmmmmmmm..mMm..",
    "..mMmmMm..mM.Mm.",
    "...m..m..mM...Mm",
    ".gmMmmMmmMmMmmMg",
    "gggMgggMgggMgggg",
  ],
  marked_cave: [
    "....SSSSSSSS....",
    "..SSssLsssssSS..",
    ".SsLsssssLsssSS.",
    "SssskkkkkkksssSS",
    "SsskkkkkkkkksssS",
    "SsskkkmkkkkkLssS",
    "SsLkkmkmkkkkssSS",
    "SsskkkmkkkkksssS",
    "SSsskkkkkkkkssSS",
    "SSSSkkkkkkkkSSSS",
  ],
  hot_spring: [
    "...m....m.....",
    "....m..m...m..",
    "...m....m.m...",
    "..SSSSSSSSSS..",
    ".SLbbBbbbbbLS.",
    "SLbbbLbbBbbbLS",
    "SsbBbbbbbLbbsS",
    ".SSsssssssssS.",
  ],
  fossil_rock: [
    "....LLLLLL....",
    "..LLsssssSSS..",
    ".LssMMMMssssS.",
    "LssMsssMMsssSS",
    "LsMsMMsssMsssS",
    "SsMsMsMsMssssS",
    "SssMsMMsMsssSS",
    ".SSsMMMMsssSS.",
    "..SSSSSSSSSS..",
  ],
  library_stone: [
    "..SSSSSS..",
    ".SLLLLLLS.",
    "SLmmLLmmLS",
    "SLmkLLmkLS",
    "SLmmLLmmLS",
    "SLLLLLLLLS",
    "SSssssssSS",
  ],
};

const cache = {};

export function sprite(name) {
  if (cache[name]) return cache[name];
  const rows = ART[name];
  if (!rows) return null;
  const h = rows.length;
  const w = Math.max(...rows.map((r) => r.length));
  const cv = document.createElement("canvas");
  cv.width = w;
  cv.height = h;
  const ctx = cv.getContext("2d");
  rows.forEach((row, y) => {
    [...row].forEach((ch, x) => {
      if (ch === "." || !PAL[ch]) return;
      ctx.fillStyle = PAL[ch];
      ctx.fillRect(x, y, 1, 1);
    });
  });
  cache[name] = cv;
  return cv;
}

// The creature is drawn procedurally so it can blink, cower and stare.
// body: main color; it is an original round critter with two nubby horns.
export function drawCreature(ctx, cx, by, opts) {
  const { frame = 0, asleep = false, fear = 0, friend = false, facing = 1, stare = false, sick = false } = opts;
  const body = friend ? "#5fb3a1" : sick ? "#b9b46a" : "#d97757";
  const dark = friend ? "#3d7d70" : sick ? "#7f7a3d" : "#a8543a";
  const light = friend ? "#9fe0d2" : "#f0a07f";
  const px = (x, y, c) => { ctx.fillStyle = c; ctx.fillRect(Math.round(cx + x), Math.round(by + y), 1, 1); };
  const bob = asleep ? 0 : (frame % 2);
  const shake = fear > 75 && !asleep ? ((frame % 2) ? 1 : -1) * 0.5 : 0;
  const ox = shake;
  const oy = -bob;
  // shadow
  ctx.fillStyle = "rgba(0,0,0,0.28)";
  ctx.fillRect(Math.round(cx - 4), Math.round(by - 1), 9, 2);
  // body: a squashed circle 10 wide x 8 tall (lower when asleep)
  const h = asleep ? 6 : 8;
  for (let y = 0; y < h; y++) {
    const t = (y + 0.5) / h * 2 - 1;
    const half = Math.round(Math.sqrt(1 - t * t) * 5);
    for (let x = -half; x < half; x++) {
      const edge = x === -half || x === half - 1 || y === h - 1;
      px(x + ox, -h + y + oy - 1, edge ? dark : (y < 3 && x < -1 ? light : body));
    }
  }
  const top = -h + oy - 1;
  // horns
  px(-3 + ox, top - 1, dark); px(2 + ox, top - 1, dark);
  if (!asleep) { px(-3 + ox, top - 2, dark); px(2 + ox, top - 2, dark); }
  // legs
  if (!asleep) {
    const step = frame % 4 < 2 ? 0 : 1;
    px(-2 + ox, -1 - step * 0, dark); px(-2 + ox, -1, dark);
    px(1 + ox, -1 - (1 - step) * 0, dark);
  }
  // eyes
  const ey = top + 3;
  if (asleep) {
    px(-3 + ox, ey + 1, "#1b1b1f"); px(-2 + ox, ey + 1, "#1b1b1f");
    px(1 + ox, ey + 1, "#1b1b1f"); px(2 + ox, ey + 1, "#1b1b1f");
    return;
  }
  const blink = frame % 23 === 0;
  if (blink) {
    px(-3 + ox, ey + 1, "#1b1b1f"); px(-2 + ox, ey + 1, "#1b1b1f");
    px(1 + ox, ey + 1, "#1b1b1f"); px(2 + ox, ey + 1, "#1b1b1f");
  } else if (stare || fear > 60) {
    // wide eyes looking straight out of the screen, at you
    for (const ex of [-3, 1]) {
      px(ex + ox, ey, "#f4efe6"); px(ex + 1 + ox, ey, "#f4efe6");
      px(ex + ox, ey + 1, "#f4efe6"); px(ex + 1 + ox, ey + 1, "#f4efe6");
    }
    px(-3 + ox + (stare ? 0.5 : 0), ey + 1, "#1b1b1f");
    px(2 + ox - (stare ? 0.5 : 0), ey + 1, "#1b1b1f");
  } else {
    const look = facing > 0 ? 1 : 0;
    px(-3 + ox, ey, "#f4efe6"); px(-2 + ox, ey, "#f4efe6");
    px(1 + ox, ey, "#f4efe6"); px(2 + ox, ey, "#f4efe6");
    px(-3 + look + ox, ey, "#1b1b1f"); px(1 + look + ox, ey, "#1b1b1f");
  }
  // mouth
  if (fear > 60) { px(-1 + ox, ey + 3, "#1b1b1f"); px(0 + ox, ey + 3, "#1b1b1f"); }
}
