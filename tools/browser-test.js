#!/usr/bin/env node
/*!
 * tools/browser-test.js —— 用本机 headless Chrome 打开 /web/selftest.html，
 * 在【真实浏览器】内执行断言：VLQ/解析/列约定、HTTP 实际响应的 2KiB 与泄密扫描、
 * 两个 iframe 中真实 Chrome 堆栈的双包映射与列级 token 预言机、构建指纹拒绝。
 * 结果由页面写入 <script id="selftest-json">，本脚本解析并以退出码反映成败。
 * Chrome 不可用时打印 SKIP 并以 0 退出（Node 测试套件仍提供真实 V8 覆盖）。
 */
const fs = require('fs');
const path = require('path');
const { buildAll, ROOT } = require('./build');
const { makeLeakySample } = require('./make-leaky-sample');
const { startStaticServer } = require('./http-server');
const { findChrome, dumpDom, extractJsonScript } = require('./chrome-util');
const { runCdpPoll } = require('./cdp');

async function runOnce(baseUrl) {
  const url = baseUrl + '/web/selftest.html';
  const { stdout } = await dumpDom(url, { virtualTimeBudget: 15000, timeout: 60000 });
  const payload = extractJsonScript(stdout, 'selftest-json');
  return { payload: payload, dom: stdout };
}

async function main() {
  const chrome = findChrome();
  if (!chrome) {
    console.log('SKIP: 未找到本机 Chrome/Chromium（设置 CHROME_BIN 后重试）。');
    console.log('可手动用浏览器打开 http://127.0.0.1:8123/web/selftest.html 查看浏览器内自测。');
    return;
  }
  console.log('使用浏览器: ' + chrome);
  buildAll();
  makeLeakySample();
  const srv = await startStaticServer({ port: 0, host: '127.0.0.1' });
  console.log('本地静态服务: ' + srv.baseUrl + '/web/selftest.html');

  let payload = null;
  let dom = '';
  try {
    // 首选：CDP 轮询 window.__SELFTEST_RESULT__（不受 dump-dom 时序影响）
    try {
      console.log('尝试 CDP 驱动 Chrome 并轮询自测结果…');
      const cdp = await runCdpPoll({
        chrome: chrome,
        url: srv.baseUrl + '/web/selftest.html',
        timeoutMs: 50000,
        pollMs: 500
      });
      const parsed = JSON.parse(cdp.value);
      if (parsed && parsed.done) {
        payload = parsed;
        console.log('CDP 已取得完整自测结果。');
      } else {
        console.log('CDP 返回但结果未完成，回退 dump-dom。');
      }
    } catch (e) {
      console.log('CDP 路径不可用，回退 --dump-dom：' + (e && e.message ? e.message.split('\n')[0] : e));
    }

    // 回退：headless --dump-dom 解析 #selftest-json（最多两次）
    for (let attempt = 1; attempt <= 2 && !payload; attempt++) {
      try {
        const r = await runOnce(srv.baseUrl);
        payload = r.payload;
        dom = r.dom;
        if (!payload) console.log('第 ' + attempt + ' 次 dump-dom 未取到自测结果，重试…');
      } catch (e) {
        console.log('第 ' + attempt + ' 次运行异常: ' + e.message);
        if (attempt === 2 && !payload) throw e;
      }
    }

    const outDir = path.join(ROOT, 'test-results');
    fs.mkdirSync(outDir, { recursive: true });
    if (!payload) {
      fs.writeFileSync(path.join(outDir, 'browser-selftest.dom.html'), dom, 'utf8');
      throw new Error('浏览器自测未输出结果（DOM 已保存到 test-results/browser-selftest.dom.html）');
    }
    fs.writeFileSync(path.join(outDir, 'browser-selftest.json'), JSON.stringify(payload, null, 2), 'utf8');

    console.log('\n--- 浏览器内断言（Chrome）---');
    for (const c of payload.checks || []) {
      console.log((c.ok ? '  ✓ ' : '  ✗ ') + c.name + (c.detail ? ' — ' + c.detail : ''));
    }
    console.log('\n浏览器自测: 通过 ' + payload.passes + ' / 失败 ' + (payload.failures ? payload.failures.length : 0));
    if (payload.failures && payload.failures.length) {
      for (const f of payload.failures) console.log('  FAIL: ' + f.name + ' :: ' + f.detail);
      process.exitCode = 1;
    } else {
      console.log('BROWSER TESTS PASSED');
    }
  } finally {
    await new Promise((resolve) => srv.server.close(resolve));
  }
}

main().catch((e) => {
  console.error('浏览器测试失败:', e && e.stack ? e.stack : e);
  process.exit(1);
});
