// 将 tests/e2e/run-e2e.mjs 的真实浏览器核验包装为 node:test 用例，
// 这样 `node --test tests/e2e/browser.test.mjs` 与 `bash scripts/verify.sh` 都能执行同一套核验。
// 需要本机 Chrome（可用 CHROME_BIN 指定）；无 Chrome 时 runE2E 会把环境启动记为失败，
// 独立运行器与 verify.sh 会以非零码退出并打印原因。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { runE2E } from './run-e2e.mjs';

test('真实 Chrome E2E：首屏零刻度请求、首次点击即时就绪、面板刻度/标签准确且脚本仅下载一次、边界与反例对照全部通过', async () => {
  const { checks, failed } = await runE2E({
    log: (line) => {
      // node:test 会捕获子输出；默认仍打印到当前进程 stdout，便于 CI 日志查看。
      process.stdout.write(`${line}\n`);
    },
  });

  assert.ok(checks.length >= 12, `E2E 检查项应至少 12 项，实际 ${checks.length}`);
  if (failed.length > 0) {
    const detail = failed.map((item) => `  - ${item.name}: ${item.error}`).join('\n');
    assert.fail(`E2E 有 ${failed.length} 项失败：\n${detail}`);
  }
});
