// tests/browser-tests.js
// 真实浏览器环境下的端到端断言：直接使用平台 Cache Storage / crypto.subtle / Response，
// 验证题面公开样例契约与“单次命名空间删除退场”的全部正常与边界条件。
// 结果写入 window.__TEST_REPORT__ 并渲染到页面；scripts/run-browser-check.mjs 会读取它。

import { createBox, createMemoryStorage } from '../src/cache-box.js';
import {
  NAMESPACES,
  SAMPLE_NAMESPACE_IDS,
  SAMPLE_SHARED_PATH,
  REVIEW_NAMESPACE_ID,
  LOOKALIKE_NAMESPACE_ID,
  PUBLIC_CURRENT_ID,
  PUBLIC_LEGACY_ID,
  entryBytes,
  manifestByteSize,
} from '../src/fixtures.js';

const $ = (id) => document.getElementById(id);

function assert(condition, message) {
  if (!condition) throw new Error(message || '断言失败');
}
function eq(actual, expected, message) {
  if (!Object.is(actual, expected)) {
    throw new Error(`${message ?? '相等断言'}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
}

const results = [];
let runStartedPerf = 0;
let runStartedWall = null;

function render() {
  const passed = results.filter((r) => r.status === 'pass').length;
  const failed = results.filter((r) => r.status === 'fail').length;
  const summary = $('summary');
  if (summary) {
    summary.textContent = `共 ${results.length} 项 · 通过 ${passed} · 失败 ${failed}`;
    summary.className = `summary ${failed ? 'has-fail' : 'has-pass'}`;
  }
  const list = $('results');
  if (list) {
    list.innerHTML = results.map((r, i) => `
      <li class="case ${r.status}">
        <div class="case-head">
          <span class="case-index">${String(i + 1).padStart(2, '0')}</span>
          <span class="case-name">${escapeHtml(r.name)}</span>
          <span class="case-status">${r.status === 'pass' ? '✓ PASS' : '✗ FAIL'} · ${r.durationMs.toFixed(1)}ms</span>
        </div>
        ${r.message ? `<pre class="case-msg">${escapeHtml(r.message)}</pre>` : ''}
      </li>`).join('');
  }
  const report = window.__TEST_REPORT__;
  if (report) {
    $('report-json').textContent = JSON.stringify(report, null, 2);
  }
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

async function caseRun(name, fn) {
  const started = performance.now();
  try {
    await fn();
    results.push({ name, status: 'pass', durationMs: performance.now() - started });
  } catch (err) {
    results.push({
      name,
      status: 'fail',
      durationMs: performance.now() - started,
      message: err?.stack ? String(err.stack).split('\n').slice(0, 6).join('\n') : String(err),
    });
  }
  render();
}

/** 在 CacheStorage.prototype.delete 上安装计数探针，返回 calls 与 restore。 */
function spyNativeDelete() {
  const proto = Object.getPrototypeOf(window.caches);
  const nativeDelete = proto.delete;
  const calls = [];
  proto.delete = function patchedDelete(name) {
    calls.push(String(name));
    return nativeDelete.call(this, name);
  };
  return {
    calls,
    restore() {
      proto.delete = nativeDelete;
    },
  };
}

async function harnessCleanup() {
  // 仅测试夹具清理：删除清单内命名空间与已知诱饵；不计入任何退场断言。
  const known = [...NAMESPACES.map((n) => n.id), 'ex-staff-boundary-decoy'];
  for (const id of known) {
    try { await window.caches.delete(id); } catch { /* 不存在即忽略 */ }
  }
}

const baselineSampleHashes = new Map();

async function runAll() {
  results.length = 0;
  runStartedPerf = performance.now();
  runStartedWall = new Date();
  window.__TEST_REPORT__ = null;
  render();

  const box = createBox({ storage: createMemoryStorage() });
  const cachesApi = window.caches;

  await caseRun('环境：localhost 安全上下文、Cache Storage、WebCrypto、Response 均可用', async () => {
    eq(window.isSecureContext, true, 'isSecureContext 应为 true（http://localhost / 127.0.0.1）');
    assert(typeof window.caches !== 'undefined', 'window.caches 存在');
    assert(!!window.crypto?.subtle, 'crypto.subtle 存在');
    assert(typeof Response === 'function', 'Response 构造器存在');
    assert(location.origin.startsWith('http://'), `源应为 http(s)，实际 ${location.origin}`);
  });

  await caseRun('清单契约：四个命名空间齐全，样例三 id 与公开样例逐字一致', async () => {
    assert(JSON.stringify(SAMPLE_NAMESPACE_IDS) === JSON.stringify(['ex-public', 'ex-staff', 'ex-stafford']),
      `样例 id 列表不符：${JSON.stringify(SAMPLE_NAMESPACE_IDS)}`);
    const ids = NAMESPACES.map((n) => n.id);
    for (const id of [PUBLIC_CURRENT_ID, PUBLIC_LEGACY_ID, REVIEW_NAMESPACE_ID, LOOKALIKE_NAMESPACE_ID]) {
      assert(ids.includes(id), `缺少命名空间 ${id}`);
    }
    for (const id of SAMPLE_NAMESPACE_IDS) {
      const ns = NAMESPACES.find((n) => n.id === id);
      assert(ns.entries.some((e) => e.path === SAMPLE_SHARED_PATH), `${id} 含 ${SAMPLE_SHARED_PATH}`);
    }
  });

  await caseRun('样例输入：相同相对 URL /hall/notice.txt 在三命名空间中正文两两不同且带各自标记', async () => {
    const texts = [];
    for (const id of SAMPLE_NAMESPACE_IDS) {
      const entry = NAMESPACES.find((n) => n.id === id).entries.find((e) => e.path === SAMPLE_SHARED_PATH);
      const text = new TextDecoder().decode(entryBytes(entry));
      texts.push(text);
      assert(text.includes(id), `正文包含命名空间标记 ${id}`);
      assert(text.includes('合成'), '正文为合成内容');
    }
    assert(new Set(texts).size === 3, '三份正文必须两两不同');
  });

  await caseRun('测试夹具清理（harness）后装载全部合成缓存', async () => {
    await harnessCleanup();
    const t0 = performance.now();
    const seeded = await box.seedAll();
    const seedMs = performance.now() - t0;
    eq(seeded.seeded.length, NAMESPACES.length, '装载命名空间数');
    const keys = await cachesApi.keys();
    for (const ns of NAMESPACES) assert(keys.includes(ns.id), `keys 含 ${ns.id}`);
    for (const ns of NAMESPACES) {
      const cache = await cachesApi.open(ns.id);
      const reqKeys = await cache.keys();
      eq(reqKeys.length, ns.entries.length, `${ns.id} 条目数`);
    }
    window.__seedMs = seedMs;
  });

  await caseRun('正常基线：verifyAll 全部 URL 可读且 SHA-256 与合成字节一致', async () => {
    const report = await box.verifyAll();
    eq(report.total, manifestByteSize().entries, 'URL 总数');
    eq(report.unreadableCount, 0, '无不可读条目');
    eq(report.mismatchCount, 0, '无字节不一致');
    assert(report.allByteExact);
    for (const id of SAMPLE_NAMESPACE_IDS) {
      const entry = NAMESPACES.find((n) => n.id === id).entries.find((e) => e.path === SAMPLE_SHARED_PATH);
      const r = await box.readEntry(id, entry);
      assert(r.readable && r.byteExact, `${id}/${SAMPLE_SHARED_PATH} 原字节一致`);
      baselineSampleHashes.set(id, r.sha256);
    }
    assert(new Set(baselineSampleHashes.values()).size === 3, '同 URL 跨命名空间哈希两两不同');
  });

  await caseRun('边界：中文 UTF-8 文本与 512 字节全值域二进制样本原字节往返', async () => {
    for (const id of SAMPLE_NAMESPACE_IDS) {
      const notice = NAMESPACES.find((n) => n.id === id).entries.find((e) => e.path === '/hall/notice.txt');
      const r = await box.readEntry(id, notice);
      assert(r.byteExact, `${id} notice 哈希一致`);
      const cache = await cachesApi.open(id);
      const resp = await cache.match(new Request(new URL(notice.path, location.origin).href));
      const decoded = new TextDecoder().decode(new Uint8Array(await resp.arrayBuffer()));
      assert(decoded.includes('同源展箱'), `${id} 中文未损坏`);

      const blob = NAMESPACES.find((n) => n.id === id).entries.find((e) => e.path === '/hall/blob.bin');
      const br = await box.readEntry(id, blob);
      assert(br.byteExact && br.length === 512, `${id} blob 哈希/长度一致`);
      const bresp = await cache.match(new Request(new URL(blob.path, location.origin).href));
      const bytes = new Uint8Array(await bresp.arrayBuffer());
      eq(bytes[0], blob.bytes[0], `${id} blob 首字节`);
      eq(bytes[511], blob.bytes[511], `${id} blob 末字节`);
      assert(new Set(bytes).size === 256, `${id} blob 覆盖全部字节值`);
    }
  });

  await caseRun('防御性数据最小化：重复装载/核验期间零 fetch、零外部请求', async () => {
    const origFetch = window.fetch;
    const fetchCalls = [];
    window.fetch = (...args) => {
      fetchCalls.push(String(args[0]));
      return origFetch.apply(window, args);
    };
    try {
      await box.seedAll();
      await box.verifyAll();
    } finally {
      window.fetch = origFetch;
    }
    eq(fetchCalls.length, 0, `缓存装载/核验不得发起网络请求，实际：${fetchCalls.join(', ')}`);
    const externalResources = performance.getEntriesByType('resource')
      .map((e) => new URL(e.name, location.origin))
      .filter((u) => u.origin !== location.origin);
    eq(externalResources.length, 0, `页面资源不得跨源：${externalResources.map((u) => u.href).join(', ')}`);
  });

  // 近名诱饵必须在退场前存在，用于证明删除按完整命名空间名精确命中。
  const decoyCache = await cachesApi.open('ex-staff-boundary-decoy');
  await decoyCache.put(`${location.origin}/decoy/near-name.txt`,
    new Response(new TextEncoder().encode('decoy-ex-staff-prefix-bytes'), {
      headers: { 'Content-Type': 'text/plain' },
    }));

  let exitResult;
  let spy;
  await caseRun('核心动作：执行退场 —— 原生 caches.delete 探针记录恰好一次且目标为 ex-staff', async () => {
    spy = spyNativeDelete();
    exitResult = await box.exitReviewPackage();
    spy.restore();
    eq(exitResult.deleteCalls, 1, '编排结果 deleteCalls=1');
    eq(exitResult.targetNamespace, 'ex-staff');
    eq(exitResult.deleted, true, '删除返回 true');
    assert(JSON.stringify(spy.calls) === JSON.stringify(['ex-staff']),
      `原生 delete 调用序列应为 ["ex-staff"]，实际 ${JSON.stringify(spy.calls)}`);
    const audit = box.getAudit();
    eq(audit.deleteOperations, 1, '审计删除事件数');
    assert(JSON.stringify(audit.nativeDeleteTargets) === JSON.stringify(['ex-staff']), '审计目标序列');
  });

  await caseRun('题面可观察结果：退场后 ex-staff 全部 URL 在该命名空间不可读，且命名空间未被 open 复活', async () => {
    eq(await cachesApi.has('ex-staff'), false, 'caches.has("ex-staff") === false');
    const staffNs = NAMESPACES.find((n) => n.id === REVIEW_NAMESPACE_ID);
    for (const entry of staffNs.entries) {
      const r = await box.readEntry(REVIEW_NAMESPACE_ID, entry);
      eq(r.readable, false, `${entry.path} 不可读`);
      eq(r.reason, 'namespace-absent', `${entry.path} 原因为命名空间缺失`);
    }
    eq(await cachesApi.has('ex-staff'), false, '逐条读取后 ex-staff 仍不存在（未被 open 重建）');
    assert(!(await cachesApi.keys()).includes('ex-staff'), 'keys() 不含 ex-staff');
  });

  await caseRun('幸存者：ex-public / ex-public-2025 / ex-stafford 逐个 URL 原字节返回（含样例同路径）', async () => {
    const outcome = await box.verifyExitOutcome();
    assert(outcome.ok, `退场总核验应通过：${JSON.stringify({
      absent: outcome.targetNamespaceAbsent,
      targetAllUnreadable: outcome.targetAllUnreadable,
      survivorsExact: outcome.survivorsAllExact,
    })}`);
    for (const id of [PUBLIC_CURRENT_ID, PUBLIC_LEGACY_ID, LOOKALIKE_NAMESPACE_ID]) {
      eq(await cachesApi.has(id), true, `${id} 仍存在`);
      const ns = NAMESPACES.find((n) => n.id === id);
      for (const entry of ns.entries) {
        const r = await box.readEntry(id, entry);
        assert(r.readable && r.byteExact, `${id}/${entry.path} 原字节一致`);
      }
    }
    for (const id of [PUBLIC_CURRENT_ID, LOOKALIKE_NAMESPACE_ID]) {
      const entry = NAMESPACES.find((n) => n.id === id).entries.find((e) => e.path === SAMPLE_SHARED_PATH);
      const r = await box.readEntry(id, entry);
      eq(r.sha256, baselineSampleHashes.get(id), `${id} 同路径哈希与退场前基线一致`);
    }
  });

  await caseRun('边界：近名/前缀诱饵 ex-staff-boundary-decoy 与 ex-stafford 均未被误删', async () => {
    eq(await cachesApi.has('ex-staff-boundary-decoy'), true, '前缀诱饵缓存仍在');
    const decoy = await cachesApi.open('ex-staff-boundary-decoy');
    const resp = await decoy.match(`${location.origin}/decoy/near-name.txt`);
    assert(!!resp, '诱饵 URL 可读');
    const text = new TextDecoder().decode(new Uint8Array(await resp.arrayBuffer()));
    eq(text, 'decoy-ex-staff-prefix-bytes', '诱饵字节原样');
    eq(await cachesApi.has('ex-stafford'), true, 'ex-stafford 精确名保留');
  });

  await caseRun('边界：同会话重复退场调用不再触发任何原生 delete', async () => {
    const spy2 = spyNativeDelete();
    const second = await box.exitReviewPackage();
    spy2.restore();
    eq(second.alreadyExited, true, '第二次结果标记 alreadyExited');
    eq(second.deleteCalls, 0, '第二次 deleteCalls=0');
    eq(spy2.calls.length, 0, `探针不应记录新删除，实际 ${JSON.stringify(spy2.calls)}`);
  });

  await caseRun('性能：真实浏览器中装载与全量核验在宽松阈值内完成', async () => {
    const t0 = performance.now();
    await box.seedAll();
    await box.verifyAll();
    const ms = performance.now() - t0;
    assert(ms < 5000, `装载+核验耗时 ${ms.toFixed(1)}ms 超过 5000ms 阈值`);
    window.__perfMs = ms;
  });

  // 清理诱饵，保留题面四个命名空间的退场后状态供人工查看。
  try { await cachesApi.delete('ex-staff-boundary-decoy'); } catch { /* ignore */ }

  const passed = results.filter((r) => r.status === 'pass').length;
  const failed = results.filter((r) => r.status === 'fail').length;
  window.__TEST_REPORT__ = {
    schema: 'cache-box-browser-test-report/v1',
    finishedAt: new Date().toISOString(),
    runAt: runStartedWall ? runStartedWall.toISOString() : null,
    durationMs: Math.round(performance.now() - runStartedPerf),
    origin: location.origin,
    userAgent: navigator.userAgent,
    secureContext: window.isSecureContext,
    total: results.length,
    passed,
    failed,
    perfSeedMs: typeof window.__seedMs === 'number' ? Math.round(window.__seedMs) : null,
    perfSeedAndVerifyMs: typeof window.__perfMs === 'number' ? Math.round(window.__perfMs) : null,
    results,
  };
  render();
  document.body.dataset.testDone = failed === 0 ? 'pass' : 'fail';
  // 控制台也输出简明结果，便于人工在 DevTools 查看。
  // eslint-disable-next-line no-console
  console.log(`[browser-tests] ${passed}/${results.length} passed`, window.__TEST_REPORT__);
}

const rerunBtn = $('btn-rerun');
if (rerunBtn) rerunBtn.addEventListener('click', () => { runAll(); });

runAll().catch((err) => {
  window.__TEST_REPORT__ = { fatal: String(err?.stack ?? err), total: 0, passed: 0, failed: 1 };
  document.body.dataset.testDone = 'fail';
  // eslint-disable-next-line no-console
  console.error('[browser-tests] runner fatal', err);
});
