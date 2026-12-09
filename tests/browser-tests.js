/**
 * browser-tests.js —— 在真实浏览器中执行的断言集（由 tests/browser.html 加载）。
 * 与 Node 套件覆盖同一组题面不变量，并额外验证浏览器 fetch + Range 的真实端到端路径。
 * 完成后写入 window.__BROWSER_TEST_RESULT__ 与 #browser-test-summary，供无头 CDP 核验。
 */

import { buildLayout, unevenPartition } from '../src/layout.js';
import {
  createSyntheticPcm,
  bytesEqual,
  referenceFragment,
} from '../src/synthetic.js';
import {
  planReadRanges,
  loadAudition,
  MemoryRangeReader,
  HttpRangeReader,
  runAuditionInOrder,
} from '../src/audition.js';

const listEl = document.getElementById('check-list');
const summaryEl = document.getElementById('browser-test-summary');

const results = [];

function renderCheck(entry) {
  const li = document.createElement('li');
  li.className = `check ${entry.ok ? 'pass' : 'fail'}`;
  li.dataset.name = entry.name;
  li.innerHTML =
    `<span class="mark">${entry.ok ? '✓' : '✗'}</span>` +
    `<span><span class="name"></span>${entry.detail ? `<div class="detail"></div>` : ''}</span>`;
  li.querySelector('.name').textContent = entry.name;
  if (entry.detail) li.querySelector('.detail').textContent = entry.detail;
  listEl.appendChild(li);
}

async function check(name, fn) {
  const entry = { name, ok: false, detail: '' };
  try {
    const detail = await fn();
    entry.ok = true;
    entry.detail = typeof detail === 'string' ? detail : '';
  } catch (err) {
    entry.ok = false;
    entry.detail = `${err && err.message ? err.message : String(err)}${err && err.stack ? `\n${err.stack.split('\n').slice(1, 3).join('\n')}` : ''}`;
  }
  results.push(entry);
  renderCheck(entry);
  const passed = results.filter((r) => r.ok).length;
  summaryEl.textContent = `浏览器测试进行中：${passed}/${results.length + pendingCount()}…`;
  summaryEl.dataset.status = 'running';
  return entry;
}

// 简单的待办计数仅用于进度文案
let planned = 0;
function pendingCount() {
  return Math.max(0, planned - results.length);
}

function assert(cond, message) {
  if (!cond) throw new Error(message || 'assertion failed');
}
function assertEq(actual, expected, message) {
  if (actual !== expected) throw new Error(`${message || 'eq'}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
}
function assertDeepEqual(actual, expected, message) {
  const a = JSON.stringify(actual);
  const b = JSON.stringify(expected);
  if (a !== b) throw new Error(`${message || 'deepEqual'}: expected ${b}, got ${a}`);
}

const manifestUrl = new URL('../samples/manifest.json', import.meta.url).href;
const pcmUrl = new URL('../samples/raw-audio.pcm', import.meta.url).href;

const suite = [
  ['题面数字：32 点 / 4 簇不齐 [4,6,8,14] / 覆盖 4224 / 朴素 12288', () => {
    const l = buildLayout();
    assertEq(l.pointCount, 32);
    assertEq(l.clusterCount, 4);
    assertDeepEqual(l.sizes, [4, 6, 8, 14]);
    assertEq(new Set(l.sizes).size, 4);
    assertEq(l.coveredBytes, 4224);
    assertEq(l.naiveBytes, 12288);
    assertEq(96 * 32 + 4 * 288, 4224);
    return `covered=${l.coveredBytes} naive=${l.naiveBytes} total=${l.totalBytes}`;
  }],

  ['任意簇长分配（含单点数簇）覆盖总量恒为 4224', () => {
    for (const sizes of [[1, 1, 1, 29], [1, 3, 5, 23], [2, 5, 9, 16], unevenPartition(32, 4)]) {
      assertEq(buildLayout({ sizes }).coveredBytes, 4224, `sizes=${sizes.join('/')}`);
    }
    return '4 种分配全部 = 4224';
  }],

  ['规划器：正序恰好 4 个区间且等于四簇范围、合计 4224', () => {
    const l = buildLayout();
    const plan = planReadRanges(l.points);
    assertEq(plan.length, 4);
    plan.forEach((r, i) => {
      assertEq(r.start, l.clusters[i].start);
      assertEq(r.end, l.clusters[i].end);
      assertEq(r.bytes, l.clusters[i].spanBytes);
    });
    assertEq(plan.reduce((s, r) => s + r.bytes, 0), 4224);
    return plan.map((r) => `[${r.start},${r.end})=${r.bytes}B`).join(' ');
  }],

  ['规划器：倒序与确定性打乱的区间与正序完全一致', () => {
    const l = buildLayout();
    const key = (ps) => planReadRanges(ps).map((r) => `${r.start}-${r.end}`).join('|');
    const f = key(l.points);
    const r = key([...l.points].reverse());
    const shuffled = [...l.points].sort((a, b) => ((a.seq * 7919 + 13) % 32) - ((b.seq * 7919 + 13) % 32));
    const s = key(shuffled);
    assertEq(r, f, 'reverse plan differs');
    assertEq(s, f, 'shuffle plan differs');
    return 'forward=reverse=shuffle ranges';
  }],

  ['内存读取：正序 4 次 / 4224B，32 个片段逐字节等于直接切片', async () => {
    const l = buildLayout();
    const pcm = createSyntheticPcm(l.totalBytes);
    const reader = new MemoryRangeReader(pcm);
    const result = await loadAudition(l.points, reader);
    assertEq(result.stats.reads, 4);
    assertEq(result.stats.bytesTransferred, 4224);
    assertEq(reader.calls.length, 4);
    assertEq(result.fragments.length, 32);
    for (const p of l.points) {
      assert(bytesEqual(result.fragments[p.seq], referenceFragment(pcm, p, 384)), `seq=${p.seq} mismatch`);
      assertEq(result.fragments[p.seq].length, 384);
    }
    return `calls=${reader.calls.length} bytes=${reader.bytesRead} fragments=32/32`;
  }],

  ['片段独立：重叠点各自持有独立 384B 缓冲区，互不别名', async () => {
    const l = buildLayout();
    const pcm = createSyntheticPcm(l.totalBytes);
    const { fragments } = await loadAudition(l.points, new MemoryRangeReader(pcm));
    assertNotEqual(fragments[0].buffer, fragments[1].buffer);
    const before = fragments[1][24];
    fragments[0][120] = 0xff;
    assertEq(fragments[1][24], before);
    return 'mutation isolation ok';
  }],

  ['顺序一致：正序/倒序/打乱按 seq 对齐后 32/32 逐字节相同', async () => {
    const l = buildLayout();
    const f = await runAuditionInOrder(l, 'forward', new MemoryRangeReader(createSyntheticPcm(l.totalBytes)));
    const r = await runAuditionInOrder(l, 'reverse', new MemoryRangeReader(createSyntheticPcm(l.totalBytes)));
    const s = await runAuditionInOrder(l, 'shuffle', new MemoryRangeReader(createSyntheticPcm(l.totalBytes)));
    for (const run of [f, r, s]) {
      assertEq(run.stats.reads, 4);
      assertEq(run.stats.bytesTransferred, 4224);
    }
    for (let seq = 0; seq < 32; seq += 1) {
      assert(bytesEqual(r.clips[seq], f.clips[seq]), `reverse seq=${seq}`);
      assert(bytesEqual(s.clips[seq], f.clips[seq]), `shuffle seq=${seq}`);
    }
    return '3 orders × 32 clips identical';
  }],

  ['边界：空输入 / 单点 / 相接窗口 / 有空隙窗口 / 重复起点', async () => {
    const empty = await loadAudition([], new MemoryRangeReader(new Uint8Array(0)));
    assertEq(empty.fragments.length, 0);
    assertEq(empty.stats.reads, 0);
    assertEq(empty.stats.bytesTransferred, 0);

    const onePcm = createSyntheticPcm(2000);
    const one = await loadAudition([{ start: 1000 }], new MemoryRangeReader(onePcm));
    assertEq(one.stats.reads, 1);
    assertEq(one.stats.bytesTransferred, 384);
    assert(bytesEqual(one.fragments[0], onePcm.subarray(1000, 1384)));

    const abutPcm = createSyntheticPcm(768);
    const abut = await loadAudition([{ start: 0 }, { start: 384 }], new MemoryRangeReader(abutPcm));
    assertEq(abut.stats.reads, 1);
    assertEq(abut.stats.bytesTransferred, 768);
    assert(bytesEqual(abut.fragments[1], abutPcm.subarray(384, 768)));

    const gapPcm = createSyntheticPcm(1384);
    const gap = await loadAudition([{ start: 0 }, { start: 1000 }], new MemoryRangeReader(gapPcm));
    assertEq(gap.stats.reads, 2);
    assertEq(gap.stats.bytesTransferred, 768, '空隙 616B 不得被传输');

    const dupPcm = createSyntheticPcm(900);
    const dup = await loadAudition([{ start: 500 }, { start: 500 }], new MemoryRangeReader(dupPcm));
    assertEq(dup.stats.reads, 1);
    assert(bytesEqual(dup.fragments[0], dup.fragments[1]));
    assertNotEqual(dup.fragments[0].buffer, dup.fragments[1].buffer);
    return 'empty/single/abut/gap/duplicate all ok';
  }],

  ['性能：10,000 点 / 100 簇全量正确且耗时合理', async () => {
    const l = buildLayout({ sizes: Array(100).fill(100), gapBytes: 96 });
    const pcm = createSyntheticPcm(l.totalBytes);
    const t0 = performance.now();
    const result = await loadAudition(l.points, new MemoryRangeReader(pcm));
    const ms = performance.now() - t0;
    assertEq(result.stats.reads, 100);
    assertEq(result.stats.bytesTransferred, l.coveredBytes);
    for (const p of l.points) {
      assert(bytesEqual(result.fragments[p.seq], referenceFragment(pcm, p, 384)), `perf seq=${p.seq}`);
    }
    assert(ms < 5000, `load too slow: ${ms.toFixed(1)}ms`);
    return `10000 fragments verified in ${ms.toFixed(1)}ms`;
  }],

  ['HTTP 端到端：manifest 与 Range(206) 真实请求', async () => {
    const manifestRes = await fetch(manifestUrl, { cache: 'no-store' });
    assertEq(manifestRes.status, 200);
    const manifest = await manifestRes.json();
    assertEq(manifest.pointCount, 32);
    assertEq(manifest.coveredBytes, 4224);

    const rangeRes = await fetch(pcmUrl, { headers: { Range: 'bytes=0-383' } });
    assertEq(rangeRes.status, 206);
    assertEq(rangeRes.headers.get('content-range'), 'bytes 0-383/28800');
    const body = new Uint8Array(await rangeRes.arrayBuffer());
    assertEq(body.length, 384);
    assert(bytesEqual(body, createSyntheticPcm(28800).subarray(0, 384)));
    return 'manifest ok; Range 206 0-383/28800 = 384B';
  }],

  ['HTTP 合并读取：正序/倒序各 4 次 Range、各 4224B，片段逐字节一致', async () => {
    const l = buildLayout();
    const expected = createSyntheticPcm(l.totalBytes);

    const fr = new HttpRangeReader(pcmUrl);
    const f = await runAuditionInOrder(l, 'forward', fr);
    assertEq(fr.calls.length, 4);
    assertEq(f.stats.bytesTransferred, 4224);
    assert(fr.calls.every((c) => c.status === 206));
    assertDeepEqual(
      fr.calls.map((c) => c.rangeHeader),
      l.clusters.map((c) => `bytes=${c.start}-${c.end - 1}`),
    );

    const rr = new HttpRangeReader(pcmUrl);
    const r = await runAuditionInOrder(l, 'reverse', rr);
    assertEq(rr.calls.length, 4);
    assertEq(r.stats.bytesTransferred, 4224);
    for (let seq = 0; seq < 32; seq += 1) {
      assert(bytesEqual(f.clips[seq], referenceFragment(expected, l.points[seq], 384)), `http fwd seq=${seq}`);
      assert(bytesEqual(r.clips[seq], f.clips[seq]), `http reverse seq=${seq}`);
    }
    return 'HTTP forward/reverse: 4 reads each, 4224B each, clips identical';
  }],
];

function assertNotEqual(a, b, message) {
  if (a === b) throw new Error(message || `expected values to differ`);
}

async function main() {
  planned = suite.length;
  for (const [name, fn] of suite) {
    await check(name, fn);
  }
  const passed = results.filter((r) => r.ok).length;
  const failed = results.length - passed;
  const status = failed === 0 ? 'passed' : 'failed';
  summaryEl.className = status;
  summaryEl.dataset.status = status;
  summaryEl.textContent =
    `${failed === 0 ? '✓ 浏览器测试全部通过' : '✗ 浏览器测试存在失败'}：${passed}/${results.length}`;
  document.body.dataset.testStatus = status;
  window.__BROWSER_TEST_RESULT__ = { passed, failed, total: results.length, results };
  if (failed > 0) {
    // 让无头运行器能在控制台看到失败项
    for (const r of results.filter((x) => !x.ok)) console.error('BROWSER_CHECK_FAILED:', r.name, r.detail);
  }
}

main().catch((err) => {
  summaryEl.className = 'failed';
  summaryEl.dataset.status = 'failed';
  summaryEl.textContent = `浏览器测试框架异常：${err && err.message ? err.message : err}`;
  document.body.dataset.testStatus = 'failed';
  window.__BROWSER_TEST_RESULT__ = { passed: 0, failed: 1, total: suite.length, fatal: String(err) };
  console.error(err);
});
