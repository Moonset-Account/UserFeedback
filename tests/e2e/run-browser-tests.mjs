// 浏览器端真实测试运行器（零依赖，Node >=16）：
//   1. 若未提供 BASE_URL，则在 127.0.0.1 上启动 python3 静态服务并做资源冒烟；
//   2. 调用本机已安装的 Google Chrome / Chromium（headless）打开
//      tests/browser-tests.html 与 index.html，用 --dump-dom 取出页面内
//      <script type="application/json"> 报告；
//   3. 截图保存到 tests/results/ 作为可视化核验证据；
//   4. 汇总退出码：测试失败 / 报告缺失 / 静态资源异常 => 非 0。
//
// 可用环境变量：
//   BASE_URL=http://127.0.0.1:8000  复用已启动的静态服务（不自行起服务）
//   PORT=8123                        自行起服务时的端口
//   CHROME_BIN=/path/to/Chrome      指定浏览器可执行文件

import { spawn, spawnSync } from 'node:child_process';
import http from 'node:http';
import { existsSync, mkdirSync, writeFileSync, readFileSync, openSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');
const RESULTS = path.join(ROOT, 'tests', 'results');
mkdirSync(RESULTS, { recursive: true });

const PORT = Number(process.env.PORT || 8123);
const BASE_URL = process.env.BASE_URL || `http://127.0.0.1:${PORT}`;
const MANAGED_SERVER = !process.env.BASE_URL;
const PROFILE_DIR = path.join(RESULTS, '.chrome-profile');

function log(...args) { console.log('[browser-runner]', ...args); }
function fail(msg, code = 1) {
  console.error('[browser-runner] ERROR:', msg);
  process.exit(code);
}

function findChrome() {
  if (process.env.CHROME_BIN && existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
  ];
  for (const c of candidates) if (existsSync(c)) return c;
  for (const name of ['google-chrome', 'chromium', 'chromium-browser']) {
    const r = spawnSync('which', [name], { encoding: 'utf8' });
    if (r.status === 0 && r.stdout.trim()) return r.stdout.trim();
  }
  return null;
}

function httpGet(urlStr, { method = 'GET' } = {}) {
  return new Promise((resolve, reject) => {
    const u = new URL(urlStr);
    const req = http.request(
      { hostname: u.hostname, port: u.port || 80, path: `${u.pathname}${u.search}`, method, timeout: 5000 },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) }));
      },
    );
    req.on('timeout', () => { req.destroy(new Error('http timeout')); });
    req.on('error', reject);
    req.end();
  });
}

async function waitForServer(url, attempts = 40) {
  for (let i = 0; i < attempts; i += 1) {
    try {
      const r = await httpGet(`${url}/index.html`);
      if (r.status === 200) return true;
    } catch { /* 等待 */ }
    await new Promise((r) => setTimeout(r, 250));
  }
  return false;
}

let serverChild = null;
function startStaticServer() {
  const py = process.env.PYTHON_BIN || 'python3';
  const logFd = openSync(path.join(RESULTS, 'http-server.log'), 'a');
  // 使用仓库自带服务器：显式返回 text/javascript，保证 ES 模块不被 MIME 拦截。
  serverChild = spawn(py, [path.join(ROOT, 'scripts', 'static-server.py'), String(PORT)], {
    cwd: ROOT,
    stdio: ['ignore', logFd, logFd],
  });
  serverChild.on('error', (e) => fail(`无法启动静态服务: ${e.message}`, 2));
  const killServer = () => { try { if (serverChild) serverChild.kill(); } catch { /* ignore */ } };
  process.on('exit', killServer);
  process.on('SIGINT', () => { killServer(); process.exit(130); });
  process.on('SIGTERM', () => { killServer(); process.exit(143); });
}

function runChromeDump(url, headlessMode, budgetMs) {
  const chrome = findChrome();
  if (!chrome) fail('未找到 Chrome/Chromium。请安装 Google Chrome，或用 CHROME_BIN 指定可执行文件。', 2);
  const args = [
    headlessMode === 'new' ? '--headless=new' : '--headless',
    '--disable-gpu',
    '--no-sandbox',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-default-apps',
    '--disable-dev-shm-usage',
    `--user-data-dir=${PROFILE_DIR}`,
    `--virtual-time-budget=${budgetMs}`,
    '--dump-dom',
    url,
  ];
  const r = spawnSync(chrome, args, { encoding: 'utf8', timeout: 120000, maxBuffer: 128 * 1024 * 1024 });
  if (r.error) {
    return { ok: false, error: String(r.error), stdout: r.stdout || '', stderr: r.stderr || '' };
  }
  return { ok: r.status === 0, status: r.status, stdout: r.stdout || '', stderr: r.stderr || '' };
}

function dumpPage(url, markerId, budgetMs = 20000) {
  const modes = ['new', 'old'];
  let last = null;
  for (const mode of modes) {
    const res = runChromeDump(url, mode, budgetMs);
    last = res;
    const report = extractJsonScript(res.stdout, markerId);
    if (report && !report.__parseError) return { ...res, report, dom: res.stdout, mode };
    // 新版 headless 异常时回退旧版；预算不足时再试一次更大的
    if (mode === 'old') {
      const res2 = runChromeDump(url, 'old', budgetMs * 2);
      const report2 = extractJsonScript(res2.stdout, markerId);
      if (report2 && !report2.__parseError) return { ...res2, report: report2, dom: res2.stdout, mode: 'old-large' };
      last = res2;
    }
  }
  return { ok: false, error: '未在 DOM 中找到报告标记 ' + markerId, ...last, report: extractJsonScript(last?.stdout || '', markerId) };
}

function extractJsonScript(dom, id) {
  if (!dom) return null;
  const re = new RegExp(`<script[^>]*id="${id}"[^>]*>([\\s\\S]*?)<\\/script>`);
  const m = dom.match(re);
  if (!m) return null;
  const txt = m[1].trim();
  if (!txt) return { __empty: true };
  try {
    return JSON.parse(txt);
  } catch (e) {
    try {
      return JSON.parse(txt.replace(/\\u003c/g, '<'));
    } catch (e2) {
      return { __parseError: e2.message, rawHead: txt.slice(0, 800) };
    }
  }
}

function takeScreenshot(url, outFile, budgetMs = 12000, windowSize = '1440,1800') {
  const chrome = findChrome();
  if (!chrome) return false;
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-sandbox',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--user-data-dir=' + PROFILE_DIR,
    `--virtual-time-budget=${budgetMs}`,
    `--window-size=${windowSize}`,
    `--screenshot=${outFile}`,
    url,
  ];
  const r = spawnSync(chrome, args, { encoding: 'utf8', timeout: 90000 });
  if (r.status !== 0) {
    writeFileSync(path.join(RESULTS, path.basename(outFile) + '.stderr.txt'), r.stderr || '');
    return false;
  }
  return existsSync(outFile) && (readFileSync(outFile).length > 0);
}

function printTestResults(report) {
  if (!report) { log('无测试报告'); return; }
  log(`浏览器测试 ${report.passed}/${report.total} 通过，失败 ${report.failed}；UA=${report.userAgent || '?'}`);
  for (const r of report.results || []) {
    if (r.ok) console.log(`  PASS  ${r.name}`);
    else console.log(`  FAIL  ${r.name}\n        ${r.error}`);
  }
  if (report.bootErrors && report.bootErrors.length) {
    console.log('  启动期错误:');
    for (const e of report.bootErrors) console.log('   -', e);
  }
}

async function main() {
  const chrome = findChrome();
  if (!chrome) {
    fail('未找到 Chrome/Chromium。本验证只使用本机浏览器；可设置 CHROME_BIN。', 2);
  }
  log('使用浏览器:', chrome);

  if (MANAGED_SERVER) {
    startStaticServer();
    const up = await waitForServer(BASE_URL);
    if (!up) fail(`静态服务未在 ${BASE_URL} 就绪（见 tests/results/http-server.log）`, 2);
    log('静态服务已就绪:', BASE_URL, '(scripts/static-server.py, root=workspace)');
  } else {
    const up = await waitForServer(BASE_URL, 5);
    if (!up) fail(`BASE_URL=${BASE_URL} 不可达；请先运行 bash scripts/serve.sh 或取消 BASE_URL 以由本脚本起服务。`, 2);
    log('复用外部静态服务:', BASE_URL);
  }

  // ---------- 静态资源冒烟（含 JS MIME） ----------
  const assetPaths = ['/', '/index.html', '/styles.css', '/src/main.js', '/src/index.js', '/src/app.js', '/tests/browser-tests.html'];
  const smoke = [];
  for (const p of assetPaths) {
    try {
      const r = await httpGet(`${BASE_URL}${p}`);
      smoke.push({ path: p, status: r.status, contentType: r.headers['content-type'] || '' });
    } catch (e) {
      smoke.push({ path: p, status: 0, error: String(e.message) });
    }
  }
  writeFileSync(path.join(RESULTS, 'http-smoke.json'), JSON.stringify(smoke, null, 2));
  for (const s of smoke) log(`资源 ${s.path} -> ${s.status} ${s.contentType || s.error || ''}`);
  const smokeBad = smoke.filter((s) => s.status !== 200);
  if (smokeBad.length) fail('静态资源冒烟失败: ' + JSON.stringify(smokeBad), 1);
  const jsBadMime = smoke.filter((s) => s.path.endsWith('.js') && !/javascript|ecmascript/i.test(s.contentType));
  if (jsBadMime.length) log('警告: 部分 .js 的 MIME 不是 javascript 类型，部分浏览器可能拒绝模块加载:', JSON.stringify(jsBadMime));

  // ---------- 浏览器测试页 ----------
  const testUrl = `${BASE_URL}/tests/browser-tests.html`;
  log('打开浏览器测试页:', testUrl);
  const testDump = dumpPage(testUrl, 'browser-test-report-json', 25000);
  if (testDump.dom) writeFileSync(path.join(RESULTS, 'browser-tests.dom.html'), testDump.dom);
  if (!testDump.report || testDump.report.__parseError || testDump.report.__empty) {
    writeFileSync(path.join(RESULTS, 'browser-tests-dump-error.txt'), JSON.stringify({
      error: testDump.error,
      parse: testDump.report,
      stderr: (testDump.stderr || '').slice(0, 4000),
      stdoutHead: (testDump.stdout || '').slice(0, 4000),
    }, null, 2));
    fail('浏览器测试页报告提取失败，见 tests/results/browser-tests-dump-error.txt', 1);
  }
  const browserReport = testDump.report;
  writeFileSync(path.join(RESULTS, 'browser-report.json'), JSON.stringify(browserReport, null, 2));
  printTestResults(browserReport);

  // ---------- 产品入口页审计 JSON ----------
  const indexUrl = `${BASE_URL}/index.html`;
  log('打开产品入口页:', indexUrl);
  const indexDump = dumpPage(indexUrl, 'audit-report-json', 20000);
  if (indexDump.dom) writeFileSync(path.join(RESULTS, 'index.dom.html'), indexDump.dom);
  let indexAudit = indexDump.report;
  if (!indexAudit || indexAudit.__parseError || indexAudit.__empty) {
    log('入口页报告首次提取失败，重试一次…');
    const retry = dumpPage(indexUrl, 'audit-report-json', 40000);
    if (retry.dom) writeFileSync(path.join(RESULTS, 'index.dom.html'), retry.dom);
    indexAudit = retry.report;
  }
  if (indexAudit && !indexAudit.__parseError && !indexAudit.__empty) {
    writeFileSync(path.join(RESULTS, 'index-audit.json'), JSON.stringify(indexAudit, null, 2));
    log('入口页审计 summary:', JSON.stringify(indexAudit.summary));
    log('缺陷对照 control:', JSON.stringify(indexAudit.control));
  } else {
    writeFileSync(path.join(RESULTS, 'index-dump-error.txt'), JSON.stringify({
      parse: indexAudit, stderr: (indexDump.stderr || '').slice(0, 4000),
    }, null, 2));
    console.error('[browser-runner] 入口页审计报告提取失败（不影响测试页结论，但请查看 index-dump-error.txt）');
  }

  // ---------- 截图取证 ----------
  const shot1 = takeScreenshot(indexUrl, path.join(RESULTS, 'index.png'), 12000, '1440,1700');
  log('入口页截图:', shot1 ? 'tests/results/index.png' : '失败（不阻断）');
  const shot2 = takeScreenshot(testUrl, path.join(RESULTS, 'browser-tests.png'), 15000, '1440,2200');
  log('测试页截图:', shot2 ? 'tests/results/browser-tests.png' : '失败（不阻断）');

  // ---------- 汇总退出码 ----------
  const bootErrors = browserReport.bootErrors || [];
  const testOk = browserReport.failed === 0 && browserReport.total > 0 && bootErrors.length === 0;
  const indexOk = !!(indexAudit && indexAudit.summary && indexAudit.summary.allPass === true);
  const summary = {
    finishedAt: new Date().toISOString(),
    chrome,
    baseUrl: BASE_URL,
    browserTests: { passed: browserReport.passed, failed: browserReport.failed, total: browserReport.total, bootErrors },
    indexAuditAllPass: indexOk,
    httpSmokeOk: smokeBad.length === 0,
    screenshots: { index: shot1, browserTests: shot2 },
    exitOk: testOk && indexOk && smokeBad.length === 0,
  };
  writeFileSync(path.join(RESULTS, 'browser-run-summary.json'), JSON.stringify(summary, null, 2));
  log('汇总:', JSON.stringify(summary, null, 2));

  if (serverChild) {
    try { serverChild.kill(); } catch { /* ignore */ }
  }
  if (!testOk) {
    console.error('BROWSER_TESTS_FAILED');
    process.exit(1);
  }
  if (!indexOk) {
    console.error('INDEX_AUDIT_NOT_PASS');
    process.exit(1);
  }
  console.log('BROWSER_TESTS_PASS');
  process.exit(0);
}

main().catch((err) => {
  console.error('[browser-runner] 未捕获异常:', err);
  if (process.env.BASE_URL === undefined && serverChild) {
    try { serverChild.kill(); } catch { /* ignore */ }
  }
  process.exit(1);
});
