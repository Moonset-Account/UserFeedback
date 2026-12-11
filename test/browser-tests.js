/**
 * tests.html 的浏览器自检运行器。
 * 与 test/core.test.mjs 共用 src/core.js 与 data/ 合成样例，
 * 并额外通过隐藏 iframe 对 review.html / public.html 做真实 DOM 集成检查。
 * 全部用例只针对本地合成数据的功能、健壮性与数据最小化，不涉及任何攻击绕过。
 */

import {
  KeyStore,
  processRecords,
  decryptRecord,
  publicRow,
  reviewRow,
  summarizeRows,
  parseEnvelope,
  bytesToBase64,
} from '../src/core.js';
import { h } from '../src/ui.js';

const dataUrl = (name) => new URL(`../data/${name}`, import.meta.url).href;

async function loadJson(url) {
  const res = await fetch(url, { cache: 'no-store' });
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
  return res.json();
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function assert(condition, message) {
  if (!condition) throw new Error(message || '断言失败');
}
function deepEqual(actual, expected, message) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) throw new Error(`${message || 'deepEqual'}：\n  expected=${e}\n  actual=${a}`);
}

/** 包装真实 SubtleCrypto，统计 importKey / decrypt 实际调用次数。 */
function spySubtle(real) {
  const calls = { importKey: 0, decrypt: 0 };
  const wrapped = {
    importKey: (...args) => {
      calls.importKey += 1;
      return real.importKey.apply(real, args);
    },
    decrypt: (...args) => {
      calls.decrypt += 1;
      return real.decrypt.apply(real, args);
    },
  };
  return { wrapped, calls };
}

const tests = [];
const test = (group, name, fn) => tests.push({ group, name, fn });

/* ---------------- 数据与密钥清单 ---------------- */

test('样例数据', 'annotations.json 含 21 条记录，损坏序号恰为 7/14/21', async (ctx) => {
  const { annotations, expected, keysDoc } = ctx;
  assert(annotations.records.length === 21, `记录数应为 21，实际 ${annotations.records.length}`);
  deepEqual(annotations.corruptRule.corruptSeqs, [7, 14, 21], '损坏序号');
  deepEqual(expected.corruptSeqs, [7, 14, 21], 'expected 损坏序号');
  assert(keysDoc.keys.length === 2, '应有两代密钥');
  for (const key of keysDoc.keys) {
    assert(/^[0-9a-fA-F]{32}$/.test(key.rawKeyHex), `v${key.version} 密钥应为 32 hex（16 字节）`);
  }
});

test('样例数据', '每条 IV 为 12 字节且全部唯一', (ctx) => {
  const seen = new Set();
  for (const rec of ctx.annotations.records) {
    const parsed = parseEnvelope(rec.envelope);
    assert(parsed.iv.length === 12, `seq=${rec.seq} IV 长度 ${parsed.iv.length}`);
    assert(!seen.has(rec.envelope.iv), `IV 重复：seq=${rec.seq}`);
    seen.add(rec.envelope.iv);
    assert(parsed.tag.length === 16, `seq=${rec.seq} 标签长度 ${parsed.tag.length}`);
  }
});

/* ---------------- 端到端解密 ---------------- */

test('核心解密', '21 条全部处理：18 条合法明文与 expected 逐字段一致，3 条不可读', async (ctx) => {
  const { keysDoc, annotations, expected } = ctx;
  const { wrapped } = spySubtle(crypto.subtle);
  const store = new KeyStore({ subtle: wrapped });
  for (const k of keysDoc.keys) {
    store.configure(k.version, Uint8Array.from(k.rawKeyHex.match(/.{2}/g).map((p) => parseInt(p, 16))));
  }
  const results = await processRecords(store, annotations.records);
  const bySeq = new Map(annotations.records.map((r, i) => [r.seq, results[i]]));

  for (const exp of expected.records) {
    const result = bySeq.get(exp.seq);
    if (exp.expect === 'ok') {
      assert(result.ok === true, `seq=${exp.seq} 应解密成功，实际 ${result.status}`);
      deepEqual(
        { authorNo: result.plaintext.authorNo, summary: result.plaintext.summary },
        { authorNo: exp.authorNo, summary: exp.summary },
        `seq=${exp.seq} 明文`,
      );
    } else {
      assert(result.ok === false, `seq=${exp.seq} 应拒绝`);
      assert(result.status === 'unreadable', `seq=${exp.seq} 状态应为 unreadable，实际 ${result.status}`);
      assert(result.code === 'tag-authentication-failed', `seq=${exp.seq} 拒绝码`);
    }
  }

  const rows = results.map((r, i) => reviewRow(annotations.records[i].seq, r));
  const stats = summarizeRows(rows);
  deepEqual(
    { total: stats.total, ok: stats.ok, unreadable: stats.unreadable },
    { total: 21, ok: 18, unreadable: 3 },
    '汇总计数',
  );
  ctx.mainStore = store;
});

/* ---------------- 导入次数保证 ---------------- */

test('导入台账', '整轮混合两代：importKey 实际仅 2 次（每版本 1 次）', async (ctx) => {
  const store = ctx.mainStore;
  const snap = store.snapshot();
  assert(store.importCount === 2, `KeyStore 计数=${store.importCount}`);
  deepEqual(snap.importedVersions, ['1', '2'], '已导入版本');
  deepEqual(
    snap.importLog.map((e) => e.version),
    ['1', '2'],
    '导入日志版本顺序（按首次出现：seq1=v1, seq2=v2）',
  );
});

test('导入台账', '对损坏记录反复解密并整轮重跑，同一 KeyStore 不产生重复导入', async (ctx) => {
  const { annotations } = ctx;
  const store = ctx.mainStore;
  const before = store.importCount;
  const corruptEnvelopes = annotations.records.filter((r) => r.seq % 7 === 0).map((r) => r.envelope);
  for (let i = 0; i < 5; i += 1) {
    for (const env of corruptEnvelopes) {
      const r = await decryptRecord(store, env);
      assert(r.status === 'unreadable', '损坏记录必须保持不可读');
    }
  }
  await processRecords(store, annotations.records);
  assert(store.importCount === before, `重跑后导入次数从 ${before} 变为 ${store.importCount}`);
  assert(store.decryptCount >= 21 + 15 + 21, '解密调用确实发生（证明不是缓存结果）');
});

test('导入台账', '只出现 v1 的数据集：导入次数至多为实际不同版本数 1', async (ctx) => {
  const { keysDoc, annotations } = ctx;
  const store = new KeyStore(); // 使用浏览器默认 subtle
  for (const k of keysDoc.keys) {
    store.configure(k.version, Uint8Array.from(k.rawKeyHex.match(/.{2}/g).map((p) => parseInt(p, 16))));
  }
  const v1Records = annotations.records.filter((r) => r.envelope.ver === 1);
  assert(v1Records.length === 11, `v1 记录数应为 11，实际 ${v1Records.length}`);
  const results = await processRecords(store, v1Records);
  assert(results.every((r) => r.status === 'ok' || r.status === 'unreadable'), 'v1 子集状态合法');
  assert(store.importCount === 1, `仅 v1 应只导入 1 次，实际 ${store.importCount}`);
  deepEqual(store.snapshot().importedVersions, ['1'], '仅导入 v1');
});

test('导入台账', '并发处理同一版本的多条记录：导入 Promise 去重，仍只导入一次', async (ctx) => {
  const { keysDoc, annotations } = ctx;
  const { wrapped, calls } = spySubtle(crypto.subtle);
  const store = new KeyStore({ subtle: wrapped });
  for (const k of keysDoc.keys) {
    store.configure(k.version, Uint8Array.from(k.rawKeyHex.match(/.{2}/g).map((p) => parseInt(p, 16))));
  }
  const v2Records = annotations.records.filter((r) => r.envelope.ver === 2);
  await Promise.all(v2Records.map((r) => decryptRecord(store, r.envelope)));
  assert(calls.importKey === 1, `底层 importKey 调用次数应为 1，实际 ${calls.importKey}`);
  assert(store.importCount === 1, 'KeyStore 计数应为 1');
});

/* ---------------- 边界与畸形输入 ---------------- */

test('边界条件', '翻转合法标签末位 -> unreadable', async (ctx) => {
  const { keysDoc, annotations } = ctx;
  const store = new KeyStore();
  for (const k of keysDoc.keys) {
    store.configure(k.version, Uint8Array.from(k.rawKeyHex.match(/.{2}/g).map((p) => parseInt(p, 16))));
  }
  const env = annotations.records[0].envelope; // seq1, v1, 合法
  const parsed = parseEnvelope(env);
  parsed.tag[15] ^= 0x01;
  const mutated = { ...env, tag: bytesToBase64(parsed.tag) };
  const r = await decryptRecord(store, mutated);
  assert(r.ok === false && r.status === 'unreadable', `标签翻转结果：${r.status}`);
  assert(store.importCount === 1, '失败解密不得导致重复导入');
});

test('边界条件', '翻转密文首字节 -> unreadable', async (ctx) => {
  const store = new KeyStore();
  ctx.keysDoc.keys.forEach((k) => store.configure(k.version, Uint8Array.from(k.rawKeyHex.match(/.{2}/g).map((p) => parseInt(p, 16)))));
  const parsed = parseEnvelope(ctx.annotations.records[1].envelope);
  parsed.ciphertext[0] ^= 0x01;
  const r = await decryptRecord(store, { ...ctx.annotations.records[1].envelope, ciphertext: bytesToBase64(parsed.ciphertext) });
  assert(r.status === 'unreadable', `密文篡改结果：${r.status}`);
});

test('边界条件', '翻转 IV 字节 -> unreadable', async (ctx) => {
  const store = new KeyStore();
  ctx.keysDoc.keys.forEach((k) => store.configure(k.version, Uint8Array.from(k.rawKeyHex.match(/.{2}/g).map((p) => parseInt(p, 16)))));
  const parsed = parseEnvelope(ctx.annotations.records[2].envelope);
  parsed.iv[0] ^= 0x01;
  const r = await decryptRecord(store, { ...ctx.annotations.records[2].envelope, iv: bytesToBase64(parsed.iv) });
  assert(r.status === 'unreadable', `IV 篡改结果：${r.status}`);
});

test('边界条件', '非法 Base64 / IV 长度错误 / 空信封 -> malformed 且不抛异常', async (ctx) => {
  const store = new KeyStore();
  ctx.keysDoc.keys.forEach((k) => store.configure(k.version, Uint8Array.from(k.rawKeyHex.match(/.{2}/g).map((p) => parseInt(p, 16)))));
  const good = ctx.annotations.records[0].envelope;

  const r1 = await decryptRecord(store, { ver: 1, iv: '!!!not-base64!!!', tag: good.tag, ciphertext: good.ciphertext });
  assert(r1.status === 'malformed' && r1.code === 'bad-iv', `非法 base64：${JSON.stringify(r1)}`);

  const shortIv = bytesToBase64(new Uint8Array(5));
  const r2 = await decryptRecord(store, { ver: 1, iv: shortIv, tag: good.tag, ciphertext: good.ciphertext });
  assert(r2.status === 'malformed' && r2.code === 'bad-iv-length', `IV 长度：${JSON.stringify(r2)}`);

  const r3 = await decryptRecord(store, null);
  assert(r3.status === 'malformed' && r3.code === 'missing-envelope', '空信封');

  const r4 = await decryptRecord(store, { ver: 'abc', iv: good.iv, tag: good.tag, ciphertext: good.ciphertext });
  assert(r4.status === 'malformed' && r4.code === 'bad-version', `版本非法：${JSON.stringify(r4)}`);
});

test('边界条件', '未知版本 -> missing-key，且不发生任何导入', async (ctx) => {
  const store = new KeyStore();
  ctx.keysDoc.keys.forEach((k) => store.configure(k.version, Uint8Array.from(k.rawKeyHex.match(/.{2}/g).map((p) => parseInt(p, 16)))));
  const good = ctx.annotations.records[0].envelope;
  const r = await decryptRecord(store, { ...good, ver: 9 });
  assert(r.status === 'missing-key', `未知版本状态：${r.status}`);
  assert(r.version === '9', '应带回版本号');
  assert(store.importCount === 0, '缺钥拒绝不得触发导入');
});

test('边界条件', '空记录集 -> 空结果且 0 次导入', async () => {
  const store = new KeyStore();
  const results = await processRecords(store, []);
  assert(Array.isArray(results) && results.length === 0, '空集结果');
  assert(store.importCount === 0, '空集不应导入');
  deepEqual(summarizeRows([]), { total: 0, ok: 0, unreadable: 0, malformed: 0, missingKey: 0, error: 0, rejected: 0 }, '空汇总');
});

/* ---------------- 数据最小化投影 ---------------- */

test('数据最小化', 'publicRow 白名单仅含编号；公开模型 JSON 不含任何摘要', async (ctx) => {
  const { keysDoc, annotations, expected } = ctx;
  const store = new KeyStore();
  keysDoc.keys.forEach((k) => store.configure(k.version, Uint8Array.from(k.rawKeyHex.match(/.{2}/g).map((p) => parseInt(p, 16)))));
  const results = await processRecords(store, annotations.records);
  const pubRows = results.map((r, i) => publicRow(annotations.records[i].seq, r));

  for (const row of pubRows) {
    if (row.status === 'ok') {
      deepEqual(Object.keys(row).sort(), ['authorNo', 'page', 'seq', 'status'], `公开行字段白名单 seq=${row.seq}`);
    } else {
      assert(!('authorNo' in row) || row.authorNo === null, '失败行不得携带编号');
    }
  }
  const serialized = JSON.stringify(pubRows);
  for (const exp of expected.records) {
    assert(!serialized.includes(exp.summary), `公开投影泄漏摘要：seq=${exp.seq}`);
  }
  const reviewRows = results.map((r, i) => reviewRow(annotations.records[i].seq, r));
  assert(JSON.stringify(reviewRows).includes(expected.records[0].summary), '对照：内部投影应保留摘要');
  ctx.pubRows = pubRows;
});

/* ---------------- 真实页面 iframe 集成 ---------------- */

async function openPage(url, globalName) {
  const iframe = document.createElement('iframe');
  iframe.className = 'integration-frame';
  iframe.setAttribute('title', `${globalName} 集成检查帧`);
  iframe.src = url;
  document.body.append(iframe);

  const deadline = Date.now() + 25000;
  let page = null;
  while (Date.now() < deadline) {
    // 注意：导航提交后 iframe 的 contentDocument 会被替换为新 Document，
    // 必须每轮重新读取，不能在导航前缓存。
    const win = iframe.contentWindow;
    const doc = iframe.contentDocument;
    const state = win && win[globalName];
    try {
      if (state && state.ready && doc && doc.querySelector('[data-testid="rec-list"] .rec')) {
        page = { iframe, win, doc, state };
        break;
      }
    } catch {
      /* 跨文档加载早期访问可能抛错，重试 */
    }
    await wait(200);
  }
  assert(page, `${url} 页面状态未在超时内就绪`);
  return page;
}

test('页面集成', 'review.html：21 行、3 个不可读位于 7/14/21，含作者编号与摘要，导入计数=2', async () => {
  const page = await openPage(new URL('../review.html', import.meta.url).href, '__REVIEW_PAGE__');
  const { doc, state } = page;
  try {
    const rows = doc.querySelectorAll('[data-testid="rec-list"] .rec');
    assert(rows.length === 21, `审稿页行数 ${rows.length}`);
    const failSeqs = [...doc.querySelectorAll('.rec[data-status="unreadable"]')].map((li) => Number(li.dataset.seq)).sort((a, b) => a - b);
    deepEqual(failSeqs, [7, 14, 21], '审稿页损坏行位置');
    assert(doc.body.textContent.includes('AUTH-001'), '审稿页应显示 AUTH-001');
    assert(doc.body.textContent.includes('跨城市复现样本'), '审稿页应显示首条摘要');
    assert(doc.querySelector('[data-stat-value="stat-imports"]').textContent.trim() === '2', '导入计数应为 2');
    assert(doc.querySelectorAll('.kvs-imported').length === 2, '两个版本各一条已导入台账');
    assert(state.stats.ok === 18 && state.stats.unreadable === 3, '页面状态统计');

    // 同会话重跑：导入次数保持 2。
    doc.querySelector('[data-testid="rerun-same"]').click();
    const deadline = Date.now() + 10000;
    while (Date.now() < deadline && state.runs < 2) await wait(150);
    assert(state.runs >= 2, '同会话重跑应完成');
    assert(state.store.importCount === 2, `同会话重跑后导入次数 ${state.store.importCount}`);
    assert(doc.querySelector('[data-stat-value="stat-imports"]').textContent.trim() === '2', 'DOM 导入计数仍为 2');

    // 新会话：计数重置后仍为 2（两代都出现）。
    doc.querySelector('[data-testid="rerun-new"]').click();
    while (Date.now() < deadline + 8000 && state.runs < 3) await wait(150);
    assert(state.runs >= 3, '新会话重跑应完成');
    assert(state.store.importCount === 2, `新会话导入次数 ${state.store.importCount}`);
  } finally {
    page.iframe.remove();
  }
});

test('页面集成', 'public.html：仅编号、无摘要文本、损坏条不出现其编号，导入计数=2', async () => {
  const page = await openPage(new URL('../public.html', import.meta.url).href, '__PUBLIC_PAGE__');
  const { doc, state } = page;
  try {
    const rows = doc.querySelectorAll('[data-testid="rec-list"] .rec');
    assert(rows.length === 21, `公开页行数 ${rows.length}`);
    const failSeqs = [...doc.querySelectorAll('.rec[data-status="unreadable"]')].map((li) => Number(li.dataset.seq)).sort((a, b) => a - b);
    deepEqual(failSeqs, [7, 14, 21], '公开页损坏行位置');
    assert(doc.querySelectorAll('.field-summary, .summary').length === 0, '公开页不得渲染摘要节点');

    // 合法条目的编号应出现；损坏三条的编号绝不能出现在公开 DOM 中。
    for (let seq = 1; seq <= 21; seq += 1) {
      const code = `AUTH-${String(seq).padStart(3, '0')}`;
      const present = doc.body.textContent.includes(code);
      if ([7, 14, 21].includes(seq)) assert(!present, `损坏条 ${code} 的编号不应公开`);
      else assert(present, `合法条 ${code} 应显示编号`);
    }
    // 任意一条摘要的特征文本都不得出现在公开页。
    const leakedSummaryFragments = ['跨城市复现样本', '误差棒未标注', '效应量支撑', '逐条回复审稿意见'];
    for (const fragment of leakedSummaryFragments) {
      assert(!doc.body.textContent.includes(fragment), `公开页泄漏摘要片段：${fragment}`);
    }
    assert(doc.querySelector('[data-stat-value="stat-imports"]').textContent.trim() === '2', '公开页导入计数应为 2');
    assert(state.rows.every((r) => r.status !== 'ok' || Object.keys(r).sort().join(',') === 'authorNo,page,seq,status'), '页面状态行白名单');

    doc.querySelector('[data-testid="rerun-same"]').click();
    const deadline = Date.now() + 10000;
    while (Date.now() < deadline && state.runs < 2) await wait(150);
    assert(state.runs >= 2, '公开页同会话重跑完成');
    assert(state.store.importCount === 2, '公开页同会话重跑导入不增加');
  } finally {
    page.iframe.remove();
  }
});

/* ---------------- 运行器与渲染 ---------------- */

function renderResult(item, index) {
  const li = h('li', {
    class: `test-item ${item.passed ? 'pass' : 'fail'}`,
    dataset: { testIndex: String(index), group: item.group },
  }, [
    h('span', { class: 'test-mark', text: item.passed ? '✓' : '✕' }),
    h('div', {}, [
      h('div', { class: 'test-name', text: `[${item.group}] ${item.name}` }),
      item.passed ? null : h('div', { class: 'test-detail', text: item.error || '未知错误' }),
    ]),
  ]);
  return li;
}

async function main() {
  const summaryEl = document.getElementById('test-summary');
  const countEl = document.getElementById('test-count');
  const verdictEl = document.getElementById('test-verdict');
  const listEl = document.getElementById('test-results');

  const ctx = {};
  try {
    const [keysDoc, annotations, expected] = await Promise.all([
      loadJson(dataUrl('keys.json')),
      loadJson(dataUrl('annotations.json')),
      loadJson(dataUrl('expected.json')),
    ]);
    ctx.keysDoc = keysDoc;
    ctx.annotations = annotations;
    ctx.expected = expected;
  } catch (err) {
    countEl.textContent = '数据加载失败';
    verdictEl.textContent = '请通过本地 HTTP 服务打开 tests.html';
    verdictEl.className = 'test-verdict has-fail';
    listEl.append(h('li', { class: 'test-item fail' }, [
      h('span', { class: 'test-mark', text: '✕' }),
      h('div', {}, [h('div', { class: 'test-name', text: '无法加载 data/*.json' }), h('div', { class: 'test-detail', text: String(err?.stack || err) })]),
    ]));
    window.__BROWSER_TEST_SUMMARY__ = { passed: 0, failed: 1, total: 1, fatal: String(err) };
    return;
  }

  let passed = 0;
  let failed = 0;
  const outcome = [];
  for (const t of tests) {
    let item;
    try {
      await t.fn(ctx);
      item = { ...t, passed: true };
      passed += 1;
    } catch (err) {
      item = { ...t, passed: false, error: err?.stack || String(err) };
      failed += 1;
    }
    outcome.push(item);
    listEl.append(renderResult(item, outcome.length - 1));
    countEl.textContent = `${passed} 通过 · ${failed} 失败`;
    countEl.className = `test-count ${failed ? 'fail' : 'pass'}`;
  }

  const total = passed + failed;
  verdictEl.textContent = failed === 0 ? `全部通过（${total}/${total}）` : `存在失败（${passed}/${total}）`;
  verdictEl.className = `test-verdict ${failed === 0 ? 'all-pass' : 'has-fail'}`;
  document.title = failed === 0 ? `自检通过 ${total}/${total} · 密封批注` : `自检失败 ${failed} 项 · 密封批注`;
  window.__BROWSER_TEST_SUMMARY__ = { passed, failed, total, results: outcome.map((r) => ({ group: r.group, name: r.name, passed: r.passed })) };
  summaryEl.dataset.done = 'true';
}

main().catch((err) => {
  console.error('[browser-tests] runner fatal', err);
  window.__BROWSER_TEST_SUMMARY__ = { passed: 0, failed: 1, total: 1, fatal: String(err?.stack || err) };
});
