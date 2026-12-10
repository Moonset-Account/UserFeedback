/**
 * node --test 入口：把共享套件中的每条检查注册为真实 node:test 用例。
 * 运行：npm test  或  node --test tests/node.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { checks } from './suite.js';

for (const check of checks) {
  test(check.name, (t) => {
    const detail = check.run();
    t.diagnostic?.(detail);
    // run() 正常返回即通过；抛错会被 node:test 捕获为失败。
    assert.ok(typeof detail === 'string' && detail.length > 0, '检查应返回核验说明');
  });
}
