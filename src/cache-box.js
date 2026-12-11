// src/cache-box.js
// 展箱缓存编排核心：装载（put 合成 Response）、逐字节核验、单次命名空间退场。
// 所有平台依赖（caches / crypto / Response / storage / origin）均可注入，
// 以便在 Node 中用内存假实现跑同一套编排逻辑；浏览器入口使用默认全局实现。

import {
  NAMESPACES,
  REVIEW_NAMESPACE_ID,
  entryBytes,
  absoluteUrl,
  planExit,
} from './fixtures.js';

export const STATE_KEY = 'cache-box.state.v1';

export function createMemoryStorage() {
  const map = new Map();
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => {
      map.set(key, String(value));
    },
    removeItem: (key) => {
      map.delete(key);
    },
    clear: () => map.clear(),
  };
}

function defaultStorage() {
  try {
    if (typeof globalThis.localStorage !== 'undefined') return globalThis.localStorage;
  } catch {
    // 某些受限上下文访问 localStorage 会抛异常，退回内存实现。
  }
  return createMemoryStorage();
}

function toHex(buffer) {
  const bytes = new Uint8Array(buffer);
  let out = '';
  for (let i = 0; i < bytes.length; i += 1) {
    out += bytes[i].toString(16).padStart(2, '0');
  }
  return out;
}

/**
 * @param {object} [deps]
 * @param {CacheStorage} [deps.caches]
 * @param {Crypto} [deps.crypto]
 * @param {typeof Response} [deps.Response]
 * @param {Storage} [deps.storage]
 * @param {string} [deps.origin]
 * @param {() => string} [deps.now]
 * @param {Array} [deps.manifest]
 */
export function createBox(deps = {}) {
  const cachesImpl = deps.caches === undefined ? globalThis.caches : deps.caches;
  const cryptoImpl = deps.crypto === undefined ? globalThis.crypto : deps.crypto;
  const ResponseImpl = deps.Response === undefined ? globalThis.Response : deps.Response;
  const storage = deps.storage === undefined ? defaultStorage() : deps.storage;
  const origin = deps.origin ?? (typeof globalThis.location !== 'undefined' && globalThis.location.origin)
    ?? 'http://localhost';
  const now = deps.now ?? (() => new Date().toISOString());
  const manifest = deps.manifest ?? NAMESPACES;

  if (!cachesImpl) {
    throw new Error('当前环境没有 Cache Storage（caches）。请通过 http://localhost 静态服务打开本页。');
  }
  if (!cryptoImpl?.subtle) {
    throw new Error('当前环境没有 crypto.subtle（需要安全上下文，如 http://localhost 或 https）。');
  }

  /** @type {Array<{seq:number,at:string,type:string,target?:string,detail?:string,result?:unknown}>} */
  const events = [];
  let seq = 0;
  function log(type, fields = {}) {
    seq += 1;
    const event = { seq, at: now(), type, ...fields };
    events.push(event);
    return event;
  }

  function readState() {
    try {
      const raw = storage.getItem(STATE_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch {
      return {};
    }
  }

  function writeState(state) {
    try {
      storage.setItem(STATE_KEY, JSON.stringify(state));
    } catch {
      // 持久标记写失败不影响本次缓存操作的正确性。
    }
  }

  async function sha256(bytes) {
    const digest = await cryptoImpl.subtle.digest('SHA-256', bytes);
    return toHex(digest);
  }

  function urlFor(path) {
    return absoluteUrl(path, origin);
  }

  /**
   * 把一个命名空间的全部合成条目以 Response 形式写入 Cache Storage。
   * 只使用 cache.put（幂等覆盖同键），不调用任何 delete。
   */
  async function seedNamespace(ns) {
    const cache = await cachesImpl.open(ns.id);
    for (const entry of ns.entries) {
      const body = entryBytes(entry);
      const response = new ResponseImpl(body, {
        status: 200,
        headers: {
          'Content-Type': entry.contentType,
          'X-Synthetic-Source': 'cache-box-fixture',
          'X-Cache-Namespace': ns.id,
        },
      });
      await cache.put(urlFor(entry.path), response);
    }
    log('seed-namespace', {
      target: ns.id,
      detail: `写入 ${ns.entries.length} 个合成 URL`,
      entries: ns.entries.length,
    });
    return { namespace: ns.id, entries: ns.entries.length };
  }

  /**
   * 装载清单。includeReview=false 时跳过退场目标（用于退场后刷新页面的启动）。
   */
  async function seedAll(options = {}) {
    const { includeReview = true } = options;
    const seeded = [];
    for (const ns of manifest) {
      if (!includeReview && ns.id === REVIEW_NAMESPACE_ID) continue;
      seeded.push(await seedNamespace(ns));
    }
    log('seed-all', { detail: `装载 ${seeded.length} 个命名空间`, namespaces: seeded.map((s) => s.namespace) });
    return { seeded };
  }

  async function listNamespaceKeys() {
    return [...(await cachesImpl.keys())];
  }

  async function hasNamespace(id) {
    return cachesImpl.has(id);
  }

  /**
   * 读取单条 URL 并做逐字节核验。
   * 关键防御：命名空间不存在时绝不调用 caches.open（open 会重新创建空缓存），
   * 因此退场后不会“顺手复活” ex-staff。
   */
  async function readEntry(nsId, entry) {
    const url = urlFor(entry.path);
    if (!(await cachesImpl.has(nsId))) {
      return {
        namespace: nsId,
        path: entry.path,
        url,
        readable: false,
        reason: 'namespace-absent',
        expectedSha256: await sha256(entryBytes(entry)),
      };
    }
    const cache = await cachesImpl.open(nsId);
    const response = await cache.match(url);
    if (!response) {
      return {
        namespace: nsId,
        path: entry.path,
        url,
        readable: false,
        reason: 'url-miss',
        expectedSha256: await sha256(entryBytes(entry)),
      };
    }
    const actual = new Uint8Array(await response.arrayBuffer());
    const expected = entryBytes(entry);
    const [actualSha256, expectedSha256] = await Promise.all([
      sha256(actual),
      sha256(expected),
    ]);
    return {
      namespace: nsId,
      path: entry.path,
      url,
      readable: true,
      reason: 'ok',
      contentType: response.headers.get('content-type') ?? entry.contentType,
      length: actual.length,
      expectedLength: expected.length,
      sha256: actualSha256,
      expectedSha256,
      byteExact: actual.length === expected.length && actualSha256 === expectedSha256,
    };
  }

  /** 全量核验清单中每个命名空间的每个 URL。 */
  async function verifyAll() {
    const namespaces = [];
    let total = 0;
    let exact = 0;
    let unreadable = 0;
    let mismatch = 0;
    for (const ns of manifest) {
      const present = await cachesImpl.has(ns.id);
      const entries = [];
      for (const entry of ns.entries) {
        const result = await readEntry(ns.id, entry);
        entries.push(result);
        total += 1;
        if (!result.readable) unreadable += 1;
        else if (result.byteExact) exact += 1;
        else mismatch += 1;
      }
      namespaces.push({ id: ns.id, title: ns.title, role: ns.role, present, entries });
    }
    const report = {
      at: now(),
      total,
      byteExactCount: exact,
      unreadableCount: unreadable,
      mismatchCount: mismatch,
      allByteExact: mismatch === 0 && unreadable === 0,
      namespaces,
    };
    log('verify-all', {
      detail: `核验 ${total} 个 URL：原字节一致 ${exact}，不可读 ${unreadable}，不一致 ${mismatch}`,
    });
    return report;
  }

  /** 退场后的定向核验：目标全部不可读，其余全部原字节一致。 */
  async function verifyExitOutcome() {
    const report = await verifyAll();
    const target = report.namespaces.find((n) => n.id === REVIEW_NAMESPACE_ID) ?? null;
    const survivors = report.namespaces.filter((n) => n.id !== REVIEW_NAMESPACE_ID);
    const targetAllUnreadable = !!target && target.entries.every((e) => !e.readable);
    const targetNamespaceAbsent = !!target && target.present === false;
    const survivorsAllExact = survivors.every((n) => n.entries.every((e) => e.readable && e.byteExact));
    return {
      at: now(),
      targetNamespace: REVIEW_NAMESPACE_ID,
      targetNamespaceAbsent,
      targetAllUnreadable,
      survivorsAllExact,
      expectedPlan: planExit(manifest),
      ok: targetNamespaceAbsent && targetAllUnreadable && survivorsAllExact,
      report,
    };
  }

  // 退场调用去重：并发点击合并为同一次流程；完成后的重复调用返回零删除的跳过结果。
  let exitPromise = null;
  let exitResult = null;

  /**
   * 执行退场。
   * 严格不变量：每次“退场动作”至多触发一次 caches.delete，且目标固定为 ex-staff；
   * 不删除其他命名空间，不做整域清空与重建。
   */
  async function exitReviewPackage() {
    if (exitResult) {
      log('exit-skip', {
        target: REVIEW_NAMESPACE_ID,
        detail: '本会话退场已完成，重复调用不产生新的删除操作',
        deleteCalls: 0,
      });
      return { ...exitResult, alreadyExited: true, deleteCalls: 0, repeatedCall: true };
    }
    if (exitPromise) return exitPromise;
    exitPromise = (async () => {
      const state = readState();
      const tombstoned = state.exited?.[REVIEW_NAMESPACE_ID] === true;
      const exists = await cachesImpl.has(REVIEW_NAMESPACE_ID);

      if (tombstoned || !exists) {
        state.exited = { ...(state.exited ?? {}), [REVIEW_NAMESPACE_ID]: true };
        writeState(state);
        log('exit-skip', {
          target: REVIEW_NAMESPACE_ID,
          detail: tombstoned ? '持久退场标记已存在，零删除调用' : '目标命名空间已不存在，零删除调用',
          deleteCalls: 0,
        });
        return {
          ok: true,
          targetNamespace: REVIEW_NAMESPACE_ID,
          deleted: false,
          deleteCalls: 0,
          alreadyExited: true,
          reason: tombstoned ? 'tombstone' : 'namespace-absent',
        };
      }

      // —— 本次退场唯一的缓存删除操作：一次删除整个独立命名空间 ——
      const deleted = await cachesImpl.delete(REVIEW_NAMESPACE_ID);
      log('cache-delete', {
        target: REVIEW_NAMESPACE_ID,
        result: deleted,
        detail: `caches.delete("${REVIEW_NAMESPACE_ID}") 执行一次`,
        deleteCalls: 1,
      });

      state.exited = { ...(state.exited ?? {}), [REVIEW_NAMESPACE_ID]: true };
      writeState(state);

      return {
        ok: true,
        targetNamespace: REVIEW_NAMESPACE_ID,
        deleted: Boolean(deleted),
        deleteCalls: 1,
        alreadyExited: false,
      };
    })();
    // 失败时清除 in-flight 缓存，允许后续重试；成功后由 exitResult 短路重复调用。
    exitPromise.catch(() => {
      exitPromise = null;
    });
    const result = await exitPromise;
    exitResult = result;
    return result;
  }

  /** 启动：首次进入装载全部；若已退场则只补装幸存命名空间，绝不复活 ex-staff。 */
  async function boot() {
    const state = readState();
    const staffExited = state.exited?.[REVIEW_NAMESPACE_ID] === true;
    await seedAll({ includeReview: !staffExited });
    log('boot', { detail: staffExited ? '检测到退场标记，跳过评议包装载' : '首次/正常启动，装载全部样例' });
    return { staffExited };
  }

  /** 显式“重新装载演示数据”：只做 put 写入，不调用任何 delete，并清除退场标记。 */
  async function resetDemo() {
    exitPromise = null;
    exitResult = null;
    writeState({});
    const seeded = await seedAll({ includeReview: true });
    log('reset-demo', { detail: '重新写入全部合成样例（仅 put，无删除）', namespaces: seeded.seeded.map((s) => s.namespace) });
    return { ok: true, seeded: seeded.seeded };
  }

  function getAudit() {
    return {
      events: events.slice(),
      deleteOperations: events.filter((e) => e.type === 'cache-delete').length,
      nativeDeleteTargets: events.filter((e) => e.type === 'cache-delete').map((e) => e.target),
    };
  }

  async function snapshot() {
    const keys = await listNamespaceKeys();
    return {
      origin,
      keys,
      staffPresent: keys.includes(REVIEW_NAMESPACE_ID),
      audit: getAudit(),
      state: readState(),
    };
  }

  return {
    manifest,
    stateKey: STATE_KEY,
    boot,
    seedAll,
    seedNamespace,
    resetDemo,
    exitReviewPackage,
    verifyAll,
    verifyExitOutcome,
    readEntry,
    hasNamespace,
    listNamespaceKeys,
    getAudit,
    snapshot,
    sha256,
    // 测试辅助
    _internals: { readState, writeState, urlFor },
  };
}

// 浏览器页面使用的默认单例（真实全局 Cache Storage）。
// 懒创建：Node 环境导入本模块（仅跑纯逻辑测试）时不会因缺少 caches 而失败。
let browserBoxInstance = null;
export function getBrowserBox() {
  if (!browserBoxInstance) browserBoxInstance = createBox();
  return browserBoxInstance;
}
