/* 展区字样引擎
 *
 * 三套合成字样（由 scripts/make_fonts.py 生成）：
 *   a1: 覆盖大写 A，20px 下行进宽度 11px
 *   a2: 覆盖大写 A，20px 下行进宽度 15px
 *   b : 只覆盖数字 0，20px 下行进宽度 9px
 *
 * 每个展区只声明并加载自己用到的两个字样；第三个字样既不会注册
 * @font-face，也不会产生字体文件请求。
 */

export const FACES = Object.freeze({
  a1: Object.freeze({
    id: "a1",
    family: "Exhibit A1",
    url: "fonts/exhibit-a1.ttf",
    glyph: "A",
    advancePx: 11,
    short: "A1",
  }),
  a2: Object.freeze({
    id: "a2",
    family: "Exhibit A2",
    url: "fonts/exhibit-a2.ttf",
    glyph: "A",
    advancePx: 15,
    short: "A2",
  }),
  b: Object.freeze({
    id: "b",
    family: "Exhibit B",
    url: "fonts/exhibit-b.ttf",
    glyph: "0",
    advancePx: 9,
    short: "B",
  }),
});

export const ZONES = Object.freeze({
  alpha: Object.freeze({
    id: "alpha",
    name: "甲展区",
    pairs: Object.freeze(["a1", "a2"]),
    description: "两种大写 A 交替（A1 11px / A2 15px）",
  }),
  beta: Object.freeze({
    id: "beta",
    name: "乙展区",
    pairs: Object.freeze(["a1", "b"]),
    description: "第一种大写 A 与数字 0 交替（A1 11px / B 9px）",
  }),
});

const registeredFaces = new Map();

function registerFace(face) {
  if (registeredFaces.has(face.id)) return;
  const style = document.createElement("style");
  style.dataset.face = face.id;
  style.textContent =
    `@font-face{font-family:"${face.family}";` +
    `src:url("${face.url}") format("truetype");` +
    `font-weight:400;font-style:normal;font-display:block;}`;
  document.head.appendChild(style);
  registeredFaces.set(face.id, style);
}

/** 每对相邻标签使用不同字样；swap 决定首个标签取哪一种。 */
export function faceForLabel(zone, index, swapped) {
  const offset = swapped ? 1 : 0;
  return FACES[zone.pairs[(index + offset) % 2]];
}

function measurePlaque(plaque) {
  const range = document.createRange();
  range.selectNodeContents(plaque);
  const rect = range.getBoundingClientRect();
  return rect.width;
}

/**
 * 挂载一个展区。只注册该展区自己的 @font-face，并且只取回当前实际
 * 显示的标签所用到的字体文件（未显示的第三种绝不注册、绝不请求）。
 * options: { zoneId, labels, swapped }
 */
export async function mountZone(container, options = {}) {
  const zone = ZONES[options.zoneId || "alpha"];
  if (!zone) throw new Error(`unknown zone: ${options.zoneId}`);

  const labelCount = Number.isFinite(options.labels) ? options.labels : 24;
  let swapped = Boolean(options.swapped);
  const loaded = new Set();
  const timing = { toggles: 0, toggleMs: [], fontLoads: 0 };

  for (const faceId of zone.pairs) registerFace(FACES[faceId]);

  container.replaceChildren();
  container.dataset.zone = zone.id;

  const heading = document.createElement("h2");
  heading.textContent = `${zone.name} · ${zone.description}`;
  const list = document.createElement("div");
  list.className = "plaque-list";
  list.dataset.count = String(labelCount);

  const signs = [];
  for (let i = 0; i < labelCount; i += 1) {
    const sign = document.createElement("article");
    sign.className = "sign";
    sign.dataset.index = String(i);

    const plaque = document.createElement("span");
    plaque.className = "plaque";
    plaque.dataset.index = String(i);
    plaque.dataset.glyph = "";

    const caption = document.createElement("span");
    caption.className = "caption";

    sign.append(plaque, caption);
    list.append(sign);
    signs.push({ sign, plaque, caption });
  }

  container.append(heading, list);

  function applyFaces() {
    const used = new Set();
    for (let i = 0; i < signs.length; i += 1) {
      const face = faceForLabel(zone, i, swapped);
      const { sign, plaque, caption } = signs[i];
      used.add(face.id);
      plaque.textContent = face.glyph;
      plaque.style.fontFamily = `"${face.family}", monospace`;
      plaque.dataset.face = face.id;
      plaque.dataset.family = face.family;
      plaque.dataset.glyph = face.glyph;
      plaque.dataset.expectedPx = String(face.advancePx);
      sign.dataset.face = face.id;
      caption.textContent = `${face.family} · ${face.advancePx}px`;
    }
    list.dataset.swapped = swapped ? "1" : "0";
    return [...used];
  }

  function measureAll() {
    const widths = [];
    for (const { plaque } of signs) {
      const width = measurePlaque(plaque);
      plaque.dataset.measuredPx = width.toFixed(2);
      widths.push(width);
    }
    return widths;
  }

  async function ensureLoaded(faceIds) {
    const pending = faceIds.filter((id) => !loaded.has(id));
    if (pending.length === 0) return;
    await Promise.all(
      pending.map(async (id) => {
        const face = FACES[id];
        const faces = await document.fonts.load(
          `20px "${face.family}"`,
          face.glyph,
        );
        if (faces.length === 0) {
          throw new Error(`face failed to load: ${face.family}`);
        }
        loaded.add(id);
      }),
    );
    timing.fontLoads += pending.length;
    await document.fonts.ready;
  }

  async function toggle() {
    const started = performance.now();
    swapped = !swapped;
    const needed = applyFaces();
    await ensureLoaded(needed);
    measureAll();
    const elapsed = performance.now() - started;
    timing.toggles += 1;
    timing.toggleMs.push(elapsed);
    return elapsed;
  }

  const initialNeeded = applyFaces();
  await ensureLoaded(initialNeeded);
  measureAll();

  const api = {
    zoneId: zone.id,
    faces: zone.pairs.slice(),
    labelCount,
    get swapped() {
      return swapped;
    },
    get timing() {
      return {
        toggles: timing.toggles,
        toggleMs: timing.toggleMs.slice(),
        fontLoads: timing.fontLoads,
      };
    },
    toggle,
    measureAll,
    loadedFaces() {
      return [...loaded];
    },
    state() {
      return signs.map(({ plaque }) => ({
        index: Number(plaque.dataset.index),
        face: plaque.dataset.face,
        family: plaque.dataset.family,
        glyph: plaque.dataset.glyph,
        expectedPx: Number(plaque.dataset.expectedPx),
        measuredPx: Number(plaque.dataset.measuredPx),
      }));
    },
  };

  container.dataset.ready = "1";
  return api;
}

/** 冷页面取回的字体文件（来自 Resource Timing），用于界面自查。 */
export function fetchedFontUrls() {
  return performance
    .getEntriesByType("resource")
    .filter((entry) => /\.(ttf|woff2?)(\?|$)/i.test(entry.name))
    .map((entry) => new URL(entry.name).pathname);
}
