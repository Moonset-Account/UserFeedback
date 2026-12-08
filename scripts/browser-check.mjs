// scripts/browser-check.mjs — 用本机 Chrome/Chromium 无头模式做真实浏览器核验：
//   1) 启动 scripts/serve.mjs 的零依赖静态服务（127.0.0.1）；
//   2) 打开 /web/selftest.html（与 Node 同一份断言 + 真实模块 Worker 用例）；
//   3) 打开 /web/index.html?autotest=1（真实 UI 接线：数据集切换、Worker 导出、
//      下载包读回、预算/脱敏/同名身份全流程）；
//   4) 从 --dump-dom 输出中解析页面写入的 JSON 报告并汇总。
// 不联网、不访问外部站点；Chrome 使用工作区内独立 user-data-dir。
// 用法：npm run browser-check   或   CHROME_BIN=/path/to/chrome node scripts/browser-check.mjs
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { startServer, DEFAULT_PORT } from './serve.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const OUT_DIR = path.resolve(__dirname, '..', '.verify-out');
fs.mkdirSync(OUT_DIR, { recursive: true });

const PORT = Number(process.env.PORT || DEFAULT_PORT);
const BASE = `http://127.0.0.1:${PORT}`;

const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
].filter(Boolean);

function findChrome() {
  return CHROME_CANDIDATES.find((bin) => {
    try { return fs.existsSync(bin); } catch { return false; }
  }) || null;
}

function runHeadlessDump(bin, url, profileDir, budgetMs = 20000) {
  return new Promise((resolve) => {
    const args = [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      `--user-data-dir=${profileDir}`,
      '--dump-dom',
      `--virtual-time-budget=${budgetMs}`,
      url,
    ];
    const child = spawn(bin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', (chunk) => { stdout += chunk.toString('utf8'); });
    child.stderr.on('data', (chunk) => { stderr += chunk.toString('utf8'); });
    const timer = setTimeout(() => {
      try { child.kill('SIGKILL'); } catch { /* noop */ }
      resolve({ ok: false, stdout, stderr: stderr + '\n[timeout]', timedOut: true });
    }, 90000);
    child.on('error', (err) => {
      clearTimeout(timer);
      resolve({ ok: false, stdout, stderr: stderr + `\n[spawn error] ${err.message}` });
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ ok: code === 0, code, stdout, stderr });
    });
  });
}

function extractJsonBlock(dom, id) {
  const re = new RegExp(`<script[^>]*id="${id}"[^>]*>([\\s\\S]*?)</script>`);
  const match = dom.match(re);
  if (!match) return null;
  try { return JSON.parse(match[1]); } catch (err) {
    return { parseError: err.message, raw: match[1].slice(0, 500) };
  }
}

function extractDataFlag(dom, attr) {
  const m = dom.match(new RegExp(`<html[^>]*\\bdata-${attr}="([^"]+)"`));
  return m ? m[1] : null;
}

async function main() {
  const chrome = findChrome();
  if (!chrome) {
    console.error('未找到 Chrome/Chromium/Edge。可设置 CHROME_BIN 后重试；核心逻辑可用 `npm test` 验证。');
    process.exit(2);
  }
  console.log(`使用浏览器：${chrome}`);

  let server = null;
  try {
    server = await startServer(PORT);
    console.log(`静态服务已启动：${BASE}`);
  } catch (err) {
    if (err.code === 'EADDRINUSE') {
      console.log(`端口 ${PORT} 已有服务，直接复用 ${BASE}`);
    } else {
      console.error('静态服务启动失败：', err);
      process.exit(1);
    }
  }

  const profileDir = path.join(OUT_DIR, 'chrome-profile');
  fs.mkdirSync(profileDir, { recursive: true });
  const failures = [];

  // 1) 自检页（含 Worker 断言）
  console.log('\n[1/2] 打开 /web/selftest.html …');
  const selftestDom = await runHeadlessDump(chrome, `${BASE}/web/selftest.html`, profileDir);
  fs.writeFileSync(path.join(OUT_DIR, 'selftest-dom.html'), selftestDom.stdout, 'utf8');
  const selftestReport = extractJsonBlock(selftestDom.stdout, 'selftest-report');
  const selftestFlag = extractDataFlag(selftestDom.stdout, 'selftest');
  if (selftestReport && !selftestReport.parseError) {
    console.log(`自检页断言：${selftestReport.passed}/${selftestReport.total} 通过（data-selftest=${selftestFlag}）`);
    for (const r of selftestReport.results || []) {
      console.log(`${r.ok ? 'PASS' : 'FAIL'}  ${r.name}${r.detail ? `  — ${r.detail}` : ''}`);
      if (!r.ok) console.log(`      ${String(r.error || '').split('\n').join('\n      ')}`);
    }
    if (selftestReport.failed !== 0 || selftestFlag !== 'ok') failures.push('selftest 页面存在失败断言');
  } else {
    failures.push('未能从 selftest.html DOM 中解析报告');
    console.error('selftest 报告解析失败：', selftestReport || selftestDom.stderr.slice(-800));
  }

  // 2) 主应用 autotest 全流程
  console.log('\n[2/2] 打开 /web/index.html?autotest=1 …');
  const appDom = await runHeadlessDump(chrome, `${BASE}/web/index.html?autotest=1`, profileDir);
  fs.writeFileSync(path.join(OUT_DIR, 'app-autotest-dom.html'), appDom.stdout, 'utf8');
  const appReport = extractJsonBlock(appDom.stdout, 'autotest-report');
  const appFlag = extractDataFlag(appDom.stdout, 'autotest');
  if (appReport && !appReport.parseError) {
    console.log(`主应用自动流程：${appReport.ok ? 'OK' : 'FAIL'}（data-autotest=${appFlag}）`);
    for (const step of appReport.steps || []) {
      console.log(`${step.ok ? 'PASS' : 'FAIL'}  ${step.name}${step.detail ? `  — ${step.detail}` : ''}`);
      if (!step.ok) console.log(`      ${String(step.error || '').split('\n').join('\n      ')}`);
    }
    if (!appReport.ok || appFlag !== 'ok') failures.push('index.html autotest 流程失败');
  } else {
    failures.push('未能从 index.html autotest DOM 中解析报告');
    console.error('app autotest 报告解析失败：', appReport || appDom.stderr.slice(-800));
  }

  if (server) server.close();

  console.log('\n================ 浏览器核验结论 ================');
  if (failures.length === 0) {
    console.log('BROWSER CHECK: PASS');
    fs.writeFileSync(path.join(OUT_DIR, 'BROWSER-VERDICT.txt'), 'PASS\n', 'utf8');
    process.exit(0);
  }
  console.log('BROWSER CHECK: FAIL');
  failures.forEach((f) => console.log(`- ${f}`));
  fs.writeFileSync(path.join(OUT_DIR, 'BROWSER-VERDICT.txt'), `FAIL\n${failures.join('\n')}\n`, 'utf8');
  process.exit(1);
}

main().catch((err) => {
  console.error('browser-check 异常：', err);
  process.exit(1);
});
