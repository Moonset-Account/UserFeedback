/**
 * 把真实 Chrome E2E 套件接入 node:test 运行器（`node --test`）。
 * 直接运行 `node tests/browser/e2e.mjs [api|static|both]` 也是等价的独立入口。
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';

import { runE2E } from './e2e.mjs';

test('Chrome 端到端：两张图版访问、零未选请求、竞态、边界与性能', { timeout: 300000 }, async () => {
  const modes = (process.env.E2E_MODES || 'api,static').split(',').map((s) => s.trim()).filter(Boolean);
  const result = await runE2E(modes);
  if (result.skipped) {
    // 环境中没有 Chrome 时不算逻辑失败：单元/服务端测试已覆盖核心，CI 可设置 CHROME_BIN。
    assert.ok(true, 'Chrome 不可用，E2E 跳过');
    return;
  }
  assert.equal(result.fail, 0, `E2E 存在失败断言: ${JSON.stringify(result.failures, null, 2)}`);
  assert.ok(result.pass >= 30, `E2E 断言数量异常偏少: ${result.pass}`);
});
