#!/usr/bin/env node
// 一键本地核验：启动静态服务 -> HTTP 合约检查 -> 运行 node:test 套件。
// 用法：node tools/verify.mjs [--port 8123] [--skip-tests]
// 浏览器真实 Chrome 端到端另见：npm run smoke（tools/browser-smoke.mjs）。

import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { startServer, ROOT } from './serve.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
const portArg = args.find((a) => a.startsWith('--port='));
const port = Number(portArg ? portArg.split('=')[1] : (args[args.indexOf('--port') + 1] ?? 8123));
const skipTests = args.includes('--skip-tests');

const base = `http://127.0.0.1:${port}`;
const failures = [];
function check(name, condition, detail = '') {
  console.log(`${condition ? '  ✓' : '  ✗'} ${name}${detail ? ` — ${detail}` : ''}`);
  if (!condition) failures.push(name);
}

async function get(pathname, init) {
  const response = await fetch(base + pathname, init);
  const text = await response.text();
  return { status: response.status, text, headers: response.headers };
}

function runNodeTests() {
  return new Promise((resolve) => {
    const child = spawn(process.execPath, ['--test', '--test-timeout=20000', 'tests/core.test.mjs'], {
      cwd: ROOT,
      stdio: 'inherit',
      env: process.env
    });
    child.on('exit', (code) => resolve(code ?? 1));
  });
}

async function main() {
  console.log(`\n[1/3] 启动静态服务 ${base}（根目录 ${ROOT}）`);
  const server = await startServer({ port, host: '127.0.0.1', logFile: path.join(ROOT, 'logs', 'verify-access.jsonl') });

  try {
    console.log('\n[2/3] HTTP 合约与合成资源检查');
    const index = await get('/index.html');
    check('GET /index.html 200', index.status === 200, `status=${index.status}`);
    check('入口包含 app.js 模块', index.text.includes('./src/ui/app.js'));
    check('入口标题为试映页', index.text.includes('试映页'));
    check('入口未硬编码内审路径', !/data\/subtitles\/internal/.test(index.text));

    const testsPage = await get('/tests/browser-tests.html');
    check('GET /tests/browser-tests.html 200', testsPage.status === 200);
    check('自测页引用 browser-tests.js', testsPage.text.includes('./browser-tests.js'));

    const moduleJs = await get('/src/core/controller.js');
    check('ES 模块以 JavaScript MIME 提供', /javascript/.test(moduleJs.headers.get('content-type') ?? ''), moduleJs.headers.get('content-type') ?? '');

    const assets = [
      '/data/manifest.json',
      '/data/sessions/show-01.json',
      '/data/sessions/show-02.json',
      '/data/subtitles/external/cues.part1.json',
      '/data/subtitles/external/cues.part2.json',
      '/data/subtitles/internal/show-01.review.json',
      '/data/subtitles/internal/show-02.review.json',
      '/src/ui/app.js',
      '/src/ui/styles.css',
      '/tests/browser-tests.js'
    ];
    for (const asset of assets) {
      const res = await get(asset);
      let jsonOk = true;
      if (asset.endsWith('.json')) {
        try { JSON.parse(res.text); } catch { jsonOk = false; }
      }
      check(`GET ${asset}`, res.status === 200 && jsonOk, `status=${res.status}${jsonOk ? '' : ' JSON 解析失败'}`);
    }

    const traversal = await get('/..%2f..%2f..%2fetc%2fpasswd');
    check('路径穿越被拒绝（403/404）', traversal.status === 403 || traversal.status === 404, `status=${traversal.status}`);

    const missing = await get('/data/does-not-exist.json');
    check('缺失资源返回 404', missing.status === 404, `status=${missing.status}`);

    console.log('\n[3/3] Node 核心测试（node:test）');
    if (skipTests) {
      console.log('  （--skip-tests，跳过）');
    } else {
      const code = await runNodeTests();
      check('node --test tests/core.test.mjs 全部通过', code === 0, `exit=${code}`);
    }
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }

  console.log('');
  if (failures.length) {
    console.error(`核验失败 ${failures.length} 项：\n - ${failures.join('\n - ')}`);
    process.exit(1);
  }
  console.log('✅ verify 全部通过。下一步可运行 npm run smoke 做真实 Chrome 端到端核验。');
}

main().catch((error) => {
  console.error('verify 异常：', error);
  process.exit(1);
});
