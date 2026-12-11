// 浏览器端到端：真正打开 localhost 页面，走完两轮发布，读取页面自身的观察面。
import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { launchChrome, startStaticServer } from './helpers/browser.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

// 生成合成样例（纯本地写盘）。
await import('../tools/make-fixtures.mjs');

const disk = (rel) => path.join(ROOT, rel);
const shaOf = (rel) => crypto.createHash('sha256').update(fs.readFileSync(disk(rel))).digest('hex');
const sizeOf = (rel) => fs.statSync(disk(rel)).size;

async function withPage(t) {
  const server = await startStaticServer();
  const chrome = await launchChrome();
  t.after(async () => {
    await chrome.close();
    await server.close();
  });
  await chrome.goto(`${server.origin}/`);
  return { server, chrome };
}

test('浏览器：两轮发布、顺序调换、对外视图与增量预算', async (t) => {
  const { chrome } = await withPage(t);

  // 第一轮：载入整个发布批次（两份构建目录）。
  await chrome.evaluate('window.__publishDesk.loadRelease()');
  let state = await chrome.evaluate(`({
    fingerprint: window.__publishDesk.fingerprint,
    entries: window.__publishDesk.entries,
    external: window.__publishDesk.external,
    meter: window.__publishDesk.meter,
    rows: document.querySelectorAll('#manifest-body tr').length,
    pill: document.getElementById('fingerprint-state').textContent,
  })`);

  assert.equal(state.rows, 7, '构建 A 4 个文件 + 构建 B 3 个文件');
  assert.equal(state.entries.length, 7);
  assert.match(state.pill, /已载入 7 个文件/);

  const allFixtures = [
    'fixtures/build-a/index.html',
    'fixtures/build-a/assets/ui.js',
    'fixtures/build-a/assets/ui.js.map',
    'fixtures/build-a/assets/empty.txt',
    'fixtures/build-b/index.html',
    'fixtures/build-b/assets/ui.js',
    'fixtures/build-b/assets/ui.js.map',
  ];
  assert.equal(state.meter.roundContentBytes, allFixtures.reduce((n, p) => n + sizeOf(p), 0), '第一轮覆盖全部可见文件字节');

  // 每条公开摘要与磁盘上的 Node 摘要一致；对外视图只有三个字段。
  for (const item of state.external) {
    const onDisk = path.join('fixtures', item.path);
    assert.equal(item.sha256, shaOf(onDisk), `${item.path} 摘要应与磁盘一致`);
    assert.equal(item.bytes, sizeOf(onDisk));
    assert.deepEqual(Object.keys(item).sort(), ['bytes', 'path', 'sha256']);
  }
  assert.deepEqual(state.external.map((e) => e.path), [...state.external.map((e) => e.path)].sort(), '对外视图按相对路径排序');

  const fpRelease = state.fingerprint;
  assert.match(fpRelease, /^[0-9a-f]{64}$/);
  for (const entry of state.entries) {
    assert.match(entry.assetId, /^as_[0-9a-f]{20}$/);
    assert.equal(entry.revision, 1);
  }

  // 两个 ui.js：各 128 字节、仅一字节差异、各回自己的公开路径。
  const uiA = state.entries.find((e) => e.path === 'build-a/assets/ui.js');
  const uiB = state.entries.find((e) => e.path === 'build-b/assets/ui.js');
  assert.ok(uiA && uiB);
  assert.equal(uiA.bytes, 128);
  assert.equal(uiB.bytes, 128);
  assert.notEqual(uiA.sha256, uiB.sha256);
  assert.notEqual(uiA.assetId, uiB.assetId);
  assert.equal(uiA.sha256, shaOf('fixtures/build-a/assets/ui.js'));
  assert.equal(uiB.sha256, shaOf('fixtures/build-b/assets/ui.js'));

  // 同名不同目录、字节相同的 ui.js.map：摘要相同、资产标识不同。
  const mapA = state.entries.find((e) => e.path === 'build-a/assets/ui.js.map');
  const mapB = state.entries.find((e) => e.path === 'build-b/assets/ui.js.map');
  assert.equal(mapA.sha256, mapB.sha256);
  assert.notEqual(mapA.assetId, mapB.assetId);

  // 第一轮调换顺序：指纹与对外视图不变，仅显示顺序改变。
  const orderBefore = state.entries.map((e) => e.path).join('|');
  const externalBefore = JSON.stringify(state.external);
  const shuffle = await chrome.evaluate('window.__publishDesk.shuffleOrder()');
  const afterShuffle = await chrome.evaluate(`({
    fingerprint: window.__publishDesk.fingerprint,
    order: window.__publishDesk.entries.map(e => e.path).join('|'),
    external: JSON.stringify(window.__publishDesk.external),
    status: document.getElementById('budget').textContent,
    statusState: document.getElementById('budget').dataset.state,
  })`);
  assert.equal(shuffle.before, fpRelease);
  assert.equal(shuffle.after, fpRelease);
  assert.equal(afterShuffle.fingerprint, fpRelease, '调换顺序后指纹必须不变');
  assert.notEqual(afterShuffle.order, orderBefore, '调换顺序应反映到显示顺序');
  assert.equal(afterShuffle.external, externalBefore, '对外视图与顺序无关');
  assert.equal(afterShuffle.statusState, 'ok');

  // 外部 JSON 不含内部字段。
  const externalText = await chrome.evaluate('document.getElementById("external-json").value');
  for (const forbidden of ['assetId', 'revision', 'buildId', 'displayName', 'salt', 'root']) {
    assert.equal(externalText.includes(forbidden), false, `对外 JSON 不得包含 ${forbidden}`);
  }

  // 第二轮：只对变更文件的 128 字节求内容摘要。
  const fpBeforeRound = fpRelease;
  const round = await chrome.evaluate(`(async () => {
    const info = await window.__publishDesk.applyRevision();
    return {
      fingerprint: window.__publishDesk.fingerprint,
      meter: window.__publishDesk.meter,
      lastRound: info,
      entries: window.__publishDesk.entries,
      budget: document.getElementById('budget').textContent,
      budgetState: document.getElementById('budget').dataset.state,
      changedRows: [...document.querySelectorAll('#manifest-body tr')].filter(r => r.dataset.state === 'changed').length,
    };
  })()`);

  assert.equal(round.meter.roundContentBytes, 128, '第二轮内容字节必须恰好 128');
  assert.equal(round.meter.roundDigests, 1, '第二轮只发生一次摘要运算');
  assert.equal(round.meter.roundMetaBytes, 0, '增量轮次不再把元数据送入摘要');
  assert.equal(round.lastRound.changedLength, 128);
  assert.equal(round.lastRound.sameLength, true, '修订文件与旧文件长度相同');
  assert.equal(round.lastRound.status, 'revised');
  assert.equal(round.lastRound.previousRevision, 1);
  assert.equal(round.lastRound.revision, 2);
  assert.equal(round.lastRound.assetId, round.lastRound.previousAssetId, '资产 ID 跨轮稳定');
  assert.equal(round.budgetState, 'ok');
  assert.match(round.budget, /128/);
  assert.equal(round.changedRows, 1, '只有一行标记为本轮修订');

  const revised = round.entries.find((e) => e.path === 'build-b/assets/ui.js');
  assert.equal(revised.revision, 2, '长度、显示名不变仍识别为新修订');
  assert.equal(revised.bytes, 128);
  assert.equal(revised.sha256, shaOf('fixtures/revisions/build-b/assets/ui.js'));
  assert.notEqual(revised.sha256, uiB.sha256);
  assert.notEqual(round.fingerprint, fpBeforeRound, '内容变化后指纹更新');

  // 其他条目摘要与修订号保持不变。
  for (const entry of round.entries) {
    if (entry.path === 'build-b/assets/ui.js') continue;
    const onDisk = path.join('fixtures', entry.path);
    assert.equal(entry.sha256, shaOf(onDisk), `${entry.path} 不应被重新摘要`);
    assert.equal(entry.revision, 1);
  }

  // 第二轮之后调换顺序，指纹仍不变。
  const fpAfterRound = round.fingerprint;
  await chrome.evaluate('window.__publishDesk.shuffleOrder()');
  const fpAfterShuffle2 = await chrome.evaluate('window.__publishDesk.fingerprint');
  assert.equal(fpAfterShuffle2, fpAfterRound);

  // 逐条复核：全部一致。
  const verifyResult = await chrome.evaluate('window.__publishDesk.verifyAll()');
  assert.deepEqual(verifyResult, { total: 7, mismatches: 0 });
  const verifyText = await chrome.evaluate('document.getElementById("load-status").textContent');
  assert.match(verifyText, /全部一致/);
  const badges = await chrome.evaluate('[...document.querySelectorAll("#manifest-body .tag")].map(t => t.dataset.state)');
  assert.equal(badges.filter((b) => b === 'verified').length, 7);

  // 页面未抛出未捕获异常，也没有 console.error。
  assert.deepEqual(chrome.pageErrors, [], `页面异常: ${chrome.pageErrors.join('; ')}`);
  assert.deepEqual(chrome.consoleLines, [], `console.error: ${chrome.consoleLines.join('; ')}`);

  // 独立复核区：本地文件只在本页内存中求摘要。
  const filePath = disk('fixtures/build-b/assets/ui.js');
  const { root } = await chrome.send('DOM.getDocument');
  const { nodeId } = await chrome.send('DOM.querySelector', { nodeId: root.nodeId, selector: '#audit-file' });
  await chrome.send('DOM.setFileInputFiles', { nodeId, files: [filePath] });
  const audit = await chrome.evaluate(`(async () => {
    const start = Date.now();
    while (Date.now() - start < 5000 && document.getElementById('audit-sha').textContent === '—') {
      await new Promise(r => setTimeout(r, 50));
    }
    return { bytes: document.getElementById('audit-bytes').textContent,
             sha: document.getElementById('audit-sha').textContent };
  })()`);
  assert.equal(audit.sha, shaOf('fixtures/build-b/assets/ui.js'));
  assert.equal(audit.bytes, String(sizeOf('fixtures/build-b/assets/ui.js')));
});

test('浏览器：清空复位，载入失败有可读提示，之后仍可用', async (t) => {
  const { chrome } = await withPage(t);

  await chrome.evaluate('window.__publishDesk.loadRelease()');
  await chrome.evaluate('window.__publishDesk.reset()');
  const cleared = await chrome.evaluate(`({
    fingerprint: document.getElementById('fingerprint').textContent,
    panelHidden: document.getElementById('manifest-panel').hidden,
    rows: document.querySelectorAll('#manifest-body tr').length,
  })`);
  assert.equal(cleared.fingerprint, '—');
  assert.equal(cleared.panelHidden, true);
  assert.equal(cleared.rows, 0);

  // 未载入时应用增量应被拒绝，且页面仍可用。
  await assert.rejects(() => chrome.evaluate('window.__publishDesk.applyRevision()'), /清单中没有该文件/);
  const statusAfterError = await chrome.evaluate('document.getElementById("budget").textContent');
  assert.match(statusAfterError, /无法增量|清单中没有/);

  await chrome.evaluate('window.__publishDesk.loadRelease()');
  const rows = await chrome.evaluate('document.querySelectorAll("#manifest-body tr").length');
  assert.equal(rows, 7);
});

test('浏览器：页面只请求同源资源，无外部网络请求', async (t) => {
  const { server, chrome } = await withPage(t);

  const requested = [];
  chrome.on('Network.requestWillBeSent', (params) => requested.push(params.request.url));
  await chrome.send('Network.enable');
  await chrome.evaluate('window.__publishDesk.loadRelease()');
  await chrome.evaluate('window.__publishDesk.applyRevision()');

  assert.ok(requested.length > 0, '应当捕获到页面请求');
  for (const url of requested) {
    assert.ok(url.startsWith(server.origin), `不应请求外部源: ${url}`);
  }
  const resourceOrigins = await chrome.evaluate('[...new Set(performance.getEntriesByType("resource").map(r => new URL(r.name).origin))]');
  for (const origin of resourceOrigins) assert.equal(origin, server.origin, `不应出现外部源: ${origin}`);
});

test('浏览器：CSP 生效，没有内联脚本与外部脚本', async (t) => {
  const { chrome } = await withPage(t);
  const csp = await chrome.evaluate(`document.querySelector('meta[http-equiv="Content-Security-Policy"]').content`);
  assert.match(csp, /script-src 'self'/);
  assert.match(csp, /default-src 'none'/);
  assert.match(csp, /connect-src 'self'/);
  const scripts = await chrome.evaluate(`[...document.querySelectorAll('script')].map(s => s.getAttribute('src'))`);
  assert.deepEqual(scripts, ['./app.js']);
  const inlineHandlers = await chrome.evaluate(`[...document.querySelectorAll('*')].filter(el => [...el.attributes].some(a => a.name.startsWith('on'))).length`);
  assert.equal(inlineHandlers, 0);
});
