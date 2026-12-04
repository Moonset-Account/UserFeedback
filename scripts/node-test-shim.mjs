// scripts/node-test-shim.mjs
// node:test 的最小本地实现，仅覆盖本仓库测试用到的 test/describe/beforeEach。
// 执行由 run-tests-v16-shim.mjs 驱动；断言仍由 node:assert/strict 提供。

const suites = [];
let current = null;
const rootBefore = [];

export function describe(name, fn) {
  const suite = { name, tests: [], beforeEach: [] };
  suites.push(suite);
  const prev = current;
  current = suite;
  fn();
  current = prev;
}

export function beforeEach(fn) {
  (current ? current.beforeEach : rootBefore).push(fn);
}

export function test(name, fn) {
  if (!current) {
    let root = suites.find((s) => s.name === '(root)');
    if (!root) {
      root = { name: '(root)', tests: [], beforeEach: rootBefore };
      suites.push(root);
    }
    root.tests.push({ name, fn });
  } else {
    current.tests.push({ name, fn });
  }
}

export async function runAll() {
  let passed = 0;
  let failed = 0;
  for (const suite of suites) {
    console.log(`\n# ${suite.name}`);
    for (const t of suite.tests) {
      for (const hook of suite.beforeEach) await hook();
      try {
        await t.fn();
        passed += 1;
        console.log(`  ok - ${t.name}`);
      } catch (err) {
        failed += 1;
        console.log(`  FAIL - ${t.name}`);
        console.log(
          String(err && err.stack ? err.stack : err)
            .split('\n')
            .map((l) => `    ${l}`)
            .join('\n'),
        );
      }
    }
  }
  console.log(`\n${passed} passed, ${failed} failed`);
  return failed;
}

export const _suites = suites;
