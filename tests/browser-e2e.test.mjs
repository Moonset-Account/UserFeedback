/**
 * 端到端浏览器核验（作为 node:test 套件的一部分）：
 * 通过子进程运行 tests/run-headless.mjs —— 它会启动本地静态服务、
 * 查找本机 Chrome/Chromium/Edge、以无头模式执行 tests/browser-tests.html，
 * 并解析真实 DOM/Canvas 断言结果。
 *
 * 本机没有任何可用浏览器时，本测试诚实 skip（退出码 2 + “未找到 Chrome”），
 * 绝不伪造浏览器结果；此时可按 README 第 3.2 节人工打开自测页核验。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const harness = path.join(__dirname, 'run-headless.mjs');

test('无头浏览器：index.html?selftest=1 全部断言通过', { timeout: 240000 }, (t) => {
  const res = spawnSync(process.execPath, [harness], {
    cwd: path.resolve(__dirname, '..'),
    encoding: 'utf8',
    timeout: 200000,
    env: process.env,
  });
  const output = `${res.stdout || ''}\n${res.stderr || ''}`;
  // 始终把运行器输出带进测试日志，便于核验。
  console.log(output.trim());

  if (res.status === 2 && /未找到 Chrome|未找到.*浏览器|CHROME_BIN/.test(output)) {
    t.skip('本机未发现 Chrome/Chromium/Edge，跳过无头浏览器核验（请人工打开 ?selftest=1）');
    return;
  }
  if (res.error) {
    assert.fail(`无法启动无头核验子进程: ${res.error.message}`);
  }
  assert.equal(res.status, 0, `无头浏览器核验存在失败（退出码 ${res.status}），输出见上`);
  assert.match(output, /结果: \d+\/\d+ 通过（status=pass）/, 'CDP 运行器应报告自测全部通过');
  assert.doesNotMatch(output, /\n\s*FAIL\s/, '不应存在 FAIL 检查行');
  assert.match(output, /PASS\s+核心预算：初次出现 \+ 一次尺寸改变，底片重建重绘恰为 2 次/,
    '必须包含“重建恰为 2 次”的浏览器断言通过记录');
  assert.match(output, /PASS\s+切换 37 次平移：37 次移动正确，且零新增底片重建/,
    '必须包含“37 次平移零新增重建”的浏览器断言通过记录');
});
