// 最小 DOM/布局模拟层（无第三方依赖）。
// 仅实现 src/dial.js 与浏览器测试用例实际使用的 API，并给出确定性的
// 布局语义：
//  - getBoundingClientRect 按 left/top/margin 与父盘当前 rotate 角度做真实二维旋转；
//  - requestAnimationFrame 为手动驱动的帧队列，保证“每帧一次写入”可精确观测；
//  - focus/activeElement 语义与浏览器一致（transform 不会移动焦点）。
//
// 注意：这是控制器逻辑测试；真实像素布局/合成由 tests/browser-tests.html 在 Chrome 中核验。

export class MockElement {
  constructor(tagName = 'div') {
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.parentElement = null;
    this.className = '';
    this.dataset = {};
    this.attributes = {};
    this.style = new MockStyle();
    this.textContent = '';
    this.tabIndex = tagName === 'button' ? 0 : -1;
    this.type = '';
    this._listeners = new Map();
  }

  appendChild(child) {
    child.parentElement = this;
    this.children.push(child);
    return child;
  }

  remove() {
    if (this.parentElement) {
      const i = this.parentElement.children.indexOf(this);
      if (i >= 0) this.parentElement.children.splice(i, 1);
      this.parentElement = null;
    }
  }

  closest(selector) {
    let el = this;
    const cls = selector.replace(/^\./, '');
    while (el) {
      if (el.className && el.className.split(/\s+/).includes(cls)) return el;
      el = el.parentElement;
    }
    return null;
  }

  get classList() {
    const self = this;
    return {
      contains: (c) => self.className.split(/\s+/).filter(Boolean).includes(c),
    };
  }

  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }

  addEventListener(type, fn) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(fn);
  }

  dispatch(event) {
    event.target = event.target || this;
    const fns = this._listeners.get(event.type) || [];
    for (const fn of fns) fn(event);
    // 冒泡
    if (event.bubbles && this.parentElement) this.parentElement.dispatch(event);
  }

  get localLayout() {
    const w = parsePx(this.style.width) || 22;
    const h = parsePx(this.style.height) || 22;
    const left = parsePx(this.style.left) ?? 0;
    const top = parsePx(this.style.top) ?? 0;
    const ml = parsePx(this.style.marginLeft) ?? 0;
    const mt = parsePx(this.style.marginTop) ?? 0;
    return { x: left + ml + w / 2, y: top + mt + h / 2, w, h };
  }

  getBoundingClientRect() {
    // 沿父链累乘旋转，根节点位于 (0,0)
    let x = this.localLayout.x;
    let y = this.localLayout.y;
    let el = this.parentElement;
    while (el && el instanceof MockElement) {
      const rot = el.style.rotateDeg;
      if (rot) {
        const rad = (rot * Math.PI) / 180;
        const cx = (parsePx(el.style.width) || 0) / 2;
        const cy = (parsePx(el.style.height) || 0) / 2;
        const dx = x - cx;
        const dy = y - cy;
        x = cx + dx * Math.cos(rad) - dy * Math.sin(rad);
        y = cy + dx * Math.sin(rad) + dy * Math.cos(rad);
      }
      el = el.parentElement;
    }
    const { w, h } = this.localLayout;
    return { left: x - w / 2, top: y - h / 2, width: w, height: h,
      right: x + w / 2, bottom: y + h / 2 };
  }

  focus() { activeElement = this; }
}

function parsePx(v) {
  if (v == null || v === '') return null;
  if (typeof v === 'number') return v;
  const m = /^(-?\d+(?:\.\d+)?)px$/.exec(v);
  return m ? Number(m[1]) : null;
}

export class MockStyle {
  constructor() { this._props = new Map(); this.rotateDeg = 0; }
  set transform(v) {
    this._props.set('transform', v);
    const m = /rotate\((-?\d+(?:\.\d+)?)deg\)/.exec(v || '');
    this.rotateDeg = m ? Number(m[1]) : 0;
  }
  get transform() { return this._props.get('transform') || ''; }
  set left(v) { this._props.set('left', v); }
  get left() { return this._props.get('left') || ''; }
  set top(v) { this._props.set('top', v); }
  get top() { return this._props.get('top') || ''; }
  set width(v) { this._props.set('width', v); }
  get width() { return this._props.get('width') || ''; }
  set height(v) { this._props.set('height', v); }
  get height() { return this._props.get('height') || ''; }
  set marginLeft(v) { this._props.set('marginLeft', v); }
  get marginLeft() { return this._props.get('marginLeft') || ''; }
  set marginTop(v) { this._props.set('marginTop', v); }
  get marginTop() { return this._props.get('marginTop') || ''; }
}

export let activeElement = null;

const frameQueue = [];
export function requestAnimationFrame(fn) {
  frameQueue.push(fn);
  ensurePumpRunning();
  return frameQueue.length;
}
export function cancelAnimationFrame() { frameQueue.length = 0; stopPump(); }

/** 推进 n 个动画帧，执行队列中的 rAF 回调（每个回调对应真实浏览器的一帧）。 */
export async function advanceFrames(n = 1) {
  stopPump();
  for (let f = 0; f < n; f++) {
    const jobs = frameQueue.splice(0, frameQueue.length);
    // 回调必须先整体返回，再让出微任务，flush() 中 resolve 的等待者才能继续
    for (const job of jobs) job(performance.now());
    await Promise.resolve();
    await Promise.resolve();
  }
  if (frameQueue.length) ensurePumpRunning();
}

// 自动帧泵：模拟浏览器在没有测试手动控制时持续运行 rAF。
// 用微任务批量排空队列，每一批对应一个动画帧；队列为空时自动停止。
let pumpRunning = false;
function ensurePumpRunning() {
  if (pumpRunning) return;
  pumpRunning = true;
  queueMicrotask(pump);
}
function stopPump() { pumpRunning = false; }
async function pump() {
  while (pumpRunning) {
    if (!frameQueue.length) { pumpRunning = false; return; }
    const jobs = frameQueue.splice(0, frameQueue.length);
    for (const job of jobs) job(performance.now());
    await Promise.resolve();
  }
}

export function makeDocument() {
  activeElement = null;
  return {
    createElement: (tag) => new MockElement(tag),
    get activeElement() { return activeElement; },
    body: new MockElement('body'),
  };
}

export class MockMouseEvent {
  constructor(type, init = {}) {
    this.type = type;
    this.bubbles = init.bubbles ?? false;
    this.clientX = init.clientX ?? 0;
    this.clientY = init.clientY ?? 0;
    this.target = null;
  }
}
