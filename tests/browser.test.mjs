// 端到端：真实无头浏览器打开本地服务，检查两个窗口的接纳/拒绝、网络请求仅含公开资料。
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from '../tools/serve.mjs';
import { launchChrome } from '../tools/cdp.mjs';

const CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const CHROME_AVAILABLE = await import('node:fs/promises')
  .then((fs) => fs.access(CHROME).then(() => true, () => false));

let server;
let base;
let browser;

before(async () => {
  if (!CHROME_AVAILABLE) return;
  server = createServer();
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  base = `http://127.0.0.1:${server.address().port}`;
});

after(async () => {
  if (browser) await browser.close();
  if (server) await new Promise((resolve) => server.close(resolve));
});

async function pageEval(browserRef, expression) {
  const result = await browserRef.client.send(
    'Runtime.evaluate',
    { expression, returnByValue: true, awaitPromise: true },
    browserRef.sessionId,
  );
  if (result.result.exceptionDetails) {
    throw new Error(`页面脚本异常：${JSON.stringify(result.result.exceptionDetails)}`);
  }
  return result.result.result.value;
}

async function waitFor(browserRef, expression, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await pageEval(browserRef, expression)) return;
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error(`等待超时：${expression}`);
}

const READ_PANES = `(() => {
  const gather = (sel) => [...document.querySelectorAll(sel)].map((li) => ({
    status: li.classList.contains('accepted') ? 'accepted' : 'rejected',
    messageNo: li.querySelector('.msgno')?.textContent ?? '',
    fingerprint: li.querySelector('.fingerprint')?.textContent ?? '',
    detail: li.querySelector('.detail')?.textContent ?? '',
  }));
  return {
    outgoing: gather('#outgoing-results li'),
    incoming: gather('#incoming-results li'),
    stats: document.getElementById('stats').textContent,
    auditRows: [...document.querySelectorAll('#audit-rows tr')].map((tr) =>
      [...tr.querySelectorAll('td')].map((td) => td.textContent)),
    auditTotal: document.getElementById('audit-total').textContent,
  };
})()`;

test('浏览器端：两窗均接纳、改文拒绝、只下载出现的指纹、证书合计 ≤4096', { skip: !CHROME_AVAILABLE && '本机无 Chrome' }, async () => {
  browser = await launchChrome();
  const requests = [];
  browser.client.onEvent((msg) => {
    if (msg.method === 'Network.requestWillBeSent') requests.push(msg.params.request.url);
  });
  await browser.client.send('Network.enable', {}, browser.sessionId);
  await browser.client.send('Page.enable', {}, browser.sessionId);

  await browser.client.send('Page.navigate', { url: base + '/' }, browser.sessionId);
  await waitFor(browser, `document.readyState === 'complete'`);
  await waitFor(browser, `document.querySelectorAll('#outgoing-results li').length >= 1 && document.querySelectorAll('#incoming-results li').length >= 1`);

  const state = await pageEval(browser, READ_PANES);
  const all = [...state.outgoing, ...state.incoming];
  const accepted = all.filter((r) => r.status === 'accepted');
  const rejected = all.filter((r) => r.status === 'rejected');
  assert.equal(accepted.length, 2, `应有两份被接纳，实际 ${JSON.stringify(all)}`);
  assert.equal(rejected.length, 1, '应有一份被拒绝');
  assert.match(rejected[0].detail, /签名与正文\/编号不符/);
  assert.equal(state.outgoing.filter((r) => r.status === 'accepted').length, 1);
  assert.equal(state.incoming.filter((r) => r.status === 'accepted').length, 1);
  assert.equal(new Set(accepted.map((r) => r.fingerprint)).size, 2, '两窗各对应一个不同指纹');
  assert.equal(new Set(all.map((r) => r.messageNo)).size, 1, '消息编号完全重合');

  const pubRequests = requests.filter((u) => u.includes('/pub/'));
  assert.equal(pubRequests.length, 2, `应只下载两个公开资料，实际 ${JSON.stringify(pubRequests)}`);
  const notesJson = await (await fetch(base + '/data/notes.json')).json();
  const fingerprintsInNotes = new Set(notesJson.notes.map((n) => n.keyFingerprint));
  for (const url of pubRequests) {
    const fp = url.split('/').pop().replace(/\.json$/, '');
    assert.ok(fingerprintsInNotes.has(fp), '只能请求便笺中出现的指纹');
  }
  for (const url of requests) {
    assert.doesNotMatch(url, /internal|signing-material/i, `不得请求内部材料：${url}`);
  }

  assert.equal(state.auditRows.length, 2);
  const total = Number((state.auditTotal.match(/(\d+)/) ?? [])[1]);
  assert.ok(total <= 4096, `证书正文合计应 ≤4096，实际 ${total}`);
  assert.equal(total, 4096);
});

test('浏览器端：37 份含重复便笺的冷访问，下载去重且结果稳定', { skip: !CHROME_AVAILABLE && '本机无 Chrome' }, async () => {  const cold = await launchChrome();
  try {
    const requests = [];
    cold.client.onEvent((msg) => {
      if (msg.method === 'Network.requestWillBeSent') requests.push(msg.params.request.url);
    });
    await cold.client.send('Network.enable', {}, cold.sessionId);
    await cold.client.send('Page.enable', {}, cold.sessionId);
    await cold.client.send('Page.navigate', { url: base + '/' }, cold.sessionId);
    await waitFor(cold, `document.readyState === 'complete'`);

    await pageEval(cold, `(() => {
      const s = document.getElementById('dataset');
      s.value = 'cold37';
      s.dispatchEvent(new Event('change', { bubbles: true }));
      document.getElementById('verify-form').requestSubmit();
      return true;
    })()`);

    await waitFor(cold, `(() => {
      const n = document.querySelectorAll('#outgoing-results li, #incoming-results li').length;
      return n === 37 && /核验 37 份/.test(document.getElementById('stats').textContent);
    })()`, 30000);

    const state = await pageEval(cold, READ_PANES);
    const total = state.outgoing.length + state.incoming.length;
    assert.equal(total, 37);
    assert.equal(state.outgoing.filter((r) => r.status === 'accepted').length + state.incoming.filter((r) => r.status === 'accepted').length, 37, '重复便笺也都是真实签名，应全部接纳');
    assert.equal(state.outgoing.filter((r) => r.status === 'rejected').length + state.incoming.filter((r) => r.status === 'rejected').length, 0);

    const pubRequests = requests.filter((u) => u.includes('/pub/'));
    assert.equal(pubRequests.length, 2, '37 份冷访问也应只下载 2 份公开资料');
    const bytes = Number((state.auditTotal.match(/(\d+)/) ?? [])[1]);
    assert.ok(bytes <= 4096, `证书合计应 ≤4096，实际 ${bytes}`);
    assert.match(state.stats, /接纳 37/);
  } finally {
    await cold.close();
  }
});

test('浏览器端：新钥资料先返回、旧钥资料迟到，两窗仍各自接纳真实便笺', { skip: !CHROME_AVAILABLE && '本机无 Chrome' }, async () => {
  const manifest = await (await fetch(base + '/data/manifest.json')).json();
  const outgoingKey = manifest.keys.find((k) => k.role === 'outgoing');
  const delayed = await launchChrome();
  try {
    await delayed.client.send('Page.enable', {}, delayed.sessionId);
    await delayed.client.send('Page.navigate', { url: base + '/' }, delayed.sessionId);
    await waitFor(delayed, `document.readyState === 'complete'`);
    await waitFor(delayed, `document.querySelectorAll('#outgoing-results li').length === 2`);

    const result = await pageEval(delayed, `(async () => {
      const delayedFp = ${JSON.stringify(outgoingKey.fingerprint)};
      const originalFetch = window.fetch.bind(window);
      window.fetch = async (input, init) => {
        const url = typeof input === 'string' ? input : input.url;
        if (url.includes(delayedFp)) {
          await new Promise((r) => setTimeout(r, 700));
        }
        return originalFetch(input, init);
      };
      const s = document.getElementById('dataset');
      s.value = 'notes';
      s.dispatchEvent(new Event('change', { bubbles: true }));
      document.getElementById('verify-form').requestSubmit();
      const deadline = Date.now() + 15000;
      while (Date.now() < deadline) {
        const li = document.querySelectorAll('#outgoing-results li, #incoming-results li');
        if (li.length === 3 && !document.getElementById('run').disabled) break;
        await new Promise((r) => setTimeout(r, 50));
      }
      window.fetch = originalFetch;
      return {
        outgoing: [...document.querySelectorAll('#outgoing-results li')].map((li) => li.className),
        incoming: [...document.querySelectorAll('#incoming-results li')].map((li) => li.className),
        stats: document.getElementById('stats').textContent,
        auditTotal: document.getElementById('audit-total').textContent,
      };
    })()`);

    assert.equal(result.outgoing.filter((c) => c.includes('accepted')).length, 1, `窗口 A 应接纳 1 份，实际 ${result.outgoing}`);
    assert.equal(result.outgoing.filter((c) => c.includes('rejected')).length, 1, '窗口 A 的改文应被拒绝');
    assert.equal(result.incoming.filter((c) => c.includes('accepted')).length, 1, `窗口 B 应接纳 1 份，实际 ${result.incoming}`);
    const total = Number((result.auditTotal.match(/(\d+)/) ?? [])[1]);
    assert.equal(total, 4096);
  } finally {
    await delayed.close();
  }
});
