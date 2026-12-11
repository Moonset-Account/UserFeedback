import { Projector } from './projector.js';

const stage = document.querySelector('#stage');
const captionFirst = document.querySelector('#caption-first');
const captionLast = document.querySelector('#caption-last');
const captionStatus = document.querySelector('#caption-status');
const resultsRoot = document.querySelector('#results');
const summary = document.querySelector('#summary');

const meta = await (await fetch('/api/annotations', { cache: 'no-store' })).json();

const cases = [];

function defineCase(name, fn) {
  cases.push({ name, fn });
}

function renderResult(entry) {
  const row = document.createElement('div');
  row.className = `result ${entry.state}`;
  row.dataset.testid = 'case';
  row.dataset.name = entry.name;
  row.innerHTML = `<span class="badge">${entry.state}</span><span>${entry.name}</span><span class="detail"></span>`;
  row.querySelector('.detail').textContent = entry.detail ?? '';
  resultsRoot.append(row);
  return row;
}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

function equal(actual, expected, message) {
  if (actual !== expected) {
    throw new Error(`${message}（实际 ${JSON.stringify(actual)}，期望 ${JSON.stringify(expected)}）`);
  }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitUntil(predicate, label, timeout = 8000) {
  const started = performance.now();
  while (performance.now() - started < timeout) {
    if (await predicate()) return;
    await sleep(10);
  }
  throw new Error(`等待超时：${label}`);
}

async function stats() {
  return (await fetch('/api/stats', { cache: 'no-store' })).json();
}

async function resetSource() {
  await fetch('/api/reset', { method: 'POST' });
}

function buildProjector() {
  const projector = new Projector({
    stage,
    captionFirst,
    captionLast,
    captionStatus,
    body: null,
    meta,
  });
  activeProjector = projector;
  return projector;
}

let activeProjector = null;

function diagnostics() {
  const sessions = activeProjector
    ? activeProjector.sessions.map((s) => ({
        slide: s.slide,
        epoch: s.epoch,
        status: s.status,
        bytes: s.deliveredBytes,
        chunks: s.chunkCount,
        usable: s.usable,
        reason: s.abortReason,
      }))
    : [];
  return `sessions=${JSON.stringify(sessions)} caption="${captionFirst.textContent}"`;
}

function sessionFor(projector, epoch) {
  return projector.sessions.find((s) => s.epoch === epoch);
}

defineCase('新片独立完整，旧片首段可读时翻片不动画面', async () => {
  await resetSource();
  const projector = buildProjector();

  projector.goTo('old-slide');
  await waitUntil(() => sessionFor(projector, projector.epoch)?.usable, '旧片首段就绪');
  const oldEpoch = projector.epoch;
  await waitUntil(async () => {
    const s = await stats();
    return (s.requests.find((r) => r.slide === 'old-slide')?.headBytes ?? 0) === 512;
  }, '旧片首段 512 字节送达服务器');
  equal(captionFirst.textContent, meta['old-slide'].firstSentence, '旧片首句来自旧片');

  // Flip while old head is readable and old tail is still gated.
  projector.goTo('new-slide');
  const newEpoch = projector.epoch;
  await waitUntil(() => sessionFor(projector, newEpoch)?.usable, '新片首段就绪');
  equal(captionFirst.textContent, meta['new-slide'].firstSentence, '新片首句来自新片');
  equal(stage.dataset.slide, 'new-slide', '画面切到新片');
  await waitUntil(() => sessionFor(projector, newEpoch)?.status === 'complete', '新片完整');
  equal(captionLast.textContent, meta['new-slide'].lastSentence, '新片尾句来自新片');

  const after = await stats();
  equal(after.gates['old-slide'], false, '旧尾段尚未放行');
  const oldRecord = after.requests.find((r) => r.slide === 'old-slide');
  equal(oldRecord.headBytes, 512, '旧片首段送达 512');
  equal(oldRecord.tailBytes, 0, '旧尾段未写出');
  assert(
    !captionFirst.textContent.includes('OLD'),
    '新片画面不含旧片首句',
  );
  assert(
    !captionLast.textContent.includes('OLD'),
    '新片画面不含旧片尾句',
  );
  projector.destroy();
});

defineCase('放行旧尾段后不改写新画面，旧读取最多 512', async () => {
  await resetSource();
  const projector = buildProjector();

  projector.goTo('old-slide');
  await waitUntil(() => sessionFor(projector, projector.epoch)?.usable, '旧片首段就绪');
  const oldEpoch = projector.epoch;
  projector.goTo('new-slide');
  const newEpoch = projector.epoch;
  await waitUntil(() => sessionFor(projector, newEpoch)?.usable, '新片就绪');

  const before = await stats();
  equal(before.gates['old-slide'], false, '放行前旧尾段仍关闭');

  // The separate release event for the old tail.
  await fetch('/api/gate/old-slide/release', { method: 'POST' });
  await sleep(80);

  equal(captionFirst.textContent, meta['new-slide'].firstSentence, '新片首句未被改写');
  assert(captionLast.textContent !== meta['old-slide'].lastSentence, '旧片尾句未出现在画面上');
  equal(sessionFor(projector, oldEpoch).deliveredBytes, 512, '旧读取累计 512 字节');
  equal(sessionFor(projector, oldEpoch).status, 'aborted', '旧会话已中止');

  const after = await stats();
  const oldRecord = after.requests.find((r) => r.slide === 'old-slide');
  equal(oldRecord.headBytes, 512, '服务端向旧连接写出 512');
  equal(oldRecord.tailBytes, 0, '旧连接断开后尾段未写出');
  equal(after.gates['old-slide'], true, '旧尾段已放行');
  projector.destroy();
});

defineCase('快翻后回到原片，仍可独立重开', async () => {
  await resetSource();
  const projector = buildProjector();

  projector.goTo('old-slide');
  await waitUntil(() => sessionFor(projector, projector.epoch)?.usable, '旧片首段就绪');
  projector.goTo('new-slide');
  await waitUntil(() => sessionFor(projector, projector.epoch)?.usable, '新片首段就绪');
  projector.goTo('old-slide');
  const backEpoch = projector.epoch;
  await waitUntil(() => sessionFor(projector, backEpoch)?.usable, '回到旧片首段就绪');
  equal(captionFirst.textContent, meta['old-slide'].firstSentence, '回到旧片首句');

  // Its tail is gated again for this fresh request; release and finish.
  await fetch('/api/gate/old-slide/release', { method: 'POST' });
  await waitUntil(() => sessionFor(projector, backEpoch)?.status === 'complete', '回到旧片完整');
  equal(captionLast.textContent, meta['old-slide'].lastSentence, '回到旧片尾句');

  const fresh = await stats();
  const oldRequests = fresh.requests.filter((r) => r.slide === 'old-slide');
  equal(oldRequests.length, 2, '旧片被独立请求两次');
  equal(oldRequests[1].headBytes, 512, '第二次也先收到 512');
  projector.destroy();
});

defineCase('新片必须在旧尾段放行之前可用', async () => {
  await resetSource();
  const projector = buildProjector();

  projector.goTo('old-slide');
  await waitUntil(() => sessionFor(projector, projector.epoch)?.usable, '旧片首段就绪');
  projector.goTo('new-slide');
  const newEpoch = projector.epoch;
  await waitUntil(() => sessionFor(projector, newEpoch)?.usable, '新片首段就绪');

  const snapshot = await stats();
  equal(snapshot.gates['old-slide'], false, '此刻旧尾段仍未放行');
  equal(sessionFor(projector, newEpoch).usable, true, '新片已可用');
  projector.destroy();
});

async function run() {
  resultsRoot.replaceChildren();
  let failed = 0;
  for (const entry of cases) {
    const row = renderResult({ name: entry.name, state: 'running', detail: '' });
    try {
      await entry.fn();
      row.className = 'result pass';
      row.querySelector('.badge').textContent = 'pass';
    } catch (error) {
      failed += 1;
      row.className = 'result fail';
      row.querySelector('.badge').textContent = 'fail';
      row.querySelector('.detail').textContent = `${error.message ?? error} · ${diagnostics()}`;
    }
  }
  const passed = cases.length - failed;
  summary.textContent = `${passed}/${cases.length} 通过${failed ? ` · ${failed} 失败` : ''}`;
  summary.dataset.complete = 'true';
  summary.dataset.failed = String(failed);
  window.__browserTestSummary = { total: cases.length, passed, failed };
}

document.querySelector('#rerun').addEventListener('click', run);
run();
