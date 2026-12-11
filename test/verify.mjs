// 真实端到端核验：
//   1) 启动（或复用）素材源 + 制作席 + 普通席 + 静态入口；
//   2) HTTP/头/PNG 边界检查（含路径穿越、非法修订）；
//   3) 用本机 Chrome（CDP，零第三方依赖）打开静态入口，按两种访问次序跑矩阵；
//   4) 切换修订 r2 后重复全部约定；
//   5) 额外用 `python3 -m http.server` 托管 web/ 证明“任意本地静态服务”入口可用；
//   6) 打开两个席位自带看图页验证解码；
//   7) 用服务端计数核验“每席每版恰好一次浏览器素材请求 + 一次回源”。
//
// 用法:
//   node test/verify.mjs              自管临时端口启动全部服务（默认，npm test）
//   node test/verify.mjs --external    复用 ./run.sh 已在 9200-9203 启动的服务
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import { fileURLToPath } from 'node:url';
import { launchChrome, openPage, getFreePort, findChromeBinary, WORKSPACE_ROOT } from './cdp.mjs';
import { revisionPng, readPngDimensions } from '../lib/png.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const REPORT_DIR = path.join(WORKSPACE_ROOT, 'test', 'reports');
const SHOT_DIR = path.join(REPORT_DIR, 'shots');
fs.mkdirSync(SHOT_DIR, { recursive: true });

const EXTERNAL = process.argv.includes('--external');
const results = [];
const scenarioReports = [];
let failures = 0;

function check(name, cond, detail = '') {
  const ok = Boolean(cond);
  if (!ok) failures += 1;
  results.push({ name, ok, detail: detail === undefined ? '' : String(detail) });
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? `  — ${detail}` : ''}`);
  return ok;
}

function section(title) {
  console.log(`\n========== ${title} ==========`);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function fetchJson(url, options = {}) {
  const res = await fetch(url, options);
  const text = await res.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = text; }
  return { status: res.status, headers: res.headers, body };
}

async function fetchAsset(port, urlPath = '/frame.png') {
  const res = await fetch(`http://127.0.0.1:${port}${urlPath}`);
  const buf = Buffer.from(await res.arrayBuffer());
  return {
    status: res.status,
    tao: res.headers.get('timing-allow-origin'),
    contentType: res.headers.get('content-type'),
    contentLength: Number(res.headers.get('content-length') || 0),
    revisionHeader: res.headers.get('x-asset-revision'),
    seat: res.headers.get('x-seat-role'),
    buf,
  };
}

// 发送未经 URL 规范化的原始路径，验证静态处理器的穿越防护。
function rawRequest(port, rawPath) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path: rawPath, method: 'GET' }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => resolve({ status: res.status, body: Buffer.concat(chunks).toString('utf8') }));
    });
    req.on('error', reject);
    req.setTimeout(5000, () => req.destroy(new Error('raw request timeout')));
    req.end();
  });
}

async function waitHealth(port, name, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    try {
      const r = await fetchJson(`http://127.0.0.1:${port}/health`);
      if (r.status === 200) return;
      last = r.status;
    } catch (err) { last = err.message; }
    await sleep(200);
  }
  throw new Error(`等待 ${name}(:${port}) 健康检查失败: ${last}`);
}

async function startManagedLaunch() {
  const ports = {
    portal: await getFreePort(),
    source: await getFreePort(),
    studio: await getFreePort(),
    reader: await getFreePort(),
  };
  const child = spawn(process.execPath, [path.join(WORKSPACE_ROOT, 'servers', 'launch.mjs')], {
    cwd: WORKSPACE_ROOT,
    env: {
      ...process.env,
      HOST: '127.0.0.1',
      PORT_PORTAL: String(ports.portal),
      PORT_SOURCE: String(ports.source),
      PORT_STUDIO: String(ports.studio),
      PORT_READER: String(ports.reader),
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let log = '';
  child.stdout.on('data', (d) => { log += d.toString(); });
  child.stderr.on('data', (d) => { log += d.toString(); });
  child.on('exit', (code) => { if (code !== 0 && !launch.stopping) console.error(`[launch] 子进程退出 code=${code}\n${log}`); });
  const launch = {
    ports,
    child,
    getLog: () => log,
    stopping: false,
    async stop() {
      this.stopping = true;
      if (!child.killed) {
        try { child.kill('SIGTERM'); } catch { /* ignore */ }
      }
      await Promise.race([
        new Promise((r) => child.on('exit', r)),
        sleep(3000),
      ]);
      if (child.exitCode === null) {
        try { child.kill('SIGKILL'); } catch { /* ignore */ }
      }
    },
  };
  // 健康检查由 main 统一执行；这里立即返回句柄，保证失败时 finally 能清理子进程。
  return launch;
}

async function startPythonStatic() {
  const port = await getFreePort();
  const webDir = path.join(WORKSPACE_ROOT, 'web');
  const child = spawn('python3', ['-I', '-m', 'http.server', String(port), '--bind', '127.0.0.1', '--directory', webDir], {
    cwd: WORKSPACE_ROOT,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let log = '';
  child.stderr.on('data', (d) => { log += d.toString(); });
  child.on('exit', (code) => { if (code !== 0) log += `\npython http.server exited code=${code}`; });
  try {
    await waitHealthLike(`http://127.0.0.1:${port}/index.html`);
  } catch (err) {
    child.kill('SIGKILL');
    throw new Error(`python 静态服务启动失败: ${err.message}\n${log.slice(-1000)}`);
  }
  return { port, child, log: () => log, async stop() { try { child.kill('SIGTERM'); } catch {} await sleep(300); if (child.exitCode === null) { try { child.kill('SIGKILL'); } catch {} } } };
}

async function waitHealthLike(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch { /* retry */ }
    await sleep(200);
  }
  throw new Error(`静态服务等待失败: ${url}`);
}

async function resetCounters(sourcePort, keepRevision = false) {
  await fetchJson(`http://127.0.0.1:${sourcePort}/control/reset`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ keepRevision }),
  });
}

async function setRevision(sourcePort, rev) {
  return fetchJson(`http://127.0.0.1:${sourcePort}/control/revision`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rev }),
  });
}

async function getQuota(seatPort) {
  return (await fetchJson(`http://127.0.0.1:${seatPort}/api/quota`)).body;
}

async function runMatrixScenario(chrome, opts) {
  const {
    label, baseOrigin, order, revisionLabel, studioPort, readerPort,
    expectedBytesByRev, revision, shotName,
  } = opts;
  const page = await openPage(chrome);
  const params = new URLSearchParams({
    autorun: '1',
    order,
    revision: revisionLabel,
    studio: `http://127.0.0.1:${studioPort}/frame.png`,
    reader: `http://127.0.0.1:${readerPort}/frame.png`,
  });
  const url = `${baseOrigin}/index.html?${params.toString()}`;
  let report = null;
  let pageError = null;
  try {
    await page.navigate(url);
    report = await page.evaluate('window.__matrixPromise.then(() => window.__MATRIX_RESULT__)', { awaitPromise: true });
  } catch (err) {
    pageError = err.message;
  }
  if (shotName) {
    try { await page.screenshot(path.join(SHOT_DIR, shotName)); } catch (err) { console.log(`  (截图失败: ${err.message})`); }
  }
  const issues = page.issues.filter((i) => !/favicon/i.test(`${i.text || ''} ${i.detail || ''}`));
  await page.close();

  scenarioReports.push({ label, url, pageError, issues, report });

  check(`[${label}] 页面矩阵 Promise 正常返回`, Boolean(report), pageError || 'report=null');
  check(`[${label}] 页面总判定 pass=true`, report?.pass === true,
    report ? `失败项: ${report.checks.filter((c) => !c.passed).map((c) => c.id).join(',') || '无'}` : pageError);
  if (!report) return;

  const studio = report.seats.studio;
  const reader = report.seats.reader;
  check(`[${label}] 制作席解码宽度=2`, studio.naturalWidth === 2 && studio.decoded === true,
    `naturalWidth=${studio.naturalWidth}, decoded=${studio.decoded}`);
  check(`[${label}] 普通席解码宽度=2`, reader.naturalWidth === 2 && reader.decoded === true,
    `naturalWidth=${reader.naturalWidth}, decoded=${reader.decoded}`);
  check(`[${label}] 制作席 responseStart>0`, Boolean(studio.timing && studio.timing.responseStart > 0),
    `responseStart=${studio.timing?.responseStart}`);
  check(`[${label}] 制作席正文长度两项>0`,
    Boolean(studio.timing && studio.timing.encodedBodySize > 0 && studio.timing.decodedBodySize > 0),
    `encoded=${studio.timing?.encodedBodySize}, decoded=${studio.timing?.decodedBodySize}`);
  const expectedBytes = expectedBytesByRev[revision];
  check(`[${label}] 制作席 encodedBodySize 等于该修订真实 PNG 字节数`,
    studio.timing?.encodedBodySize === expectedBytes,
    `timing=${studio.timing?.encodedBodySize}, 服务端字节=${expectedBytes}`);
  check(`[${label}] 普通席 responseStart=0`, Boolean(reader.timing && reader.timing.responseStart === 0),
    `responseStart=${reader.timing?.responseStart}`);
  check(`[${label}] 普通席正文长度/传输字节全为 0`,
    Boolean(reader.timing
      && reader.timing.encodedBodySize === 0
      && reader.timing.decodedBodySize === 0
      && reader.timing.transferSize === 0),
    `encoded=${reader.timing?.encodedBodySize}, decoded=${reader.timing?.decodedBodySize}, transfer=${reader.timing?.transferSize}`);
  check(`[${label}] 每席资源条目数=1（无探针/重复请求）`,
    studio.entryCount === 1 && reader.entryCount === 1,
    `studio=${studio.entryCount}, reader=${reader.entryCount}`);
  check(`[${label}] 页面无 JS 异常/控制台错误`, issues.length === 0,
    issues.map((i) => `${i.kind}:${i.text || i.detail}`).join(' | ') || 'clean');

  const qStudio = await getQuota(studioPort);
  const qReader = await getQuota(readerPort);
  check(`[${label}] 配额：制作席浏览器请求=${revision}版恰好1次`,
    qStudio.browserHits?.[revision] === 1, JSON.stringify(qStudio.browserHits));
  check(`[${label}] 配额：普通席浏览器请求=${revision}版恰好1次`,
    qReader.browserHits?.[revision] === 1, JSON.stringify(qReader.browserHits));
  check(`[${label}] 配额：制作席回源=${revision}版恰好1次（代理共享源，未复制图片）`,
    qStudio.upstreamHits?.[revision] === 1, JSON.stringify(qStudio.upstreamHits));
  check(`[${label}] 配额：普通席回源=${revision}版恰好1次`,
    qReader.upstreamHits?.[revision] === 1, JSON.stringify(qReader.upstreamHits));
}

async function runSeatPageCheck(chrome, role, port, shotName) {
  const page = await openPage(chrome);
  const url = `http://127.0.0.1:${port}/${role}.html`;
  let ok = false;
  let view = null;
  let error = null;
  try {
    await page.navigate(url);
    await page.waitForExpression('window.__SEAT_VIEW__ && window.__SEAT_VIEW__.naturalWidth === 2', { timeoutMs: 15000 });
    view = await page.evaluate('window.__SEAT_VIEW__');
    ok = view && view.naturalWidth === 2;
    await page.screenshot(path.join(SHOT_DIR, shotName));
  } catch (err) {
    error = err.message;
  }
  const issues = page.issues.filter((i) => !/favicon/i.test(`${i.text || ''} ${i.detail || ''}`));
  await page.close();
  check(`[席位页 ${role}] ${role}.html 图片解码为 2px`, ok, error || JSON.stringify(view));
  check(`[席位页 ${role}] 无 JS 错误`, issues.length === 0, issues.map((i) => i.text || i.detail).join(' | ') || 'clean');
}

async function main() {
  const startedAt = new Date();
  console.log('两席资源计时约定 · 真实浏览器核验');
  console.log(`模式: ${EXTERNAL ? '复用已运行服务 (--external, 默认端口)' : '自管临时端口启动'}`);
  console.log(`Node: ${process.version}  Chrome: ${findChromeBinary() || '未找到'}`);

  let launch = null;
  let pythonStatic = null;
  let chrome = null;
  const ports = EXTERNAL
    ? {
        portal: Number(process.env.PORT_PORTAL || 9200),
        source: Number(process.env.PORT_SOURCE || 9201),
        studio: Number(process.env.PORT_STUDIO || 9202),
        reader: Number(process.env.PORT_READER || 9203),
      }
    : (launch = await startManagedLaunch()).ports;

  try {
    // ---------- 1. HTTP / 头部 / PNG 静态边界检查 ----------
    section('1. HTTP 来源、TAO 头部与合成 PNG 边界检查');
    await waitHealth(ports.source, 'source');
    await waitHealth(ports.studio, 'studio');
    await waitHealth(ports.reader, 'reader');
    await waitHealth(ports.portal, 'portal');
    check('四个本地监听 /health 均 200', true, JSON.stringify(ports));

    await setRevision(ports.source, 1);
    await resetCounters(ports.source, false);

    const srcR1 = await fetchAsset(ports.source, '/media/frame.png');
    check('素材源 r1: 200 + image/png', srcR1.status === 200 && srcR1.contentType?.startsWith('image/png'),
      `status=${srcR1.status} type=${srcR1.contentType}`);
    const srcDimsR1 = readPngDimensions(srcR1.buf);
    check('素材源 r1: PNG IHDR 宽度=2、高度=2', srcDimsR1.width === 2 && srcDimsR1.height === 2, JSON.stringify(srcDimsR1));
    check('素材源 r1: 字节与合成编码器一致', srcR1.buf.equals(revisionPng(1)), `${srcR1.buf.length}B`);

    const studioR1 = await fetchAsset(ports.studio);
    check('制作席 /frame.png: 200 + image/png', studioR1.status === 200 && studioR1.contentType?.startsWith('image/png'),
      `status=${studioR1.status}`);
    check('制作席响应携带 Timing-Allow-Origin: *', studioR1.tao === '*', `TAO=${studioR1.tao ?? '(无)'}`);
    check('制作席 r1: 代理字节与素材源完全一致且宽=2',
      studioR1.buf.equals(revisionPng(1)) && readPngDimensions(studioR1.buf).width === 2,
      `bytes=${studioR1.buf.length}, content-length=${studioR1.contentLength}`);
    check('制作席 Content-Length 与实际正文一致', studioR1.contentLength === studioR1.buf.length,
      `header=${studioR1.contentLength} actual=${studioR1.buf.length}`);

    const readerR1 = await fetchAsset(ports.reader);
    check('普通席 /frame.png: 200 + image/png', readerR1.status === 200 && readerR1.contentType?.startsWith('image/png'));
    check('普通席响应不发送 Timing-Allow-Origin', readerR1.tao === null, `TAO=${readerR1.tao ?? '(无)'}`);
    check('普通席 r1: 代理字节与素材源完全一致且宽=2',
      readerR1.buf.equals(revisionPng(1)) && readPngDimensions(readerR1.buf).width === 2,
      `bytes=${readerR1.buf.length}`);

    // 换修订
    const revSwitch = await setRevision(ports.source, 2);
    check('素材源切换到修订 r2 返回 ok', revSwitch.status === 200 && revSwitch.body?.revision === 2, JSON.stringify(revSwitch.body?.state?.revision));
    const studioR2 = await fetchAsset(ports.studio);
    const readerR2 = await fetchAsset(ports.reader);
    const srcR2 = await fetchAsset(ports.source, '/media/frame.png');
    const dimsR2 = readPngDimensions(srcR2.buf);
    check('修订 r2: 三源字节均为新 PNG 且宽度仍=2（高度=4）',
      srcR2.buf.equals(revisionPng(2)) && dimsR2.width === 2 && dimsR2.height === 4
        && studioR2.buf.equals(revisionPng(2)) && readerR2.buf.equals(revisionPng(2)),
      JSON.stringify(dimsR2));
    check('修订 r2 与 r1 正文长度不同（换修订真实生效）',
      revisionPng(2).length !== revisionPng(1).length,
      `r1=${revisionPng(1).length}B, r2=${revisionPng(2).length}B`);
    check('r2 制作席仍带 TAO、普通席仍无 TAO', studioR2.tao === '*' && readerR2.tao === null,
      `studio TAO=${studioR2.tao}, reader TAO=${readerR2.tao}`);

    const badRev = await setRevision(ports.source, 9);
    check('非法修订号 rev=9 被拒绝(400)且当前修订保持 2',
      badRev.status === 400 && (await fetchJson(`http://127.0.0.1:${ports.source}/control/state`)).body.revision === 2,
      `status=${badRev.status}`);

    const notFound = await fetchAsset(ports.studio, '/no-such-asset.png').catch((e) => ({ status: 'ERR', error: e.message }));
    // fetchAsset 对 404 仍返回对象（不抛），这里直接用 fetch 复核。
    const nfRes = await fetch(`http://127.0.0.1:${ports.studio}/no-such-asset.png`);
    check('席位未知路径返回 404', nfRes.status === 404, `status=${nfRes.status}`);

    const travRaw = await rawRequest(ports.portal, '/../../../../etc/passwd');
    check('静态服务原始路径穿越被拦截（404 且无 /etc/passwd 内容）',
      travRaw.status === 404 && !travRaw.body.includes('root:'), `status=${travRaw.status}`);
    const travEnc = await rawRequest(ports.portal, '/%2e%2e/%2e%2e/%2e%2e/etc/passwd');
    check('编码路径穿越被拦截（403/404 且无敏感内容）',
      (travEnc.status === 403 || travEnc.status === 404) && !travEnc.body.includes('root:'),
      `status=${travEnc.status}`);

    // 回到 r1 并清零计数，进入浏览器场景。
    await setRevision(ports.source, 1);
    await resetCounters(ports.source, false);

    // ---------- 2. Chrome CDP 矩阵：两种访问次序 × 两个修订 ----------
    section('2. 本机 Chrome（CDP）真实浏览器矩阵');
    chrome = await launchChrome({ profileDir: path.join(WORKSPACE_ROOT, '.run', `chrome-profile-${Date.now()}`) });
    check('Chrome 已启动并开放 CDP', Boolean(chrome.version), chrome.version);

    const expectedBytes = { 1: revisionPng(1).length, 2: revisionPng(2).length };

    await runMatrixScenario(chrome, {
      label: 'r1-次序交换(普通席先)',
      baseOrigin: `http://127.0.0.1:${ports.portal}`,
      order: 'reader-first',
      revisionLabel: 'r1-reader-first',
      studioPort: ports.studio, readerPort: ports.reader,
      expectedBytesByRev: expectedBytes, revision: 1,
      shotName: 'matrix-r1-reader-first.png',
    });

    await resetCounters(ports.source, false);
    await runMatrixScenario(chrome, {
      label: 'r1-制作席先(基线次序)',
      baseOrigin: `http://127.0.0.1:${ports.portal}`,
      order: 'studio-first',
      revisionLabel: 'r1-studio-first',
      studioPort: ports.studio, readerPort: ports.reader,
      expectedBytesByRev: expectedBytes, revision: 1,
      shotName: 'matrix-r1-studio-first.png',
    });

    await setRevision(ports.source, 2);
    await resetCounters(ports.source, { keepRevision: true });
    await runMatrixScenario(chrome, {
      label: 'r2-次序交换(普通席先)',
      baseOrigin: `http://127.0.0.1:${ports.portal}`,
      order: 'reader-first',
      revisionLabel: 'r2-reader-first',
      studioPort: ports.studio, readerPort: ports.reader,
      expectedBytesByRev: expectedBytes, revision: 2,
      shotName: 'matrix-r2-reader-first.png',
    });

    await resetCounters(ports.source, { keepRevision: true });
    await runMatrixScenario(chrome, {
      label: 'r2-制作席先(基线次序)',
      baseOrigin: `http://127.0.0.1:${ports.portal}`,
      order: 'studio-first',
      revisionLabel: 'r2-studio-first',
      studioPort: ports.studio, readerPort: ports.reader,
      expectedBytesByRev: expectedBytes, revision: 2,
      shotName: 'matrix-r2-studio-first.png',
    });

    // ---------- 3. 任意本地静态服务（python http.server）托管同一入口 ----------
    section('3. 通用静态服务入口（python3 -m http.server 托管 web/）');
    pythonStatic = await startPythonStatic();
    check('python3 静态服务已启动', true, `port=${pythonStatic.port}`);
    await setRevision(ports.source, 1);
    await resetCounters(ports.source, false);
    await runMatrixScenario(chrome, {
      label: 'python静态入口-r1-制作席先',
      baseOrigin: `http://127.0.0.1:${pythonStatic.port}`,
      order: 'studio-first',
      revisionLabel: 'r1-on-python-static',
      studioPort: ports.studio, readerPort: ports.reader,
      expectedBytesByRev: expectedBytes, revision: 1,
      shotName: 'matrix-python-static.png',
    });
    await pythonStatic.stop();
    pythonStatic = null;

    // ---------- 4. 席位自带看图页 ----------
    section('4. 两个席位自带看图页的真实解码');
    await runSeatPageCheck(chrome, 'studio', ports.studio, 'seat-studio.png');
    await runSeatPageCheck(chrome, 'reader', ports.reader, 'seat-reader.png');
  } catch (err) {
    failures += 1;
    console.error('\n核验脚本发生未捕获异常:', err);
    results.push({ name: '脚本执行', ok: false, detail: err.stack || err.message });
  } finally {
    if (chrome) {
      section('5. 清理');
      await chrome.close().catch(() => {});
    }
    if (pythonStatic) await pythonStatic.stop().catch(() => {});
    if (launch) await launch.stop().catch(() => {});
  }

  // ---------- 报告 ----------
  const finishedAt = new Date();
  const passed = results.filter((r) => r.ok).length;
  const summary = {
    task: '两席同名 PNG Resource Timing / Timing-Allow-Origin 约定',
    mode: EXTERNAL ? 'external' : 'managed-ephemeral-ports',
    startedAt: startedAt.toISOString(),
    finishedAt: finishedAt.toISOString(),
    node: process.version,
    chrome: null,
    ports,
    total: results.length,
    passed,
    failed: failures,
    checks: results,
    scenarios: scenarioReports.map((s) => ({
      label: s.label,
      url: s.url,
      pageError: s.pageError,
      issues: s.issues,
      pass: s.report?.pass ?? false,
      orderedRoles: s.report?.config?.orderedRoles ?? null,
      studio: s.report?.seats?.studio ? {
        naturalWidth: s.report.seats.studio.naturalWidth,
        naturalHeight: s.report.seats.studio.naturalHeight,
        entryCount: s.report.seats.studio.entryCount,
        timing: s.report.seats.studio.timing,
      } : null,
      reader: s.report?.seats?.reader ? {
        naturalWidth: s.report.seats.reader.naturalWidth,
        naturalHeight: s.report.seats.reader.naturalHeight,
        entryCount: s.report.seats.reader.entryCount,
        timing: s.report.seats.reader.timing,
      } : null,
    })),
  };
  if (chrome) summary.chrome = chrome.version;
  fs.writeFileSync(path.join(REPORT_DIR, 'verify-report.json'), JSON.stringify(summary, null, 2));

  console.log(`\n========== 汇总 ==========`);
  console.log(`检查项 ${results.length}：通过 ${passed}，失败 ${failures}`);
  console.log(`JSON 报告: ${path.join(REPORT_DIR, 'verify-report.json')}`);
  console.log(`截图目录: ${SHOT_DIR}`);
  process.exit(failures === 0 ? 0 : 1);
}

main().catch((err) => {
  console.error('verify 致命错误:', err);
  process.exit(2);
});
