// tests/harness.js — 微型测试框架（Node 16 无 node:test，零依赖）。
const tests = [];

export function test(name, fn) {
  tests.push({ name: name, fn: fn });
}

export function assert(cond, msg) {
  if (!cond) throw new Error("断言失败: " + msg);
}

export function assertEqual(actual, expected, msg) {
  const a = JSON.stringify(actual);
  const b = JSON.stringify(expected);
  if (a !== b) {
    throw new Error("断言失败: " + msg + "\n  期望: " + b + "\n  实际: " + a);
  }
}

export async function runAll() {
  let pass = 0;
  let fail = 0;
  for (const t of tests) {
    try {
      await t.fn();
      pass += 1;
      console.log("ok   " + t.name);
    } catch (e) {
      fail += 1;
      console.error("FAIL " + t.name);
      console.error("  " + String((e && e.stack) || e).split("\n").join("\n  "));
    }
  }
  console.log("\n" + pass + " 通过, " + fail + " 失败");
  if (fail > 0) process.exit(1);
}
