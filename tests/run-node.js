// tests/run-node.js
// Node 入口：补齐浏览器全局对象后运行同一套测试。
// 用法：node tests/run-node.js

// Node 18+ 提供 performance；ImageData 在 Node 18+ 全局可用，这里再加兜底。
if (typeof globalThis.performance === 'undefined') {
  const { performance } = await import('node:perf_hooks');
  globalThis.performance = performance;
}
if (typeof globalThis.ImageData === 'undefined') {
  globalThis.ImageData = class ImageData {
    constructor(arg0, arg1, arg2) {
      if (arg0 instanceof Uint8ClampedArray) {
        this.data = arg0;
        this.width = arg1;
        this.height = arg2;
      } else {
        this.width = arg0;
        this.height = arg1;
        this.data = new Uint8ClampedArray(arg0 * arg1 * 4);
      }
    }
  };
}

const { buildSuite } = await import('./suite.js');

const runner = buildSuite();
const results = await runner.run();

let pass = 0;
let fail = 0;
let lastSuite = '';
for (const r of results) {
  if (r.suite !== lastSuite) {
    console.log(`\n■ ${r.suite}`);
    lastSuite = r.suite;
  }
  if (r.ok) {
    pass++;
    console.log(`  ✓ ${r.name} (${r.ms.toFixed(2)}ms)`);
  } else {
    fail++;
    console.log(`  ✗ ${r.name}\n${r.error.split('\n').map((l) => '      ' + l).join('\n')}`);
  }
}

const total = results.length;
console.log(`\n========================================`);
console.log(`通过 ${pass}/${total}，失败 ${fail}`);
if (fail > 0) process.exitCode = 1;
