// anim-pack.mjs — 自包含字幕动效内核（体积约 3KiB，按需动态加载）。
// 入口页面不静态引用本文件；只有普通模式第一次真正需要播放时才会下载。
const clamp = (v, lo = 0, hi = 1) => (v < lo ? lo : v > hi ? hi : v);
const isFn = (v) => typeof v === 'function';

// 缓动仅依赖时间参数，纯函数，便于确定性测试。
export function easeInOut(t) {
  return t < 0.5 ? 2 * t * t : 1 - ((-2 * t + 2) ** 2) / 2;
}

/**
 * 创建一个可中断、可反向的淡变引擎。
 * 所有环境相关能力（帧调度、时钟、透明度读写）均注入，Node 与浏览器通用。
 */
export function createFadeEngine(options = {}) {
  const g = globalThis;
  const raf = options.requestFrame ?? g.requestAnimationFrame?.bind(g);
  const caf = options.cancelFrame ?? g.cancelAnimationFrame?.bind(g);
  const now = options.now ?? (() => (g.performance ? g.performance.now() : Date.now()));
  const read = options.getOpacity;
  const write = options.setOpacity;
  if (!isFn(read) || !isFn(write)) {
    throw new Error('createFadeEngine: 需要 getOpacity / setOpacity');
  }
  if (!isFn(raf)) throw new Error('createFadeEngine: 需要 requestFrame');

  let job = null;

  /** 终止当前渐变并结算其 Promise（以调用瞬间的实际透明度 resolve） */
  function stopCurrent() {
    if (!job) return;
    if (isFn(caf)) caf(job.rafId);
    const old = job;
    job = null;
    old.resolve(read());
  }

  /**
   * 淡变到目标透明度。
   * 中断安全：新渐变始终从调用瞬间读到的“实际透明度”起步，首个输出值
   * 与中断前完全相等，因此反向播放不存在跳变（中断瞬间跳变量为 0）。
   * @returns {Promise<number>} 结束时 resolve 目标透明度
   */
  function fadeTo(target, duration = 220, easing = easeInOut) {
    const goal = clamp(Number(target));
    const from = clamp(read()); // 中断瞬间的实际透明度
    stopCurrent(); // 先结算旧渐变：其 Promise 以当前实际透明度 resolve
    if (duration <= 0) {
      write(goal); // 即时路径（减少动态效果 / 零时长）
      return Promise.resolve(goal);
    }
    const start = now();
    write(from); // 首帧输出 == 实际值，保证同步观测跳变为 0
    return new Promise((resolve) => {
      const current = { rafId: 0, resolve };
      const frame = (t) => {
        if (job !== current) return; // 已被更新的渐变取代（stopCurrent 已结算）
        const p = clamp((t - start) / duration);
        write(clamp(from + (goal - from) * easing(p)));
        if (p >= 1) {
          job = null;
          resolve(goal);
        } else {
          current.rafId = raf(frame);
        }
      };
      job = current;
      current.rafId = raf(frame);
    });
  }

  return {
    fadeTo,
    cancel: stopCurrent,
    get opacity() {
      return read();
    },
    get running() {
      return job !== null;
    },
  };
}

export { clamp };
