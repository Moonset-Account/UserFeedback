// dom-shim.mjs — 零依赖的最小 DOM / 帧调度垫片，仅供本地确定性测试使用。
export function createFakeElement() {
  return { style: {}, textContent: '' };
}

export function createMatchMedia(matches = false) {
  let current = matches;
  const fn = (query) => ({ matches: current, media: query, addListener() {}, removeListener() {} });
  fn.setMatches = (v) => {
    current = Boolean(v);
  };
  return fn;
}

/** 手动控制的 requestAnimationFrame 时钟：时间不流动，直到测试主动 tick */
export function createManualRaf(startTime = 1000) {
  const pending = new Map();
  let nextId = 1;
  let t = startTime;
  let frameCount = 0;

  return {
    now: () => t,
    raf(cb) {
      const id = nextId++;
      pending.set(id, cb);
      frameCount++;
      return id;
    },
    caf(id) {
      pending.delete(id);
    },
    /** 推进 delta 毫秒，并把推进前已排队的帧回调各执行一次 */
    tick(delta) {
      t += delta;
      const jobs = [...pending.entries()];
      pending.clear();
      for (const [, cb] of jobs) cb(t);
    },
    /** 当前时钟读数（引擎的 now() 即此值） */
    get time() {
      return t;
    },
    /** 按固定时间片推进，直到队列为空或达到安全轮数（防止 rAF 自调度死循环） */
    flush(rounds = 200, stepMs = 16) {
      let n = 0;
      while (pending.size > 0 && n < rounds) {
        this.tick(stepMs);
        n++;
      }
      return n;
    },
    /**
     * 从当前时钟位置继续推进 durationMs（相对时长），让以 now() 为起点的
     * 在途渐变自然结束。注意调用前若已 tick 过，这里只补剩余时间差。
     */
    runFor(durationMs, stepMs = 16) {
      const target = t + durationMs;
      while (t < target) {
        this.tick(stepMs);
      }
    },
    get pendingCount() {
      return pending.size;
    },
    get frameCount() {
      return frameCount;
    },
  };
}

/** 把手动时钟安装为全局 rAF / performance（每个 node --test 文件独立进程） */
export function installManualGlobals(timers) {
  globalThis.requestAnimationFrame = (cb) => timers.raf(cb);
  globalThis.cancelAnimationFrame = (id) => timers.caf(id);
  globalThis.performance = { now: () => timers.now() };
}
