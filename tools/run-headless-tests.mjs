// tools/run-headless-tests.mjs
// 一键本地浏览器核验（零 npm 依赖）：
//   1) 用仓库自带 tools/serve.mjs 在 127.0.0.1 启动静态服务（仅 localhost）；
//   2) 用本机 Chrome/Chromium 无头模式打开 tests/browser.html，抓取 JSON 测试结果；
//   3) 打开 index.html?autorun=1，核对 data-verdict 与报告 JSON；
//   4) 截取两张 PNG 到 .verify/ 供人工查看；
//   5) 以测试通过与否设置退出码。
// 仅访问 localhost，不联网安装、不访问外部目标。
//
// 用法：node tools/run-headless-tests.mjs
// 可选环境变量：CHROME_BIN=/path/to/chrome  PORT=8123  KEEP_SERVER=1

import { spawn, spawnSync } from 'node:child_process';
import http from 'node:http';
import net from 'node:net';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const ARTIFACT_DIR = path.join(ROOT, '.verify');
fs.mkdirSync(ARTIFACT_DIR, { recursive: true });

const log = (...args) => console.log('[headless-verify]', ...args);

function findChrome() {
  if (process.env.CHROME_BIN && fs.existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/snap/bin/chromium',
  ];
  for (const c of candidates) if (fs.existsSync(c)) return c;
  for (const cmd of ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser']) {
    const r = spawnSync('which', [cmd], { encoding: 'utf8' });
    if (r.status === 0 && r.stdout.trim()) return r.stdout.trim();
  }
  return null;
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, '127.0.0.1', () => {
      const p = srv.address().port;
      srv.close(() => resolve(p));
    });
    srv.on('error', reject);
  });
}

function waitForServer(port, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const tick = () => {
      const req = http.get({ host: '127.0.0.1', port, path: '/index.html', timeout: 1000 }, (res) => {
        res.resume();
        if (res.statusCode === 200) resolve();
        else retry();
      });
      req.on('error', retry);
      req.on('timeout', () => {
        req.destroy();
        retry();
      });
    };
    const retry = () => {
      if (Date.now() > deadline) reject(new Error(`静态服务在 ${timeoutMs}ms 内未就绪`));
      else setTimeout(tick, 200);
    };
    tick();
  });
}

function runChrome(chrome, args, timeoutMs = 90000) {
  return new Promise((resolve, reject) => {
    const child = spawn(chrome, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
      reject(new Error(`Chrome 超时（${timeoutMs}ms）`));
    }, timeoutMs);
    child.stdout.on('data', (d) => (stdout += d.toString()));
    child.stderr.on('data', (d) => (stderr += d.toString()));
    child.on('error', (err) => {
      clearTimeout(timer);
      reject(err);
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ code, stdout, stderr });
    });
  });
}

function extractJsonIsland(dom, id) {
  const re = new RegExp(`<(?:pre|script)[^>]*id="${id}"[^>]*>([\\s\\S]*?)</(?:pre|script)>`);
  const m = dom.match(re);
  if (!m) return null;
  try {
    return JSON.parse(m[1].trim());
  } catch {
    // script 岛可能被 HTML 序列化保留为转义文本；尝试反转义常见实体后再解析。
    try {
      return JSON.parse(m[1].replace(/&quot;/g, '"').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>'));
    } catch (err) {
      return { __parseError: err.message, rawHead: m[1].slice(0, 500) };
    }
  }
}

async function dumpDom(chrome, url, profileDir, headlessMode) {
  const baseArgs = [
    headlessMode,
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--no-proxy-server',
    '--disable-dev-shm-usage',
    `--user-data-dir=${profileDir}`,
    '--window-size=1440,1000',
    '--virtual-time-budget=15000',
    '--dump-dom',
    url,
  ];
  let r = await runChrome(chrome, baseArgs);
  if (!r.stdout.includes('</html>') && headlessMode === '--headless=new') {
    log('新无头模式未返回 DOM，回退旧 --headless 重试…');
    r = await runChrome(chrome, baseArgs.map((a) => (a === '--headless=new' ? '--headless' : a)));
  }
  return r;
}

async function screenshot(chrome, url, outPath, profileDir, headlessMode) {
  const args = [
    headlessMode,
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--no-proxy-server',
    '--disable-dev-shm-usage',
    `--user-data-dir=${profileDir}`,
    '--window-size=1440,1000',
    '--virtual-time-budget=15000',
    `--screenshot=${outPath}`,
    url,
  ];
  const r = await runChrome(chrome, args, 60000);
  return fs.existsSync(outPath) ? outPath : null;
}

async function main() {
  const chrome = findChrome();
  if (!chrome) {
    console.error('未找到 Chrome/Chromium。可设置 CHROME_BIN 后重试；也可直接用浏览器打开 tests/browser.html。');
    process.exit(2);
  }
  log(`使用浏览器：${chrome}`);

  const port = Number(process.env.PORT || (await freePort()));
  const profileDir = path.join(ROOT, `.chrome-profile-${process.pid}`);
  fs.rmSync(profileDir, { recursive: true, force: true });

  // 用本仓库自带的零依赖 Node 静态服务器（显式 ESM MIME），不依赖 python 的 MIME 表。
  const server = spawn(process.execPath, [path.join(ROOT, 'tools', 'serve.mjs'), String(port)], {
    cwd: ROOT,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let serverLog = '';
  server.stderr.on('data', (d) => (serverLog += d.toString()));
  server.stdout.on('data', (d) => (serverLog += d.toString()));

  const cleanup = () => {
    try {
      server.kill('SIGTERM');
    } catch {}
    fs.rmSync(profileDir, { recursive: true, force: true });
  };
  process.on('exit', cleanup);

  try {
    await waitForServer(port);
    log(`静态服务已就绪：http://127.0.0.1:${port}/`);

    const base = `http://127.0.0.1:${port}`;
    const headlessMode = '--headless=new';

    // 1) 浏览器自测页
    log('运行 tests/browser.html …');
    const testDump = await dumpDom(chrome, `${base}/tests/browser.html`, profileDir, headlessMode);
    fs.writeFileSync(path.join(ARTIFACT_DIR, 'browser-test-dump.html'), testDump.stdout);
    const browserResult = extractJsonIsland(testDump.stdout, 'browser-test-result');

    let browserOk = false;
    if (browserResult && !browserResult.__parseError) {
      browserOk = Boolean(browserResult.ok);
      log(`浏览器自测：${browserResult.passed}/${browserResult.total} 通过，失败 ${browserResult.failed}`);
      for (const c of (browserResult.checks || []).filter((c) => !c.ok)) {
        console.error(`  ✗ ${c.name} — ${c.detail}`);
      }
      const s = browserResult.reportSummary || {};
      log(
        `核验台摘要：verdict=${s.verdict} 断言 ${s.checksPassed}/${s.checksTotal}；` +
          `缓存几何读取=${s.cachedHeadingReads}/${s.budgetLimit}（单标题最大 ${s.maxPerHeading}）；` +
          `朴素对照 32 批=${s.naive32}、45 批=${s.naive45}；同高胜者=${s.tieWinner}；布局最大偏差=${s.fidelityMaxDelta}px`,
      );
    } else {
      console.error('未能从浏览器自测页提取 JSON 结果。Chrome stderr 摘要：', testDump.stderr.slice(-800));
    }

    // 2) 主入口页自动核验报告
    log('运行 index.html?autorun=1 …');
    const indexDump = await dumpDom(chrome, `${base}/index.html?autorun=1`, profileDir, headlessMode);
    fs.writeFileSync(path.join(ARTIFACT_DIR, 'index-dump.html'), indexDump.stdout);
    const verdictMatch = indexDump.stdout.match(/<html[^>]*data-verdict="([A-Z]+)"/);
    const appReport = extractJsonIsland(indexDump.stdout, 'app-report-json');
    const indexOk = verdictMatch && verdictMatch[1] === 'PASS' && appReport && appReport.verdict === 'PASS';
    log(`主入口核验裁决：data-verdict=${verdictMatch ? verdictMatch[1] : '(缺失)'}，JSON verdict=${appReport ? appReport.verdict : '(缺失)'}`);
    if (appReport && appReport.checks) {
      const bad = appReport.checks.filter((c) => !c.ok);
      log(`主页面断言：${appReport.checks.length - bad.length}/${appReport.checks.length} 通过`);
      for (const c of bad) console.error(`  ✗ ${c.name} — ${c.detail}`);
    }

    // 3) 截图（人工核验视觉与布局）
    const shot1 = await screenshot(chrome, `${base}/index.html?autorun=1`, path.join(ARTIFACT_DIR, 'index.png'), profileDir, headlessMode);
    const shot2 = await screenshot(chrome, `${base}/tests/browser.html`, path.join(ARTIFACT_DIR, 'browser-test.png'), profileDir, headlessMode);
    log(`截图：${shot1 || '(失败)'} ; ${shot2 || '(失败)'}`);

    fs.writeFileSync(
      path.join(ARTIFACT_DIR, 'headless-summary.json'),
      JSON.stringify(
        {
          at: new Date().toISOString(),
          chrome,
          port,
          browserOk,
          indexOk: Boolean(indexOk),
          browserResult: browserResult && !browserResult.__parseError ? browserResult.reportSummary : null,
          appSummary: appReport ? { verdict: appReport.verdict, budget: appReport.budget, naive: appReport.naive ? { 32: appReport.naive[32].headingReads, 45: appReport.naive[45].headingReads } : null, tie: appReport.tie } : null,
        },
        null,
        2,
      ),
    );

    const ok = browserOk && indexOk;
    log(ok ? '无头浏览器核验全部通过。' : '无头浏览器核验存在失败，请查看 .verify/ 下的 dump 与截图。');
    cleanup();
    process.exit(ok ? 0 : 1);
  } catch (err) {
    console.error('[headless-verify] 执行异常：', err);
    if (serverLog) console.error('server log:', serverLog.slice(-500));
    cleanup();
    process.exit(2);
  }
}

main();
