// tests/_shims/node-test.mjs
//
// 仅用于本机默认 Node（v16，无内置 node:test）时的离线兼容垫片。
// 在 Node >= 18（含题目要求的 v24.15.0）上请直接使用原生 runner：
//   node --test tests/*.test.mjs
// 原生 runner 不会加载本文件。零依赖、不访问任何外部资源。
let passed = 0;
let failed = 0;
const failures = [];
const suiteStack = [];

export function test(name, fn) {
  const label = [...suiteStack, name].join(' > ');
  try {
    const maybe = fn();
    if (maybe && typeof maybe.then === 'function') {
      return maybe.then(
        () => {
          passed += 1;
          console.log(`ok - ${label}`);
        },
        (err) => {
          failed += 1;
          failures.push({ label, err });
          console.log(`not ok - ${label}`);
        }
      );
    }
    passed += 1;
    console.log(`ok - ${label}`);
  } catch (err) {
    failed += 1;
    failures.push({ label, err });
    console.log(`not ok - ${label}`);
  }
}

test.describe = (name, fn) => {
  suiteStack.push(name);
  fn();
  suiteStack.pop();
};
test.before = () => {};
test.after = () => {};
test.beforeEach = () => {};
test.afterEach = () => {};

export async function __report() {
  await new Promise((r) => setTimeout(r, 0));
  console.log(`\n# tests ${passed + failed}`);
  console.log(`# pass ${passed}`);
  console.log(`# fail ${failed}`);
  for (const { label, err } of failures) {
    console.log(`\n[FAIL] ${label}\n${err && err.stack ? err.stack : err}`);
  }
  if (failed > 0) {
    process.exitCode = 1;
  }
}

export default { test };
