// 直接运行共享套件定义（与 tests.html 同一套用例），带 --expose-gc 时 D3 会真正强制 GC 验证回收。
// 运行：node --expose-gc tests/run-suites.mjs  （或 npm run suites）
import { runSuites } from '../js/test/harness.js';
import { suiteDefs } from '../js/test/suites.js';

const summary = await runSuites(suiteDefs, {
  onResult: (r) => {
    const icon = r.status === 'pass' ? 'PASS' : 'FAIL';
    const gcNote = r.name.includes('WeakRef') ? ` [gc=${typeof globalThis.gc === 'function' ? 'on' : 'off'}]` : '';
    console.log(`${icon}  [${r.group}] ${r.name} (${r.ms}ms)${gcNote}`);
    if (r.status === 'fail') {
      console.error(`       └─ ${r.error.message}`);
    }
  },
});

console.log('');
console.log(`结果：${summary.passed}/${summary.total} 通过，${summary.failed} 失败，耗时 ${summary.durationMs}ms`);
if (summary.failed > 0) process.exit(1);
