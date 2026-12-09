// tests/harness.js
// 零依赖最小测试框架，同时可在 Node（node --test 风格的自写 runner）与浏览器中运行。

export class TestRunner {
  constructor(name) {
    this.name = name;
    this.suites = [];
    this.current = null;
  }

  suite(name, fn) {
    const suite = { name, tests: [] };
    this.suites.push(suite);
    this.current = suite;
    fn();
    this.current = null;
  }

  test(name, fn) {
    if (!this.current) throw new Error('test() 必须在 suite() 内调用');
    this.current.tests.push({ name, fn });
  }

  async run() {
    const results = [];
    for (const suite of this.suites) {
      for (const t of suite.tests) {
        const started = performance.now();
        try {
          await t.fn();
          results.push({ suite: suite.name, name: t.name, ok: true, ms: performance.now() - started });
        } catch (err) {
          results.push({
            suite: suite.name,
            name: t.name,
            ok: false,
            ms: performance.now() - started,
            error: err && err.stack ? err.stack : String(err),
          });
        }
      }
    }
    return results;
  }
}

export function assert(cond, message) {
  if (!cond) throw new Error(message || '断言失败');
}

export function assertEqual(actual, expected, message) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) {
    throw new Error(`${message || '值不相等'}\n  期望: ${e}\n  实际: ${a}`);
  }
}

export function assertLessEqual(actual, limit, message) {
  if (!(actual <= limit)) {
    throw new Error(`${message || '超出上限'}: 实际 ${actual} > 上限 ${limit}`);
  }
}

/** 统计一段被调用代码真正读取了帧缓冲区的哪些偏移（用于证明“只读本帧”）。 */
export function makeTrackedFrame(frame) {
  const reads = new Set();
  const trackedData = new Proxy(frame.data, {
    get(buf, p) {
      if (p === 'subarray') {
        return (start, end) => {
          for (let i = start; i < end; i++) reads.add(i);
          return buf.subarray(start, end);
        };
      }
      const value = Reflect.get(buf, p);
      return typeof value === 'function' ? value.bind(buf) : value;
    },
  });
  const tracked = new Proxy(frame, {
    get(target, prop) {
      if (prop === 'data') return trackedData;
      return target[prop];
    },
  });
  return { tracked, reads };
}
