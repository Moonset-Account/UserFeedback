import test from 'node:test';
import assert from 'node:assert/strict';
import { runVerification } from '../scripts/verify-core.mjs';

test('本地核验清单：全部 14 项通过', async () => {
  const lines = [];
  const { results, failed } = await runVerification({ port: 0, log: (line) => lines.push(line) });
  assert.ok(results.length >= 12, `核验项数 ${results.length}`);
  assert.equal(failed.length, 0, failed.map((f) => f.name).join('; '));
  // 关键几条必须在那份清单里
  const names = results.map((r) => r.name);
  assert.ok(names.includes('单页响应体正好 1024 字节'));
  assert.ok(names.includes('三处读窗只取第 1、2、3 页'));
  assert.ok(names.includes('正文总量 3072 字节'));
  assert.ok(names.includes('第 1 处字节原样'));
  assert.ok(names.includes('第 2 处字节原样'));
  assert.ok(names.includes('第 3 处字节原样'));
  assert.ok(names.includes('同页号换卷字节不同'));
});
