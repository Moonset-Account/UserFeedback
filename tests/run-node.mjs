/**
 * Node 命令行核验入口：node tests/run-node.mjs
 * 零依赖，仅使用 Node 内置能力（Node >= 16 即可）。
 */
import { createHarness } from './harness.js';
import { registerSuite } from './suite.js';

async function main() {
  const h = createHarness();
  registerSuite(h);

  const report = await h.run();

  console.log('');
  console.log('============================================================');
  console.log(' 批量像素取样器 · 共享测试套件（Node 内存画面 oracle）');
  console.log('============================================================');
  for (const r of report.results) {
    const mark = r.ok ? 'PASS' : 'FAIL';
    console.log(`[${mark}] ${r.name} (${r.ms}ms)`);
    if (!r.ok) {
      console.log(`       ${r.error}`);
      if (r.stack) {
        console.log(
          r.stack
            .split('\n')
            .slice(1, 4)
            .map((line) => `       ${line.trim()}`)
            .join('\n')
        );
      }
    }
  }
  console.log('------------------------------------------------------------');
  console.log(` 合计 ${report.total} 项：通过 ${report.pass}，失败 ${report.fail}`);
  console.log('============================================================');
  console.log('');

  process.exitCode = report.fail === 0 ? 0 : 1;
}

main().catch((err) => {
  console.error('测试运行器自身发生异常：', err);
  process.exitCode = 1;
});
