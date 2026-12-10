/* 浏览器端到端验证：真实的无头 Chrome + 本地 HTTP 静态服务。
 * 只访问 127.0.0.1，不联网、不读取凭据。若本机没有 Chrome，则整组跳过并说明原因。
 */
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from '../tools/serve.mjs';
import { launchChrome, evaluate, waitFor } from '../tools/cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const SITE = path.join(ROOT, 'site');

const demo = JSON.parse(fs.readFileSync(path.join(SITE, 'data/demo.json'), 'utf8'));
const swap = JSON.parse(fs.readFileSync(path.join(SITE, 'data/swap.json'), 'utf8'));

let app;
let chrome;
let baseUrl;
let net;
let launchError = null;
let pageErrors = [];

function resetLedger() {
  net.requests = [];
  net.responses = new Map();
  net.finished = [];
  net.dataReceived = new Map();
}

before(async () => {
  app = createServer({ site: SITE });
  const addr = await app.listen(0, '127.0.0.1');
  baseUrl = `http://127.0.0.1:${addr.port}`;
  try {
    chrome = await launchChrome();
  } catch (err) {
    launchError = err;
    return;
  }
  await chrome.cdp.send('Page.enable');
  await chrome.cdp.send('Network.enable');
  net = { requests: [], responses: new Map(), finished: [], dataReceived: new Map() };
  pageErrors = [];
  chrome.cdp.on((method, params) => {
    if (method === 'Runtime.exceptionThrown') {
      pageErrors.push(params.exceptionDetails && (params.exceptionDetails.text ||
        (params.exceptionDetails.exception && params.exceptionDetails.exception.description)) || '未知异常');
    } else if (method === 'Runtime.consoleAPICalled' && params.type === 'error') {
      pageErrors.push('console.error: ' + params.args.map((a) => a.value || a.description || '').join(' '));
    } else if (method === 'Network.requestWillBeSent') {
      net.requests.push({ url: params.request.url, type: params.type, ts: params.timestamp });
    } else if (method === 'Network.responseReceived') {
      net.responses.set(params.requestId, { url: params.response.url, status: params.response.status });
    } else if (method === 'Network.dataReceived') {
      // dataLength 是响应正文的编码字节数（不含响应头），与服务器实际发出的字节一一对应
      net.dataReceived.set(params.requestId, (net.dataReceived.get(params.requestId) || 0) + params.dataLength);
    } else if (method === 'Network.loadingFinished') {
      const meta = net.responses.get(params.requestId);
      if (meta) {
        net.finished.push({
          requestId: params.requestId,
          url: meta.url,
          status: meta.status,
          bytes: net.dataReceived.get(params.requestId) || 0,
        });
      }
    }
  });
  await chrome.cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
  await chrome.cdp.send('Runtime.enable');
});

after(async () => {
  if (chrome) await chrome.close();
  if (app) await app.close();
});

function skipIfNoChrome(t) {
  if (launchError) {
    t.skip('本机未找到可用 Chrome/Chromium：' + launchError.message);
    return true;
  }
  return false;
}

async function openPage() {
  await resetServer();
  resetLedger();
  pageErrors = [];
  await chrome.cdp.send('Page.navigate', { url: baseUrl + '/' });
  await waitFor(chrome.cdp, 'document.readyState === "complete" && !!window.__paste', { timeout: 15000 });
  await evaluate(chrome.cdp, 'window.__paste.reset()');
  await new Promise((r) => setTimeout(r, 150));
  resetLedger();
}

/* 任何页面异常、console.error、失败的资源请求都不允许悄悄发生。 */
async function assertNoPageErrors(t) {
  await new Promise((r) => setTimeout(r, 200));
  const failed = net.finished.filter((x) => x.status >= 400);
  assert.equal(pageErrors.length, 0, '页面出现异常：' + pageErrors.join(' | '));
  assert.equal(failed.length, 0, '有请求失败：' + failed.map((f) => f.status + ' ' + f.url).join(', '));
  if (pageErrors.length || failed.length) t.diagnostic('异常/失败请求已记录');
}

async function resetServer() {
  await fetch(baseUrl + '/__control/reset', { method: 'POST' });
}

function coverFinished() {
  return net.finished.filter((x) => /\/cover-r\d+\.svg$/.test(x.url));
}
function bodyFinished() {
  return net.finished.filter((x) => /\/body-r\d+\.txt$/.test(x.url));
}

async function settleNetwork() {
  await new Promise((r) => setTimeout(r, 250));
}

async function setDelay(match, ms) {
  const res = await fetch(baseUrl + '/__control/delay', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ match, ms }),
  });
  assert.equal(res.status, 200);
}

test('浏览器：冷开 37 印位，网络层只下载 3 份封面，合计 6144 字节', async (t) => {
  if (skipIfNoChrome(t)) return;
  await openPage();

  const result = await evaluate(chrome.cdp, `(async () => {
    const t0 = performance.now();
    await window.__paste.cold();
    const t1 = performance.now();
    return {
      ms: t1 - t0,
      ready: window.__paste.ready(),
      rows: window.__paste.rows(),
      snapshot: window.__paste.snapshot(),
    };
  })()`);

  assert.equal(result.rows.length, 37);
  assert.equal(result.snapshot.slots.filter((s) => s.phase === 'stable').length, 37);
  assert.ok(result.ready);

  await settleNetwork();
  const covers = coverFinished();
  assert.equal(covers.length, 3, '网络面板中封面真实下载应为 3 次');
  assert.equal(covers.reduce((n, x) => n + x.bytes, 0), 6144,
    '封面实际响应正文合计应为 6144 字节，实际 ' + covers.map((c) => c.url.split('/').pop() + '=' + c.bytes).join(','));
  assert.equal(bodyFinished().length, 3);
  assert.equal(bodyFinished().reduce((n, x) => n + x.bytes, 0), 6144);
  assert.equal(result.snapshot.stats.cover.bytes, 6144);
  assert.equal(result.snapshot.stats.body.bytes, 6144);

  // 印位顺序、显示名、修订、正文首行、封面哈希都不串位
  const rows = result.rows.slice().sort((a, b) => a.order - b.order);
  rows.forEach((row, i) => {
    const src = demo.slots[i];
    const rev = demo.revisions.find((r) => r.addr === src.addr).rev;
    assert.equal(row.order, i + 1);
    assert.equal(row.name, src.name, '显示名不得串位');
    assert.equal(row.rev, rev, '修订必须匹配清单');
    assert.equal(row.phase, 'stable');
    assert.ok(row.bodyFirstLine.startsWith('修订 ' + rev + ' '), row.bodyFirstLine);
    assert.ok(row.hasSrc, '稳定印位必须有封面');
    assert.equal(row.imgRev, rev);
  });

  const hashesByRev = new Map();
  for (const s of result.snapshot.slots) {
    if (!hashesByRev.has(s.rev)) hashesByRev.set(s.rev, new Set());
    hashesByRev.get(s.rev).add(s.coverHash);
  }
  assert.equal(hashesByRev.size, 3);
  for (const [rev, hashes] of hashesByRev) assert.equal(hashes.size, 1, rev + ' 封面哈希应唯一');
  const all = new Set([...hashesByRev.values()].map((s) => [...s][0]));
  assert.equal(all.size, 3, '三个修订的封面必须互不相同');

  // 文件名不串：每个印位正文/封面自述的文件名必须与它自己地址下的索引一致
  for (const slot of result.snapshot.slots) {
    const idx = JSON.parse(fs.readFileSync(path.join(SITE, 'content', slot.addr, 'index.json'), 'utf8'));
    assert.equal(slot.coverFile, idx.cover, slot.id + ' 封面文件名串位');
    assert.equal(slot.bodyFile, idx.body, slot.id + ' 正文文件名串位');
    assert.match(slot.body, new RegExp('address=' + slot.addr));
    assert.match(slot.body, new RegExp('file=' + idx.body.replace('.', '\\.')));
  }

  t.diagnostic(`冷开到首个稳定渲染：${result.ms.toFixed(1)} ms；封面请求 ${covers.length} 次；用户可见 DOM 行 ${result.rows.length}`);
  await assertNoPageErrors(t);
});

test('浏览器：换版时旧地址慢速返回，稳定预览仍匹配新修订', async (t) => {
  if (skipIfNoChrome(t)) return;
  await openPage();

  // 旧地址 c5d6e7f8-0711 在服务器端延迟 1200 ms，模拟“旧地址仍可慢速返回”；
  // 冷开尚未收齐时立刻换版，使旧地址的请求真正处于在途状态。
  await setDelay(swap.switched.fromAddr, 1200);

  const result = await evaluate(chrome.cdp, `(async () => {
    const cold = window.__paste.cold();
    await new Promise((r) => setTimeout(r, 120));
    const t0 = performance.now();
    const swap = window.__paste.swap();
    await Promise.all([cold, swap]);
    const t1 = performance.now();
    return { ms: t1 - t0, snapshot: window.__paste.snapshot(), rows: window.__paste.rows() };
  })()`);

  const target = result.snapshot.slots.find((s) => s.id === swap.switched.slotId);
  assert.equal(target.addr, swap.switched.toAddr);
  assert.equal(target.rev, 'r3');
  assert.equal(target.phase, 'stable');
  assert.ok(result.snapshot.staleIgnored >= 1, '旧地址迟到响应必须被丢弃');

  // 换版后所有印位都匹配 swap 清单
  result.rows.forEach((row) => {
    const src = swap.slots[row.order - 1];
    const rev = swap.revisions.find((r) => r.addr === src.addr).rev;
    assert.equal(row.name, src.name);
    assert.equal(row.rev, rev);
    assert.equal(row.phase, 'stable');
    assert.ok(row.bodyFirstLine.startsWith('修订 ' + rev + ' '));
  });

  // 整段会话（冷开 + 换版）封面真实下载仍只有三份
  await settleNetwork();
  assert.equal(coverFinished().length, 3, '整段会话封面真实下载应为 3 次');
  assert.equal(coverFinished().reduce((n, x) => n + x.bytes, 0), 6144);
  assert.equal(result.snapshot.stats.cover.bytes, 6144);

  await resetServer();
  t.diagnostic(`换版到全部稳定：${result.ms.toFixed(1)} ms；陈旧响应丢弃 ${result.snapshot.staleIgnored} 次`);
  await assertNoPageErrors(t);
});

test('浏览器：换版后旧地址的慢速响应不会让任何印位闪回旧修订', async (t) => {
  if (skipIfNoChrome(t)) return;
  await openPage();

  await setDelay(swap.switched.fromAddr, 900);

  const observed = await evaluate(chrome.cdp, `(async () => {
    const seen = [];
    const target = ${JSON.stringify(swap.switched.slotId)};
    const timer = setInterval(() => {
      const row = document.querySelector('[data-slot-id="' + target + '"]');
      if (row && row.dataset.phase === 'stable') seen.push(row.dataset.rev + '@' + window.__paste.snapshot().manifestRev);
    }, 10);
    const cold = window.__paste.cold();
    await new Promise((r) => setTimeout(r, 120));
    const swap = window.__paste.swap();
    await Promise.all([cold, swap]);
    await new Promise((r) => setTimeout(r, 1500));
    clearInterval(timer);
    const s = window.__paste.snapshot();
    return { seen, staleIgnored: s.staleIgnored, finalRev: document.querySelector('[data-slot-id="' + target + '"]').dataset.rev };
  })()`);

  assert.equal(observed.finalRev, 'r3');
  assert.ok(observed.staleIgnored >= 1, '旧地址迟到响应必须被丢弃');
  // 换版清单生效后，该印位的稳定态只允许是新修订
  const afterSwap = observed.seen.filter((x) => x.endsWith('@pub-2026-12-11-b'));
  assert.ok(afterSwap.length > 0, '换版后应观察到稳定态');
  assert.ok(afterSwap.every((x) => x.startsWith('r3@')), '换版后稳定态不得回到旧修订：' + afterSwap.join(','));
  await resetServer();
  await assertNoPageErrors(t);
});

test('浏览器：四轮在冷开/换版之间来回，封面总量始终不超过 6144 字节', async (t) => {
  if (skipIfNoChrome(t)) return;
  await openPage();

  const result = await evaluate(chrome.cdp, `(async () => {
    const out = [];
    for (let i = 0; i < 4; i++) {
      await (i % 2 === 0 ? window.__paste.swap() : window.__paste.cold());
      const s = window.__paste.snapshot();
      out.push({ rev: s.manifestRev, coverBytes: s.stats.cover.bytes, coverReq: s.stats.cover.requests,
                 stable: s.slots.filter((x) => x.phase === 'stable').length });
    }
    return out;
  })()`);

  for (const round of result) {
    assert.equal(round.stable, 37);
    assert.equal(round.coverBytes, 6144);
    assert.equal(round.coverReq, 3);
  }
  assert.equal(coverFinished().length, 3);
  await resetServer();
  await assertNoPageErrors(t);
});
