#!/usr/bin/env node
/*!
 * tools/run-all.js —— 一键完整流程：构建 → 7057 样例 → Node 测试 → 交付核验
 *                      → Chrome 真实堆栈捕获 → Chrome 浏览器自测。
 * 用法：node tools/run-all.js
 * 仅使用合成输入与 localhost；不联网、不安装依赖。
 */
const path = require('path');
const { spawnSync } = require('child_process');
const { buildAll } = require('./build');
const { makeLeakySample } = require('./make-leaky-sample');
const { findChrome } = require('./chrome-util');
const ROOT = path.join(__dirname, '..');

function banner(title) {
  console.log('\n' + '='.repeat(72));
  console.log('  ' + title);
  console.log('='.repeat(72));
}

function runStep(label, script) {
  banner(label + '  [node ' + path.relative(ROOT, script) + ']');
  const r = spawnSync(process.execPath, [script], { cwd: ROOT, stdio: 'inherit' });
  if (r.error) { console.error('无法启动: ' + r.error.message); return 1; }
  return r.status === null ? 1 : r.status;
}

function main() {
  banner('步骤 1/6  确定性构建内部包与公开摘要');
  const built = buildAll();
  for (const r of built.results) {
    console.log('  ' + r.cfg.key + ': ' + r.buildId + '  public=' + r.summaryBytes + 'B');
  }

  banner('步骤 2/6  生成 7057 字节客户泄漏样例（合成证据）');
  const sample = makeLeakySample();
  console.log('  ' + sample.file + ' (' + sample.bytes + ' B, marker=' + sample.containsMarker + ')');

  const failures = [];

  // 先捕获真实 Chrome 堆栈夹具（若有 Chrome），随后测试套件的 G7 会直接消费它们
  if (findChrome()) {
    const codeCapture = runStep('步骤 3/6  headless Chrome 捕获真实浏览器堆栈',
      path.join(ROOT, 'tools', 'capture-stack.js'));
    if (codeCapture !== 0) failures.push('Chrome 堆栈捕获');
  } else {
    banner('步骤 3/6  未找到 Chrome，跳过浏览器堆栈捕获');
    console.log('  可设置 CHROME_BIN 后单独运行 node tools/capture-stack.js；');
    console.log('  Node 测试套件仍用内置 V8 对真实构建产物堆栈做全部映射断言。');
  }

  const codeTest = runStep('步骤 4/6  Node 真实测试套件（正常 + 边界 + 双包一致性 + Chrome 夹具）',
    path.join(ROOT, 'tests', 'run-tests.js'));
  if (codeTest !== 0) failures.push('Node 测试套件');

  const codeVerify = runStep('步骤 5/6  交付核验（2KiB / 泄密扫描 / HTTP 响应体 / 构建隔离）',
    path.join(ROOT, 'tools', 'verify-deliverable.js'));
  if (codeVerify !== 0) failures.push('交付核验');

  if (findChrome()) {
    const codeBrowser = runStep('步骤 6/6  headless Chrome 浏览器内自测',
      path.join(ROOT, 'tools', 'browser-test.js'));
    if (codeBrowser !== 0) failures.push('Chrome 浏览器自测');
  } else {
    banner('步骤 6/6  未找到 Chrome，跳过浏览器自动化自测');
    console.log('  可用浏览器手动打开 http://127.0.0.1:8123/web/selftest.html');
  }

  banner('总结果');
  if (failures.length === 0) {
    console.log('  全部必需步骤通过。浏览器入口：npm run serve 后打开 http://127.0.0.1:8123/');
    console.log('  浏览器自测页：http://127.0.0.1:8123/web/selftest.html');
    process.exit(0);
  } else {
    console.log('  失败步骤: ' + failures.join('、'));
    process.exit(1);
  }
}

main();
