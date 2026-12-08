/**
 * 标准 node:test 适配器：把 tests/suite.mjs 的共享验收结果注册为 node:test 用例。
 *
 * 这样除了 `node scripts/run-tests.mjs`（含 exports/ 磁盘核验）与浏览器页面外，
 * 也可以用标准运行器执行同一套断言：
 *   node --test tests/core.test.mjs
 * （Node 18+ 内置 node:test；零第三方依赖。）
 *
 * 注意：断言本体只存在于 tests/suite.mjs，本文件不复制任何检查逻辑。
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';

import { runSuite } from './suite.mjs';

// runSuite() 是同步的：所有检查在模块加载时执行一次，结果被逐条注册为标准测试。
const suiteResult = runSuite();

for (const result of suiteResult.results) {
  test(result.name, () => {
    if (!result.ok) {
      assert.fail(result.message || '断言失败');
    }
    assert.ok(true);
  });
}

test(`共享套件汇总：${suiteResult.passed}/${suiteResult.total} 全部通过`, () => {
  assert.equal(suiteResult.failed, 0, `存在 ${suiteResult.failed} 个失败用例`);
  assert.equal(suiteResult.total, 19, '用例总数应为 19');
});
