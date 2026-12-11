/**
 * Node 侧确定性单元测试所需的最小 DOM 替身。
 * 不用第三方库：只实现本示例运行时会碰到的 API。
 */

export class FakeElement {
  constructor(name = 'element') {
    this.name = name;
    this.style = {};
    this.rect = { width: 0, height: 0 };
    this.observers = new Set();
  }
  set padding(value) {
    this.style.padding = value;
  }
  get padding() {
    return this.style.padding;
  }
  setBox(width, height) {
    this.rect = { width, height };
  }
  getBoundingClientRect() {
    return {
      x: 0,
      y: 0,
      top: 0,
      left: 0,
      width: this.rect.width,
      height: this.rect.height,
      right: this.rect.width,
      bottom: this.rect.height,
    };
  }
}

/**
 * 一个可手动推进的帧时钟：requestAnimationFrame 回调排入队列，
 * 由测试显式调用 tick() 执行，帧内发生的所有变化都归入同一帧。
 */
export class FakeRaf {
  constructor() {
    this.queue = new Map();
    this.nextId = 1;
    this.time = 0;
  }
  request = (cb) => {
    const id = this.nextId++;
    this.queue.set(id, cb);
    return id;
  };
  cancel = (id) => {
    this.queue.delete(id);
  };
  tick(dt = 16.67) {
    this.time += dt;
    const pending = [...this.queue.entries()];
    this.queue.clear();
    for (const [, cb] of pending) cb(this.time);
    return pending.length;
  }
  get pendingCount() {
    return this.queue.size;
  }
}

export class FakeResizeObserver {
  constructor() {
    this.targets = new Set();
  }
  observe(el) {
    this.targets.add(el);
    el.observers.add(this);
  }
  disconnect() {
    for (const el of this.targets) el.observers.delete(this);
    this.targets.clear();
  }
  trigger(el) {
    if (this.targets.has(el)) this.observersCallback?.(el);
  }
}
