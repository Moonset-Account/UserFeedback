import test from 'node:test';
import assert from 'node:assert/strict';

import { runVerify } from '../tools/verify-core.mjs';

test('一键验收脚本：真实浏览器走完题面场景并全部通过', async () => {
  const lines = [];
  const { results, failures } = await runVerify({
    log: (line) => lines.push(line),
  });
  console.log(lines.join('\n'));

  // 失败时把可读日志带进断言消息，便于定位
  const rendered = lines.join('\n');
  assert.equal(failures, 0, `验收有失败项：\n${rendered}`);
  assert.ok(results.length >= 10, `检查项过少：${results.length}\n${rendered}`);
  assert.ok(
    results.some((r) => r.label.includes('零块请求')),
    '应覆盖首屏零块请求',
  );
  assert.ok(
    results.some((r) => r.label.includes('8192')),
    '应覆盖 8192 字节上限',
  );
  assert.equal(
    results.filter((r) => !r.ok).length,
    0,
    results
      .filter((r) => !r.ok)
      .map((r) => r.label)
      .join('\n'),
  );
});
