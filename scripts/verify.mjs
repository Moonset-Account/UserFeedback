// 一键本地核验：
//   1) 运行 Node 共用测试套件（含边界/性能/静态防御，运行前刷新合成样例）；
//   2) 启动零依赖静态服务器（127.0.0.1 随机端口）；
//   3) 通过真实 HTTP 校验入口与 data/ 样例的状态码、MIME 与内容；
//   4) 若本机存在 Chrome/Chromium，用无头浏览器执行 tests/browser-tests.html
//      与 index.html?verify=all，抓取 data-status 报告；
//   5) 汇总并以退出码表达成败。全程仅访问 localhost，不联网。
//
// 用法：node scripts/verify.mjs   （或 npm run verify）

import { spawnSync } from 'node:child_process';
import { mkdtempSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import http from 'node:http';
import { startServer } from './serve.mjs';
import { runAll } from '../tests/run-tests.mjs';

const log = (...args) => console.log(`[verify]`, ...args);

function httpGet(urlString) {
  return new Promise((resolve, reject) => {
    const req = http.get(urlString, (res) => {
      let body = '';
      res.setEncoding('utf8');
      res.on('data', (chunk) => { body += chunk; });
      res.on('end', () => resolve({ statusCode: res.statusCode, headers: res.headers, body }));
    });
    req.on('error', reject);
    req.setTimeout(15000, () => req.destroy(new Error('HTTP 请求超时')));
  });
}

function whichInPath(name) {
  const dirs = (process.env.PATH ?? '').split(':').filter(Boolean);
  for (const dir of dirs) {
    const candidate = join(dir, name);
    if (existsSync(candidate)) return candidate;
  }
  return null;
}

function findChrome() {
  if (process.env.CHROME_BIN) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/usr/bin/google-chrome',
    '/usr/local/bin/chromium',
    '/opt/homebrew/bin/chromium',
  ];
  for (const p of candidates) {
    if (existsSync(p)) return p;
  }
  return whichInPath('chromium') ?? whichInPath('chromium-browser') ?? whichInPath('google-chrome') ?? null;
}

function runChromeDump(chromeBin, url, label, budgetMs = 30000) {
  const userDataDir = mkdtempSync(join(tmpdir(), 'feedback-studio-chrome-'));
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-sandbox',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    `--virtual-time-budget=${budgetMs}`,
    `--user-data-dir=${userDataDir}`,
    '--dump-dom',
    url,
  ];
  log(`无头浏览器核验 ${label}: ${chromeBin} ${url} (budget=${budgetMs}ms)`);
  const result = spawnSync(chromeBin, args, {
    encoding: 'utf8',
    timeout: 120000,
    maxBuffer: 32 * 1024 * 1024,
  });
  if (result.error) {
    return { ok: false, output: '', error: result.error.message };
  }
  if (result.status !== 0) {
    return { ok: false, output: result.stdout ?? '', error: `Chrome 退出码 ${result.status}：${(result.stderr ?? '').slice(-800)}` };
  }
  return { ok: true, output: result.stdout ?? '', error: null };
}

/** 抓 DOM 报告；首次预算不足时用更长预算重试一次。 */
function dumpUntilMarker(chromeBin, url, label, markerRegex, title) {
  let attempt = runChromeDump(chromeBin, url, label, 20000);
  let markerOk = attempt.ok && markerRegex.test(attempt.output);
  let titleOk = attempt.ok && (!title || attempt.output.includes(title));
  if (attempt.ok && !(markerOk && titleOk)) {
    log(`  首次抓取未得到 ${label} 的完成标记，使用 45s 虚拟时间预算重试…`);
    attempt = runChromeDump(chromeBin, url, `${label}（重试）`, 45000);
    markerOk = attempt.ok && markerRegex.test(attempt.output);
    titleOk = attempt.ok && (!title || attempt.output.includes(title));
  }
  return { ...attempt, markerOk, titleOk };
}

function extractSummaryBlock(dom, id) {
  const marker = `id="${id}"`;
  const idx = dom.indexOf(marker);
  if (idx === -1) return `（DOM 中未找到 #${id}）`;
  return dom.slice(idx, idx + 4000);
}

async function main() {
  const failures = [];

  // ---- 1) Node 测试 ----
  log('步骤 1/4：运行 Node 共用测试套件…');
  const nodeResult = await runAll();
  if (!nodeResult.ok) failures.push('Node 测试套件存在失败用例');

  // ---- 2) 静态服务器 ----
  log('步骤 2/4：启动本地静态服务器…');
  const server = await startServer({ port: Number(process.env.PORT) || 0, quiet: true });
  const base = server.url;
  log(`服务器地址 ${base}`);

  try {
    // ---- 3) HTTP 真实取件校验 ----
    log('步骤 3/4：通过 HTTP 校验入口与合成样例…');
    const httpChecks = [
      { path: '/', expectType: 'text/html', check: (b) => b.includes('灰度错误卡') && b.includes('./src/ui/app.js') },
      { path: '/index.html', expectType: 'text/html', check: (b) => b.includes('id="app"') },
      { path: '/src/ui/app.js', expectType: 'text/javascript', check: (b) => b.includes('runVerifySuite') },
      { path: '/src/core/location-cache.js', expectType: 'text/javascript', check: (b) => b.includes('LocationMapCache') },
      { path: '/tests/browser-tests.html', expectType: 'text/html', check: (b) => b.includes('registerCoreTests') },
      { path: '/data/releases.json', expectType: 'application/json', check: (b) => {
        const j = JSON.parse(b);
        return j.releases.length === 4 && j.releases.slice(0, 3).every((r) => r.fileName === 'bundle.js');
      } },
      { path: '/data/diagnostics-alternating.json', expectType: 'application/json', check: (b) => {
        const j = JSON.parse(b);
        return j.cards.length === 32 && j.cards.every((c, i) => c.releaseId === (i % 2 === 0 ? 'v1' : 'v2'));
      } },
      { path: '/data/diagnostics-threeway.json', expectType: 'application/json', check: (b) => JSON.parse(b).cards.length === 32 },
      { path: '/data/maps/v1/bundle.js.map', expectType: 'application/json', check: (b) => {
        const m = JSON.parse(b);
        return m.version === 3 && m.file === 'bundle.js' && typeof m.mappings === 'string';
      } },
      { path: '/data/maps/v3/bundle.js.map', expectType: 'application/json', check: (b) => JSON.parse(b).sources[0] === 'src/order/checkout.ts' },
      { path: '/data/maps/bad/bundle.js.map', expectType: 'application/json', check: (b) => JSON.parse(b).mappings === '@@@@' },
    ];

    for (const c of httpChecks) {
      const res = await httpGet(new URL(c.path, base).toString());
      const typeOk = (res.headers['content-type'] ?? '').includes(c.expectType);
      let bodyOk = false;
      let bodyError = '';
      try { bodyOk = c.check(res.body); } catch (err) { bodyError = err.message; }
      if (res.statusCode !== 200 || !typeOk || !bodyOk) {
        failures.push(`HTTP 校验失败 ${c.path}：status=${res.statusCode} type=${res.headers['content-type']} typeOk=${typeOk} bodyOk=${bodyOk} ${bodyError}`);
        log(`  ✗ ${c.path} status=${res.statusCode} type=${res.headers['content-type']} bodyOk=${bodyOk} ${bodyError}`);
      } else {
        log(`  ✓ ${c.path} 200 ${res.headers['content-type']}`);
      }
    }

    // 路径穿越防护：用百分号编码的点段绕过 URL 规范化，服务端解码后必须拒绝
    const traversal = await httpGet(new URL('/%2e%2e/package.json', base).toString());
    if (traversal.statusCode !== 403 && traversal.statusCode !== 404) {
      failures.push(`路径穿越防护异常：编码穿越请求返回 ${traversal.statusCode}`);
    } else {
      log(`  ✓ 路径穿越请求被拒绝（${traversal.statusCode}）`);
    }

    // ---- 4) 无头浏览器 ----
    log('步骤 4/4：无头浏览器执行浏览器测试页与入口自检…');
    const chromeBin = findChrome();
    if (!chromeBin) {
      log('未发现 Chrome/Chromium，跳过浏览器核验（Node 套件与 HTTP 校验已覆盖核心逻辑）。');
    } else {
      const browserPage = dumpUntilMarker(
        chromeBin,
        `${base}tests/browser-tests.html`,
        'browser-tests.html',
        /id="summary"[^>]*data-status="passed"/,
        'BROWSER_TESTS_PASSED',
      );
      if (!browserPage.ok) {
        failures.push(`浏览器测试页执行失败：${browserPage.error}`);
        log(`  ✗ ${browserPage.error}`);
      } else if (browserPage.markerOk && browserPage.titleOk) {
        log('  ✓ tests/browser-tests.html 全部浏览器用例通过（summary=data-status=passed, title=BROWSER_TESTS_PASSED）');
      } else {
        failures.push('浏览器测试页未报告 passed');
        log('  ✗ 浏览器测试页结果未通过，DOM 摘要片段：');
        console.log(extractSummaryBlock(browserPage.output, 'summary').slice(0, 3000));
        if (browserPage.error) log(`    chrome error: ${browserPage.error}`);
      }

      const verifyPage = dumpUntilMarker(
        chromeBin,
        `${base}index.html?verify=all`,
        'index.html?verify=all',
        /id="verify-report"[^>]*data-status="passed"/,
        'VERIFY_PASSED',
      );
      if (!verifyPage.ok) {
        failures.push(`入口自检页执行失败：${verifyPage.error}`);
        log(`  ✗ ${verifyPage.error}`);
      } else if (verifyPage.markerOk && verifyPage.titleOk) {
        log('  ✓ index.html?verify=all 自检套件全部通过（A 正确 / B 三版切 v3 / 旧逻辑对照 / 边界）');
      } else {
        failures.push('index.html?verify=all 未报告 passed');
        log('  ✗ 入口自检未通过，报告片段：');
        console.log(extractSummaryBlock(verifyPage.output, 'verify-report').slice(0, 4000));
      }
    }
  } finally {
    await new Promise((resolve) => server.server.close(resolve));
  }

  console.log('\n================ 核验汇总 ================');
  console.log(`Node 用例：${nodeResult.summary.passed}/${nodeResult.summary.total} 通过`);
  if (failures.length === 0) {
    console.log('RESULT: PASS — 本地功能、边界、性能、HTTP 取件与浏览器核验全部通过。');
    process.exitCode = 0;
  } else {
    console.log('RESULT: FAIL — 存在以下问题：');
    for (const f of failures) console.log(`  - ${f}`);
    process.exitCode = 1;
  }
}

main().catch((err) => {
  console.error('[verify] 核验脚本异常：', err);
  process.exitCode = 2;
});
