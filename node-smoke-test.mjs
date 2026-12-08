// node-smoke-test.mjs
// Node 层逻辑冒烟测试（不启动浏览器）：用最小 DOM 桩模拟浏览器的
// 「写入置脏 -> 读取强制布局」语义，验证两种算法的布局计数与滚动修正。
// 浏览器真实渲染路径仍由 src/tests.js + headless-runner.js 覆盖。
//
// 运行：node node-smoke-test.mjs

import { LayoutMeter } from './src/layout-meter.js';

let failures = 0;
function check(name, cond, detail) {
  if (cond) {
    console.log(`PASS  ${name}${detail ? ` — ${detail}` : ''}`);
  } else {
    failures += 1;
    console.log(`FAIL  ${name}${detail ? ` — ${detail}` : ''}`);
  }
}

// ---- 最小 DOM 桩：rect 随 height/scrollTop 惰性重算，重算即一次布局 ----
class StubElement {
  constructor(pid, baseHeight) {
    this.pid = pid;
    this.dataset = {};
    this.style = { height: '' };
    this._explicitHeight = null;
    this._baseHeight = baseHeight;
    this._classes = new Set();
  }
  get className() { return [...this._classes].join(' '); }
  set className(v) { this._classes = new Set(v.split(' ').filter(Boolean)); }
  classList = {
    add: (c) => this._classes.add(c),
    remove: (c) => this._classes.delete(c),
  };
  appendChild() {}
  remove() {}
}

class StubReader {
  constructor(count, anchorId, rng) {
    this.count = count;
    this.anchorId = anchorId;
    this.meter = new LayoutMeter();
    this.els = new Map();
    this._tops = new Map();
    this._scrollTop = 0;
    let acc = 0;
    for (let pid = 1; pid <= count; pid += 1) {
      const h = 70 + Math.floor(rng() * 100);
      this.els.set(pid, new StubElement(pid, h));
      this._tops.set(pid, acc);
      acc += h;
    }
    this.anchorEl = this.els.get(anchorId);
  }

  _heightOf(el) {
    return el._explicitHeight ?? el._baseHeight;
  }

  // 惰性布局：脏时读取才重算，重算一次即浏览器的一次布局
  _layout() {
    if (!this.meter.dirty) return;
    this.meter.read(null); // 触发 meter 计数
    let acc = 0;
    for (let pid = 1; pid <= this.count; pid += 1) {
      this._tops.set(pid, acc);
      acc += this._heightOf(this.els.get(pid));
    }
  }

  rect(el) {
    this._layout();
    const top = this._tops.get(el.pid) - this._scrollTop;
    return { top, height: this._heightOf(el) };
  }

  containerRect() {
    this._layout();
    return { top: 0, height: 560 };
  }

  get scrollTop() {
    this._layout();
    return this._scrollTop;
  }
  set scrollTop(v) {
    this._scrollTop = Math.max(0, v);
    this.meter.invalidate();
  }

  setHeight(pid, px) {
    this.els.get(pid)._explicitHeight = px;
    this.meter.invalidate();
  }

  anchorOffset() {
    return this.rect(this.anchorEl).top - this.containerRect().top;
  }
}

// 复制 reading-list 的两种算法（针对桩对象），保持读写顺序完全一致
function naiveRound(reader, changes, oldHeights) {
  reader.meter.run(() => {
    reader.dataset_round = (reader.dataset_round ?? 0) + 1;
    reader.meter.invalidate();
    const start = reader.anchorOffset();
    for (const { pid, newHeight } of changes) {
      reader.setHeight(pid, newHeight);
      const measured = reader.rect(reader.els.get(pid)).height;
      if (pid < reader.anchorId) {
        const delta = measured - oldHeights.get(pid);
        const cur = reader.scrollTop;
        reader.scrollTop = cur + delta;
        void reader.scrollTop; // 回读
      }
    }
    const end = reader.anchorOffset();
    return { start, end };
  });
}

function batchedRound(reader, changes) {
  let start;
  let end;
  reader.meter.run(() => {
    reader.dataset_round = (reader.dataset_round ?? 0) + 1;
    reader.meter.invalidate();
    start = reader.anchorOffset();

    const oldHeights = new Map();
    for (const { pid } of changes) oldHeights.set(pid, reader.rect(reader.els.get(pid)).height);

    for (const { pid, newHeight } of changes) reader.setHeight(pid, newHeight);

    const newHeights = new Map();
    for (const { pid } of changes) newHeights.set(pid, reader.rect(reader.els.get(pid)).height);

    let totalDelta = 0;
    for (const { pid } of changes) {
      if (pid < reader.anchorId) totalDelta += newHeights.get(pid) - oldHeights.get(pid);
    }
    if (totalDelta !== 0) {
      const cur = reader.scrollTop;
      reader.scrollTop = cur + totalDelta;
    }
    end = reader.anchorOffset();
  });
  return { start, end };
}

function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function makeChanges(reader, n, area, rng) {
  const pool = [];
  for (let pid = 1; pid <= reader.count; pid += 1) {
    if (area === 'above' && pid < reader.anchorId) pool.push(pid);
    if (area === 'below' && pid > reader.anchorId) pool.push(pid);
    if (area === 'mixed' && pid !== reader.anchorId) pool.push(pid);
  }
  const picked = pool.slice(0, n);
  return picked.map((pid) => {
    const cur = reader.rect(reader.els.get(pid)).height;
    const target = Math.max(24, cur + (rng() < 0.5 ? -1 : 1) * (20 + rng() * 60));
    return { pid, newHeight: Math.round(target * 100) / 100 };
  });
}

// ---- 场景 1：朴素 32 段上方 -> 恰好 65 ----
{
  const reader = new StubReader(80, 50, mulberry32(1));
  reader.scrollTop = 5000;
  const rng = mulberry32(2);
  const changes = makeChanges(reader, 32, 'above', rng);
  const oldHeights = new Map(changes.map((c) => [c.pid, reader.rect(reader.els.get(c.pid)).height]));
  const { start, end } = naiveRound(reader, changes);
  check('朴素 32 段布局次数 = 65', reader.meter.count === 65, `实测 ${reader.meter.count}`);
  check('朴素模式锚点偏移 ≤1px', Math.abs(end - start) <= 1, `drift=${end - start}`);
}

// ---- 场景 2：批处理 n=1..45 上方 -> 恒定 3 次、偏移 ≤1px ----
{
  const reader = new StubReader(80, 50, mulberry32(3));
  reader.scrollTop = 5000;
  const counts = new Set();
  let worstDrift = 0;
  for (let n = 1; n <= 45; n += 1) {
    const changes = makeChanges(reader, n, 'above', mulberry32(100 + n));
    const { start, end } = batchedRound(reader, changes);
    counts.add(reader.meter.count);
    worstDrift = Math.max(worstDrift, Math.abs(end - start));
  }
  check('批处理 n=1→45 布局次数恒为 3', counts.size === 1 && [...counts][0] === 3,
    `取值集合 {${[...counts].join(',')}}`);
  check('批处理 45 轮最差锚点偏移 ≤1px', worstDrift <= 1, `worst=${Math.round(worstDrift * 100) / 100}px`);
}

// ---- 场景 3：朴素 1..45 严格 2n+1 ----
{
  const reader = new StubReader(80, 50, mulberry32(4));
  reader.scrollTop = 5000;
  let ok = true;
  let last = 0;
  for (let n = 1; n <= 45; n += 1) {
    const changes = makeChanges(reader, n, 'above', mulberry32(200 + n));
    const oldHeights = new Map(changes.map((c) => [c.pid, reader.rect(reader.els.get(c.pid)).height]));
    naiveRound(reader, changes);
    last = reader.meter.count;
    if (reader.meter.count !== 2 * n + 1) { ok = false; break; }
  }
  check('朴素 n=1→45 严格符合 2n+1', ok, `n=45 时 ${last}（期望 91）`);
}

// ---- 场景 4：混合区域批处理偏移稳定 ----
{
  const reader = new StubReader(80, 50, mulberry32(5));
  reader.scrollTop = 4000;
  const changes = makeChanges(reader, 30, 'mixed', mulberry32(6));
  const { start, end } = batchedRound(reader, changes);
  check('混合 30 段批处理锚点偏移 ≤1px', Math.abs(end - start) <= 1, `drift=${end - start}`);
  check('混合 30 段批处理布局 ≤6', reader.meter.count <= 6, `实测 ${reader.meter.count}`);
}

// ---- 场景 5：下方段落变化不移动锚点 ----
{
  const reader = new StubReader(80, 50, mulberry32(7));
  reader.scrollTop = 3000;
  const changes = makeChanges(reader, 20, 'below', mulberry32(8));
  const { start, end } = batchedRound(reader, changes);
  check('仅下方变更锚点零偏移', Math.abs(end - start) <= 1, `drift=${end - start}`);
}

// ---- 场景 6：空变更集 ----
{
  const reader = new StubReader(80, 50, mulberry32(9));
  reader.scrollTop = 3000;
  const { start, end } = batchedRound(reader, []);
  check('空变更集布局 ≤2', reader.meter.count <= 2, `实测 ${reader.meter.count}`);
  check('空变更集锚点不动', Math.abs(end - start) <= 1, `drift=${end - start}`);
}

// ---- 场景 7：触界不出现负滚动 ----
{
  const reader = new StubReader(80, 50, mulberry32(10));
  reader.scrollTop = 8;
  const changes = makeChanges(reader, 18, 'above', mulberry32(11))
    .map((c) => ({ pid: c.pid, newHeight: Math.max(24, c.newHeight - 260) }));
  batchedRound(reader, changes);
  check('触界收缩后滚动位置非负', reader.scrollTop >= 0, `scrollTop=${reader.scrollTop}`);
}

console.log(failures === 0 ? '\n全部 Node 冒烟断言通过' : `\n${failures} 项断言失败`);
process.exit(failures === 0 ? 0 : 1);
