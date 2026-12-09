// harness.js —— 零依赖小型测试框架，同时可在浏览器与 Node 中运行。

export class AssertionError extends Error {}

export function assert(condition, message) {
  if (!condition) throw new AssertionError(message || '断言失败');
}

export function assertEqual(actual, expected, message) {
  if (!Object.is(actual, expected)) {
    throw new AssertionError(
      `${message || 'assertEqual 失败'}\n  期望: ${String(expected)}\n  实际: ${String(actual)}`,
    );
  }
}

export function assertDeepEqual(actual, expected, message) {
  const a = JSON.stringify(actual);
  const b = JSON.stringify(expected);
  if (a !== b) {
    throw new AssertionError(`${message || 'assertDeepEqual 失败'}\n  期望: ${b}\n  实际: ${a}`);
  }
}

export async function assertRejects(promiseFn, ErrorCtor, message) {
  let threw = false;
  let caught;
  try {
    await promiseFn();
  } catch (err) {
    threw = true;
    caught = err;
  }
  if (!threw) throw new AssertionError(`${message || '预期抛错但未抛错'}`);
  if (ErrorCtor && !(caught instanceof ErrorCtor)) {
    throw new AssertionError(
      `${message || '错误类型不符'}：期望 ${ErrorCtor.name}，实际 ${caught.constructor.name}: ${caught.message}`,
    );
  }
  return caught;
}

export function createRunner() {
  const groups = [];
  let current = null;

  function describe(name, fn) {
    current = { name, cases: [] };
    groups.push(current);
    fn();
    current = null;
  }

  function it(name, fn) {
    if (!current) throw new Error('it() 必须在 describe() 内调用');
    current.cases.push({ name, fn });
  }

  async function run(onCase) {
    const results = [];
    for (const group of groups) {
      for (const c of group.cases) {
        const startedAt = performance.now();
        const entry = { group: group.name, name: c.name, ok: false, error: null, elapsedMs: 0 };
        try {
          await c.fn();
          entry.ok = true;
        } catch (err) {
          entry.error = err;
        }
        entry.elapsedMs = performance.now() - startedAt;
        results.push(entry);
        if (onCase) onCase(entry);
      }
    }
    return results;
  }

  return { describe, it, run, groups };
}

// 浏览器与 Node 均提供 performance.now；Node 18+ 全局可用。
