/**
 * 跨文档展签换位 / 主题切换的纯状态模型（不依赖 DOM）。
 *
 * 主窗控制器持有唯一权威模型；自动化测试把真实 DOM 的 computed color
 * 与本模型给出的“当轮实际字色”逐张比对。
 *
 * 两份文档各有自己的当前主题（themes.main / themes.cast）：
 * - linked=true  时，房间级主题切换会同时改写两份文档（观众切换红/蓝/绿）；
 * - linked=false 时，两份文档可以处于不同主题，用于验证“互不串色”。
 */

import { THEME_IDS, THEMES, expectedTitleColor } from './themes.js';

export const DOCS = Object.freeze(['main', 'cast']);

export function createRoomModel({ count = 30, theme = 'red', linked = true } = {}) {
  if (!THEME_IDS.includes(theme)) throw new Error(`未知初始主题: ${theme}`);
  const locations = new Map();
  // 初始所有展签都在主窗挂载（题面：初次挂载在主窗）。
  for (let i = 1; i <= count; i += 1) {
    locations.set(`EL-${String(i).padStart(3, '0')}`, 'main');
  }
  return {
    count,
    linked: Boolean(linked),
    themes: { main: theme, cast: theme },
    locations,
    opSeq: 0,
    log: [],
  };
}

function requireLabel(model, id) {
  if (!model.locations.has(id)) throw new Error(`未知展签 id: ${id}`);
  return model.locations.get(id);
}

/**
 * 换位：把 id 移动到 to 文档。返回 {id, from, to, moved}。
 * 幂等：已在目标文档时 moved=false，不产生任何样式表构造。
 */
export function moveLabel(model, id, to) {
  if (!DOCS.includes(to)) throw new Error(`未知目标文档: ${to}`);
  const from = requireLabel(model, id);
  model.opSeq += 1;
  const moved = from !== to;
  if (moved) model.locations.set(id, to);
  const entry = { seq: model.opSeq, kind: 'move', id, from, to, moved, at: model.opSeq };
  model.log.push(entry);
  return { id, from, to, moved, seq: model.opSeq };
}

/** 单文档本地换色（不广播、不联动）。 */
export function setDocumentTheme(model, doc, theme) {
  if (!DOCS.includes(doc)) throw new Error(`未知文档: ${doc}`);
  if (!THEME_IDS.includes(theme)) throw new Error(`未知主题: ${theme}`);
  model.opSeq += 1;
  const prev = model.themes[doc];
  model.themes[doc] = theme;
  model.log.push({ seq: model.opSeq, kind: 'theme-local', doc, from: prev, to: theme });
  return { doc, from: prev, to: theme, seq: model.opSeq };
}

/** 房间级换色：联动时两份文档一起切换；否则只改发起方文档。 */
export function setRoomTheme(model, theme, { source = 'main', linked = model.linked } = {}) {
  if (!THEME_IDS.includes(theme)) throw new Error(`未知主题: ${theme}`);
  model.opSeq += 1;
  const changed = [];
  const docs = linked ? DOCS : [source];
  for (const doc of docs) {
    const prev = model.themes[doc];
    if (prev !== theme) {
      model.themes[doc] = theme;
      changed.push({ doc, from: prev, to: theme });
    }
  }
  model.log.push({ seq: model.opSeq, kind: 'theme-room', theme, source, linked, changed });
  return { theme, changed, seq: model.opSeq };
}

export function setLinked(model, linked) {
  model.linked = Boolean(linked);
  model.opSeq += 1;
  // 打开联动时，以主窗主题为准立即对齐投屏窗。
  if (model.linked) model.themes.cast = model.themes.main;
  model.log.push({ seq: model.opSeq, kind: 'link', linked: model.linked, themes: { ...model.themes } });
  return { linked: model.linked, themes: { ...model.themes }, seq: model.opSeq };
}

/** 某张展签在“当轮”理应呈现的主标题字色（rgb 字符串）。 */
export function expectedColorForLabel(model, id) {
  const doc = requireLabel(model, id);
  return expectedTitleColor(model.themes[doc]);
}

/** 导出可结构化比较的快照（Map → 普通对象）。 */
export function snapshotModel(model) {
  return {
    count: model.count,
    linked: model.linked,
    themes: { ...model.themes },
    locations: Object.fromEntries(model.locations),
    opSeq: model.opSeq,
    logLength: model.log.length,
  };
}

/**
 * 生成确定性的交错操作序列（换位 / 换色 / 联动切换），供单元与端到端测试复用。
 * 每一步都是可直接作用于 RoomModel 的指令对象。
 */
export function generateInterleavingSteps({ count = 30, steps = 60, seed = 42, themeCycle = THEME_IDS } = {}) {
  let a = seed >>> 0;
  const rand = () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  const ids = Array.from({ length: count }, (_, i) => `EL-${String(i + 1).padStart(3, '0')}`);
  const out = [];
  let themeIdx = 0;
  for (let i = 0; i < steps; i += 1) {
    const roll = rand();
    if (roll < 0.62) {
      const id = ids[Math.floor(rand() * ids.length)];
      const to = rand() < 0.5 ? 'main' : 'cast';
      out.push({ type: 'move', id, to });
    } else if (roll < 0.9) {
      themeIdx = (themeIdx + 1 + Math.floor(rand() * 2)) % themeCycle.length;
      const source = rand() < 0.5 ? 'main' : 'cast';
      out.push({ type: 'theme', theme: themeCycle[themeIdx], source });
    } else {
      out.push({ type: 'link', linked: rand() < 0.5 });
    }
  }
  return out;
}

/** 把指令序列应用到模型，返回模型（便于测试链式断言）。 */
export function applySteps(model, steps) {
  for (const step of steps) {
    if (step.type === 'move') moveLabel(model, step.id, step.to);
    else if (step.type === 'theme') setRoomTheme(model, step.theme, { source: step.source });
    else if (step.type === 'link') setLinked(model, step.linked);
  }
  return model;
}

export { THEMES };
