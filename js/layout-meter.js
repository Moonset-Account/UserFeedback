/**
 * layout-meter.js —— 同步换宽批次内的“布局强制读取”仪表。
 *
 * 浏览器页面没有直接暴露原生 LayoutCount 的 API；本模块包装一组已知会
 * 强制同步布局（forced synchronous layout / layout thrashing）的 DOM 读取
 * 入口，统计被测量批次内的读取次数。每一次“写样式 → 读布局属性”的交错
 * 都可能迫使浏览器立即完成一次原生布局。
 *
 * 权威的“原生布局次数”由 test/cdp-layout-audit.mjs 通过 Chrome DevTools
 * Protocol 的 Performance.getMetrics()（LayoutCount）在真实 Chrome 中核验；
 * 本仪表是页面内可重复、零依赖的批次契约守卫：
 *   - 优化批处理在写阶段不做任何布局读取 → 计数 0；
 *   - 朴素逐行反例恰好产生 37 次 offsetWidth + 1 次 offsetHeight = 38。
 */

const WRAPPED_GETTERS = [
  { proto: 'HTMLElement', prop: 'offsetWidth', api: 'offsetWidth' },
  { proto: 'HTMLElement', prop: 'offsetHeight', api: 'offsetHeight' },
  { proto: 'HTMLElement', prop: 'offsetLeft', api: 'offsetLeft' },
  { proto: 'HTMLElement', prop: 'offsetTop', api: 'offsetTop' },
  { proto: 'Element', prop: 'clientWidth', api: 'clientWidth' },
  { proto: 'Element', prop: 'clientHeight', api: 'clientHeight' },
  { proto: 'Element', prop: 'clientLeft', api: 'clientLeft' },
  { proto: 'Element', prop: 'clientTop', api: 'clientTop' },
];

export function createLayoutReadMeter() {
  let installed = false;
  let measuring = false;
  /** @type {Map<string, number>} */
  const counts = new Map();

  function note(api) {
    if (!measuring) return;
    counts.set(api, (counts.get(api) ?? 0) + 1);
  }

  function install() {
    if (installed || typeof window === 'undefined') return;
    installed = true;

    for (const spec of WRAPPED_GETTERS) {
      const proto = window[spec.proto]?.prototype;
      if (!proto) continue;
      const descriptor = Object.getOwnPropertyDescriptor(proto, spec.prop);
      if (!descriptor || typeof descriptor.get !== 'function') continue;
      const originalGet = descriptor.get;
      Object.defineProperty(proto, spec.prop, {
        configurable: descriptor.configurable ?? true,
        enumerable: descriptor.enumerable ?? false,
        get() {
          note(spec.api);
          return originalGet.call(this);
        },
      });
    }

    const originalRect = Element.prototype.getBoundingClientRect;
    Element.prototype.getBoundingClientRect = function wrappedRect(...args) {
      note('getBoundingClientRect');
      return originalRect.apply(this, args);
    };

    const originalComputedStyle = window.getComputedStyle.bind(window);
    window.getComputedStyle = function wrappedComputedStyle(...args) {
      note('getComputedStyle');
      return originalComputedStyle(...args);
    };
  }

  /**
   * 在计量窗口内同步执行 fn。
   * @template T
   * @param {() => T} fn
   * @returns {{ result: T, counts: Record<string, number>, total: number }}
   */
  function measure(fn) {
    install();
    counts.clear();
    measuring = true;
    let result;
    let thrown;
    try {
      result = fn();
    } catch (error) {
      thrown = error;
    } finally {
      measuring = false;
    }
    const snapshot = Object.fromEntries(counts);
    const total = [...counts.values()].reduce((sum, n) => sum + n, 0);
    if (thrown) throw thrown;
    return { result, counts: snapshot, total };
  }

  return { measure, install };
}
