'use strict';
// 通过 node:test 运行 Python Playwright 真实浏览器核验。
// 直接执行 `python3 tests/browser_check.py` 也可以；这里纳入 `node --test` 统一入口。
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { execFileSync } = require('node:child_process');

test('Python Playwright：真实 Chromium 画布与绘制预算核验', (t) => {
  const script = path.join(__dirname, 'browser_check.py');
  let stdout = '';
  try {
    stdout = execFileSync('python3', [script], {
      cwd: path.resolve(__dirname, '..'),
      encoding: 'utf8',
      timeout: 240000,
      env: Object.assign({}, process.env, { BROWSER_PORT: process.env.BROWSER_PORT || '8142' })
    });
    process.stdout.write(stdout);
  } catch (e) {
    const out = (e.stdout && e.stdout.toString()) || '';
    const err = (e.stderr && e.stderr.toString()) || '';
    if (out) process.stdout.write(out);
    if (err) process.stderr.write(err);
    // 退出码 2 = 本机缺少 Playwright/浏览器，记为跳过而非失败
    if (e.status === 2) {
      t.skip('Python Playwright/浏览器不可用：' + (out || err).split('\n').slice(-3).join(' '));
      return;
    }
    assert.fail('Python 浏览器核验未通过（exit=' + e.status + '）：\n' + (out || err).slice(-2000));
  }
  assert.match(stdout, /结果：PASS/);
  assert.ok(stdout.includes('verify.html 套件：'));
});
