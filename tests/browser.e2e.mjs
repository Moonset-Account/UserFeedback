// 真实浏览器端到端测试：用本机 Chrome（headless）经 DevTools 协议驱动。
// 全程只访问 127.0.0.1 的本地静态服务；不联网。
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, rm, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { CDPSession, waitFor, fetchJson, connectBrowser, newPage } from './cdp.mjs';

const ROOT = resolve(fileURLToPath(new URL('..', import.meta.url)));
const CHROME =
  process.env.CHROME_BIN ||
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

let serveProc;
let chromeProc;
let userDir;
let base;
let browser;
let page;
const consoleErrors = [];

function startServe() {
  return new Promise((resolvePromise, reject) => {
    const proc = spawn(process.execPath, [join(ROOT, 'scripts/serve.mjs')], {
      env: { ...process.env, PORT: '0' },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let settled = false;
    const onData = (chunk) => {
      const text = chunk.toString();
      const match = text.match(/at (http:\/\/[\d.]+:\d+\/)/);
      if (match && !settled) {
        settled = true;
        resolvePromise({ proc, url: match[1] });
      }
    };
    proc.stdout.on('data', onData);
    proc.stderr.on('data', (chunk) => process.stderr.write(`[serve] ${chunk}`));
    proc.on('exit', (code) => {
      if (!settled) reject(new Error(`serve exited early with ${code}`));
    });
    setTimeout(() => { if (!settled) reject(new Error('serve startup timeout')); }, 10000).unref();
  });
}

async function launchChrome(reuseDir) {
  userDir = reuseDir || (await mkdtemp(join(tmpdir(), 'hmac-desk-chrome-')));
  // 复用 profile 时，旧的 DevToolsActivePort 会残留上次的端口号；先清掉再等新值。
  await rm(join(userDir, 'DevToolsActivePort'), { force: true });
  const proc = spawn(CHROME, [
    '--headless=new',
    '--remote-debugging-port=0',
    `--user-data-dir=${userDir}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-sync',
    '--disable-background-networking',
    '--disable-component-update',
    '--disable-default-apps',
    '--disable-features=Translate,OptimizationHints,MediaRouter',
    '--metrics-recording-only',
    '--mute-audio',
    '--disable-gpu',
    'about:blank',
  ], { stdio: ['ignore', 'ignore', 'pipe'] });
  proc.stderr.on('data', (chunk) => process.stderr.write(`[chrome] ${chunk}`));
  const portFile = join(userDir, 'DevToolsActivePort');
  const port = await waitFor(async () => {
    try {
      const raw = await readFile(portFile, 'utf8');
      const first = raw.split('\n')[0].trim();
      return first ? Number(first) : null;
    } catch { return null; }
  }, { timeout: 20000, label: 'DevToolsActivePort' });
  return { proc, port };
}

async function stopChrome(proc) {
  if (!proc || proc.exitCode !== null) return;
  proc.kill('SIGTERM');
  await Promise.race([
    new Promise((r) => proc.once('exit', r)),
    delay(5000).then(() => { try { proc.kill('SIGKILL'); } catch { /* ignore */ } }),
  ]);
}

function collectErrors(sessionId) {
  browser.session.on('Runtime.exceptionThrown', (params) => {
    consoleErrors.push(params.exceptionDetails?.text || 'exception');
  }, sessionId);
  browser.session.on('Log.entryAdded', (params) => {
    if (params.entry.level === 'error') consoleErrors.push(params.entry.text);
  }, sessionId);
  browser.session.on('Runtime.consoleAPICalled', (params) => {
    if (params.type === 'error') {
      consoleErrors.push(params.args.map((a) => a.value ?? a.description ?? '').join(' '));
    }
  }, sessionId);
}

async function evaluate(expression) {
  const { result, exceptionDetails } = await browser.session.send(
    'Runtime.evaluate',
    { expression, awaitPromise: true, returnByValue: true, userGesture: true },
    page.sessionId,
  );
  if (exceptionDetails) {
    throw new Error(`page eval failed: ${exceptionDetails.exception?.description || exceptionDetails.text}`);
  }
  return result.value;
}

async function openApp() {
  page = await newPage(browser.session);
  await browser.session.send('Runtime.enable', {}, page.sessionId);
  await browser.session.send('Log.enable', {}, page.sessionId);
  collectErrors(page.sessionId);
  await browser.session.send('Page.enable', {}, page.sessionId);
  await browser.session.send('Page.navigate', { url: base }, page.sessionId);
  await waitFor(
    async () => evaluate('typeof window.__desk === "object" && typeof window.__desk.survey === "function"'),
    { timeout: 20000, label: 'app bootstrap' },
  );
  return evaluate('window.__desk.survey()');
}

before(async () => {
  const serve = await startServe();
  serveProc = serve.proc;
  base = serve.url;
  const chrome = await launchChrome();
  chromeProc = chrome.proc;
  browser = await connectBrowser(chrome.port);
});

after(async () => {
  await stopChrome(chromeProc);
  if (serveProc) serveProc.kill('SIGTERM');
  if (userDir) await rm(userDir, { recursive: true, force: true });
});

test('页面在 CSP 下正常启动，两席钥匙就绪且各自不可导出', async () => {
  const survey = await openApp();
  assert.equal(survey.seats.length, 2);
  for (const seat of survey.seats) {
    assert.equal(seat.hasKey, true, `${seat.seatId} 应有钥匙`);
    assert.equal(seat.extractable, false, `${seat.seatId} 记录必须标记为不可导出`);
    assert.match(seat.fingerprint, /^[0-9a-f]{24}$/);
  }
  assert.notEqual(survey.seats[0].fingerprint, survey.seats[1].fingerprint);

  for (const seatId of ['seat-alpha', 'seat-beta']) {
    const probe = await evaluate(`window.__desk.probeExport(${JSON.stringify(seatId)})`);
    for (const [format, name] of Object.entries(probe.viaProbe)) {
      assert.notEqual(name, 'EXPORTED', `${seatId} 的 ${format} 导出必须被拒`);
    }
  }
  assert.deepEqual(consoleErrors, [], '不应有 CSP/脚本错误');
});

test('两席对同一 UTF-8 正文签名；本席可验，跨席不通过；读回记录无法导出裸密钥', async () => {
  const text = '同一串 UTF-8 正文：审签席 / Note ✦ 中文标点。';
  const noteId = 'NOTE-SHARED-001';
  const noteA = await evaluate(`window.__desk.sign('seat-alpha', ${JSON.stringify(noteId)}, ${JSON.stringify(text)})`);
  const noteB = await evaluate(`window.__desk.sign('seat-beta', ${JSON.stringify(noteId)}, ${JSON.stringify(text)})`);

  assert.equal(noteA.id, noteId);
  assert.equal(noteB.id, noteId);
  assert.equal(noteA.signature.length, 64);
  assert.equal(noteB.signature.length, 64);
  assert.notEqual(noteA.signature, noteB.signature, '同正文不同钥匙必须产生不同签名');

  const vAA = await evaluate(`window.__desk.verify('seat-alpha', ${JSON.stringify(noteA)})`);
  const vBA = await evaluate(`window.__desk.verify('seat-beta', ${JSON.stringify(noteA)})`);
  const vBB = await evaluate(`window.__desk.verify('seat-beta', ${JSON.stringify(noteB)})`);
  const vAB = await evaluate(`window.__desk.verify('seat-alpha', ${JSON.stringify(noteB)})`);
  assert.equal(vAA.ok, true, '甲签甲验应通过');
  assert.equal(vBA.ok, false, '甲签乙验必须不通过（即便编号一致）');
  assert.equal(vBB.ok, true, '乙签乙验应通过');
  assert.equal(vAB.ok, false, '乙签甲验必须不通过');

  const notes = await evaluate('window.__desk.listNotes()');
  assert.equal(notes.length, 2, '同编号两席各自保留独立记录');

  // 读回记录（从 IndexedDB 取回的对象）里不含任何裸密钥字段。
  for (const note of notes) {
    const recordText = JSON.stringify(note);
    assert.equal(typeof note.signature, 'string');
    assert.equal(note.signature.length, 64);
    assert.ok(!('key' in note) && !('secret' in note) && !('raw' in note), '记录不得含密钥字段');
    assert.ok(!recordText.includes('"key":'), '记录序列化后不得出现 key 字段');
  }
});

test('浏览器关闭页面后再进入：同席仍验过原便笺，异席仍不通过，指纹不变', async () => {
  const beforeSurvey = await evaluate('window.__desk.survey()');
  await browser.session.send('Target.closeTarget', { targetId: page.targetId });
  await delay(300);
  const afterSurvey = await openApp();
  const beforeBySeat = Object.fromEntries(beforeSurvey.seats.map((s) => [s.seatId, s]));
  for (const seat of afterSurvey.seats) {
    assert.equal(seat.fingerprint, beforeBySeat[seat.seatId].fingerprint, `${seat.seatId} 重开后指纹必须一致`);
    assert.equal(seat.extractable, false);
  }
  const notes = await evaluate('window.__desk.listNotes()');
  const a = notes.find((n) => n.seatId === 'seat-alpha' && n.id === 'NOTE-SHARED-001');
  const b = notes.find((n) => n.seatId === 'seat-beta' && n.id === 'NOTE-SHARED-001');
  assert.ok(a && b, '重开后两席记录仍在');
  assert.equal((await evaluate(`window.__desk.verify('seat-alpha', ${JSON.stringify(a)})`)).ok, true);
  assert.equal((await evaluate(`window.__desk.verify('seat-beta', ${JSON.stringify(b)})`)).ok, true);
  assert.equal((await evaluate(`window.__desk.verify('seat-beta', ${JSON.stringify(a)})`)).ok, false);
  assert.equal((await evaluate(`window.__desk.verify('seat-alpha', ${JSON.stringify(b)})`)).ok, false);
});

test('清空公共页面缓存后，钥匙仍在，原便笺仍可验', async () => {
  // 先在 Web Storage 与 Cache Storage 里制造“公共缓存”痕迹。
  await evaluate(`(async () => {
    localStorage.setItem('public-demo', 'x');
    sessionStorage.setItem('public-demo', 'y');
    if ('caches' in window) { const c = await caches.open('public-page'); await c.put('/probe.txt', new Response('z')); }
    return true;
  })()`);
  const cleared = await evaluate('window.__desk.clearPublicCache()');
  assert.equal(cleared.seatsIntact, true);
  const leftover = await evaluate(`(async () => ({
    local: localStorage.length, session: sessionStorage.length,
    caches: 'caches' in window ? (await caches.keys()).length : 0
  }))()`);
  assert.deepEqual(leftover, { local: 0, session: 0, caches: 0 });
  const note = (await evaluate('window.__desk.listNotes()')).find((n) => n.id === 'NOTE-SHARED-001' && n.seatId === 'seat-alpha');
  assert.equal((await evaluate(`window.__desk.verify('seat-alpha', ${JSON.stringify(note)})`)).ok, true);
});

test('关闭数据库连接再打开：原钥匙仍可签验，读回记录仍无法导出裸字节', async () => {
  const closed = await evaluate('window.__desk.closeDB()');
  assert.equal(closed.isOpen, false);
  const reopened = await evaluate('window.__desk.reopenDB()');
  assert.equal(reopened.isOpen, true);
  assert.ok(reopened.version >= 2);

  const text = '重开数据库后的补充正文 ✓';
  const note = await evaluate(`window.__desk.sign('seat-alpha', 'NOTE-REOPEN-001', ${JSON.stringify(text)})`);
  assert.equal((await evaluate(`window.__desk.verify('seat-alpha', ${JSON.stringify(note)})`)).ok, true);
  assert.equal((await evaluate(`window.__desk.verify('seat-beta', ${JSON.stringify(note)})`)).ok, false);

  const fromRecords = (await evaluate('window.__desk.listNotes()')).find((n) => n.id === 'NOTE-REOPEN-001');
  assert.ok(!('key' in fromRecords), '取回记录不得含密钥');
  for (const seatId of ['seat-alpha', 'seat-beta']) {
    const probe = await evaluate(`window.__desk.probeExport(${JSON.stringify(seatId)})`);
    assert.notEqual(probe.viaProbe.raw, 'EXPORTED');
    assert.equal(probe.recordExtractable, false);
  }
});

test('真实 UI：点击签名与验签按钮，结果样式为 ok；跨席在记录下拉里验签为 bad', async () => {
  const text = 'UI 交互测试正文';
  const noteId = 'NOTE-UI-001';
  const result = await evaluate(`(async () => {
    const panel = document.querySelector('[data-seat-id="seat-beta"]');
    const idInput = panel.querySelector('[data-role="note-id"]');
    const textArea = panel.querySelector('[data-role="note-text"]');
    idInput.value = ${JSON.stringify(noteId)};
    textArea.value = ${JSON.stringify(text)};
    idInput.dispatchEvent(new Event('input', { bubbles: true }));
    textArea.dispatchEvent(new Event('input', { bubbles: true }));
    panel.querySelector('[data-action="sign"]').click();
    await new Promise((r) => setTimeout(r, 400));
    panel.querySelector('[data-action="verify-form"]').click();
    await new Promise((r) => setTimeout(r, 400));
    const verifyClass = panel.querySelector('[data-role="result"]').className;
    return { verifyClass };
  })()`);
  assert.match(result.verifyClass, /\bok\b/, '本席验签结果应为 ok 样式');

  const cross = await evaluate(`(async () => {
    const panel = document.querySelector('[data-seat-id="seat-alpha"]');
    const select = panel.querySelector('[data-role="note-select"]');
    const opt = [...select.options].find((o) => o.value.endsWith('::NOTE-UI-001') && o.value.startsWith('seat-beta'));
    if (!opt) throw new Error('missing beta note option: ' + [...select.options].map(o => o.value).join(','));
    select.value = opt.value;
    panel.querySelector('[data-action="verify-record"]').click();
    await new Promise((r) => setTimeout(r, 400));
    return panel.querySelector('[data-role="result"]').className;
  })()`);
  assert.match(cross, /\bbad\b/, '跨席读回记录验签应为 bad 样式');
  assert.deepEqual(consoleErrors, [], '整页流程不应有脚本/CSP 错误');
});

test('本页内置自检在真实浏览器中全部通过', async () => {
  const report = await evaluate('window.__desk.selfTest()');
  assert.equal(report.total, report.checks.length);
  assert.equal(report.passed, report.total, `未通过项：${report.checks.filter((c) => !c.ok).map((c) => c.name).join('；')}`);
});

test('关闭浏览器进程再重新打开同一 profile：指纹与记录都保留，跨席仍不通过', async () => {
  const fingerprintsBefore = Object.fromEntries((await evaluate('window.__desk.survey()')).seats.map((s) => [s.seatId, s.fingerprint]));
  await browser.session.send('Target.closeTarget', { targetId: page.targetId });
  browser.session.close();
  await stopChrome(chromeProc);

  const relaunched = await launchChrome(userDir);
  chromeProc = relaunched.proc;
  browser = await connectBrowser(relaunched.port);
  const survey = await openApp();
  for (const seat of survey.seats) {
    assert.equal(seat.fingerprint, fingerprintsBefore[seat.seatId], `${seat.seatId} 进程重启后指纹必须一致`);
    assert.equal(seat.extractable, false);
  }
  const notes = await evaluate('window.__desk.listNotes()');
  assert.ok(notes.length >= 4, '进程重启后记录应保留');
  const a = notes.find((n) => n.seatId === 'seat-alpha' && n.id === 'NOTE-SHARED-001');
  assert.ok(a);
  assert.equal((await evaluate(`window.__desk.verify('seat-alpha', ${JSON.stringify(a)})`)).ok, true);
  assert.equal((await evaluate(`window.__desk.verify('seat-beta', ${JSON.stringify(a)})`)).ok, false);
  const probe = await evaluate('window.__desk.probeExport("seat-alpha")');
  assert.notEqual(probe.viaProbe.raw, 'EXPORTED');
  assert.deepEqual(consoleErrors, [], '整页流程不应有脚本/CSP 错误');
});
