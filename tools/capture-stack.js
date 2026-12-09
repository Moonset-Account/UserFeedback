#!/usr/bin/env node
/*!
 * tools/capture-stack.js —— 用本机 headless Chrome 打开 /web/capture-a|b.html，
 * 捕获页面中真实执行 dist/app.build<X>.js 产生的 V8 堆栈（含列约定探针），
 * 写入 fixtures/real-browser-stack.build<X>.json 与 .txt。
 * 仅访问 http://127.0.0.1 本地服务；Chrome 不可用时打印 SKIP 并以 0 退出（不伪造夹具）。
 */
const fs = require('fs');
const path = require('path');
const M = require('../src/mapping/mapper');
const { buildAll, ROOT } = require('./build');
const { startStaticServer } = require('./http-server');
const { findChrome, dumpDom, extractJsonScript } = require('./chrome-util');

async function captureChannel(baseUrl, key) {
  const url = baseUrl + '/web/capture-' + key.toLowerCase() + '.html';
  console.log('捕获 build' + key + ': ' + url);
  const { stdout } = await dumpDom(url, { virtualTimeBudget: 6000, timeout: 30000 });
  const payload = extractJsonScript(stdout, 'capture-json');
  if (!payload) {
    const domDump = path.join(ROOT, 'test-results', 'capture-' + key + '.dom.html');
    fs.mkdirSync(path.dirname(domDump), { recursive: true });
    fs.writeFileSync(domDump, stdout, 'utf8');
    throw new Error('未在 Chrome DOM 中找到 #capture-json（DOM 已保存到 ' + domDump + '）');
  }
  if (!payload.demo || !payload.demo.stack || !payload.demo.stack.includes('app.build' + key + '.js')) {
    throw new Error('build' + key + ' 捕获载荷缺少有效的 bundle 堆栈');
  }
  const frames = M.parseStack(payload.demo.stack);
  const bundleFrames = frames.filter((f) => M.channelOfFile(f.file) === key);
  if (bundleFrames.length < 4) {
    throw new Error('build' + key + ' bundle 帧数量不足: ' + bundleFrames.length + '\n' + payload.demo.stack);
  }
  const outJson = path.join(ROOT, 'fixtures', 'real-browser-stack.build' + key + '.json');
  const outTxt = path.join(ROOT, 'fixtures', 'real-browser-stack.build' + key + '.txt');
  fs.mkdirSync(path.dirname(outJson), { recursive: true });
  fs.writeFileSync(outJson, JSON.stringify(payload, null, 2), 'utf8');
  fs.writeFileSync(outTxt, payload.demo.stack + '\n\n-- column probe --\n' + (payload.columnProbeStack || '') + '\n', 'utf8');
  console.log('  buildId=' + payload.buildId);
  console.log('  Chrome 列约定=' + (payload.columnConvention && payload.columnConvention.convention) +
    '（printedCol=' + (payload.columnConvention && payload.columnConvention.printedCol) + '）');
  console.log('  bundle 帧 ' + bundleFrames.length + ' 个:');
  for (const f of bundleFrames) console.log('    at ' + (f.fn || '<anon>') + '  ' + path.basename(f.file) + ':' + f.line + ':' + f.col);
  console.log('  已写出 ' + path.relative(ROOT, outJson) + ' / ' + path.relative(ROOT, outTxt));
  return payload;
}

async function main() {
  const chrome = findChrome();
  if (!chrome) {
    console.log('SKIP: 未找到本机 Chrome/Chromium（设置 CHROME_BIN 后重试）。');
    console.log('Node 测试套件仍会用内置 V8 对真实构建产物堆栈做全部映射断言；浏览器入口可用任意浏览器手动打开。');
    return;
  }
  console.log('使用浏览器: ' + chrome);
  buildAll(); // 确保 bundle 与包存在（确定性重建）
  const server = await startStaticServer({ port: 0, host: '127.0.0.1' }); // 系统分配空闲端口
  console.log('本地静态服务: ' + server.baseUrl + '/');
  try {
    await captureChannel(server.baseUrl, 'A');
    await captureChannel(server.baseUrl, 'B');
    console.log('CAPTURE OK: 两个构建的真实 Chrome 堆栈夹具已生成。');
  } finally {
    await new Promise((resolve) => server.server.close(resolve));
  }
}

main().catch((e) => {
  console.error('捕获失败:', e && e.stack ? e.stack : e);
  process.exit(1);
});
