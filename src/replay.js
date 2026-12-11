/**
 * replay.js —— 内部回放引擎（浏览器 / Node 同构）。
 *
 * 关键不变量：
 *  - 每条告警先用 core.routeAlert 按“自己的发布号”同步定位，绝不跨版本借用段表；
 *  - 每份私有符号资料按 releaseKey  memoize：37 条交错告警也只会触发一次加载；
 *  - 资料到达顺序不影响路由结果（路由不等待资料），只影响符号富化完成先后；
 *  - 计量来自 loader 返回的真实正文字节数，总正文 = 各版本一份 4 KiB = 8192 B 上限。
 */

import { routeAlert } from './core.js';

/** 解析 .sym 合成符号资料中的记录行：`SYM-OLD-0001|符号名|说明`。 */
export function parseSymbolText(text) {
  const map = new Map();
  if (typeof text !== 'string') return map;
  for (const line of text.split(/\r?\n/)) {
    const m = /^(SYM-[A-Z]+-\d{4})\s*\|\s*([^|]*?)\s*(?:\|\s*(.*?))?\s*$/.exec(line);
    if (m) {
      map.set(m[1], { id: m[1], label: m[2].trim(), detail: (m[3] ?? '').trim() });
    }
  }
  return map;
}

/**
 * 资料存储：同一 releaseKey 的 loader 只调用一次，并发调用复用同一 Promise。
 * metrics 记录真实加载次数与正文字节，供 8 KiB 上限核验。
 */
export function createMaterialStore(loader, options = {}) {
  const inflight = new Map();
  const docs = new Map();
  const metrics = {
    loaderCalls: 0,
    fetchCountByKey: {},
    bytesByKey: {},
    totalBytes: 0,
    arrivals: [], // { key, bytes, order }
  };

  function get(key) {
    if (!inflight.has(key)) {
      metrics.loaderCalls += 1;
      metrics.fetchCountByKey[key] = (metrics.fetchCountByKey[key] ?? 0) + 1;
      const promise = Promise.resolve()
        .then(() => loader(key))
        .then((doc) => {
          if (!doc || typeof doc.bytes !== 'number') {
            throw new Error(`material loader returned invalid doc for ${key}`);
          }
          docs.set(key, doc);
          metrics.bytesByKey[key] = doc.bytes;
          metrics.totalBytes += doc.bytes;
          metrics.arrivals.push({ key, bytes: doc.bytes, order: metrics.arrivals.length + 1 });
          options.onArrive?.(key, doc);
          return doc;
        });
      inflight.set(key, promise);
    }
    return inflight.get(key);
  }

  return {
    get,
    async settle() {
      await Promise.all(inflight.values());
    },
    keys() {
      return [...inflight.keys()];
    },
    docs,
    metrics,
  };
}

/**
 * 回放一批告警。
 * @param {Array} alerts 告警数组（三元组 + 可选 symbol）
 * @param {object} opts
 * @param {ReturnType<createMaterialStore>} opts.store
 * @param {(row:object)=>void} [opts.onRow]      每条告警完成路由时回调（此时资料可能未到）
 * @param {(event:object)=>void} [opts.onEvent]  生命周期事件
 * @returns {Promise<{rows:object[], metrics:object}>}
 */
export async function runReplay(alerts, opts = {}) {
  const { store, onRow, onEvent } = opts;
  if (!store || typeof store.get !== 'function') {
    throw new Error('runReplay requires a material store');
  }
  const list = Array.isArray(alerts) ? alerts : [];
  const rows = [];
  const enrichmentJobs = [];

  for (let i = 0; i < list.length; i += 1) {
    const alert = list[i];
    const routed = routeAlert(alert);
    const row = {
      index: i,
      alertId: alert?.id ?? `#${i + 1}`,
      ...routed,
      materialState: routed.status === 'ok' ? 'pending' : 'not-needed',
      symbolInfo: null,
    };
    rows.push(row);
    onRow?.(row);
    onEvent?.({ type: 'row-routed', index: i, row });

    if (routed.status === 'ok') {
      const key = routed.releaseKey;
      const job = store
        .get(key)
        .then((doc) => {
          row.materialState = 'ready';
          row.materialBytes = doc.bytes;
          if (alert?.symbol) {
            const sym = doc.symbols?.get(alert.symbol) ?? null;
            row.symbolInfo = {
              id: alert.symbol,
              label: sym ? sym.label : null,
              found: Boolean(sym),
            };
          }
          onEvent?.({ type: 'material-enriched', index: i, releaseKey: key });
        })
        .catch((err) => {
          row.materialState = 'error';
          row.materialError = err?.message ?? String(err);
          onEvent?.({ type: 'material-error', index: i, releaseKey: key, error: row.materialError });
        });
      enrichmentJobs.push(job);
    }
  }

  await store.settle();
  await Promise.all(enrichmentJobs);
  onEvent?.({ type: 'replay-complete', rowCount: rows.length, metrics: store.metrics });
  return { rows, metrics: store.metrics };
}

/** 从回放行投影出可比较的路由结论（忽略时间/资料状态），用于乱序一致性断言。 */
export function routingProjection(rows) {
  return rows.map((r) => ({
    alertId: r.alertId,
    status: r.status,
    releaseKey: r.releaseKey ?? null,
    column: r.column ?? null,
    segmentId: r.segmentId ?? null,
    verdict: r.verdict ?? null,
    reason: r.reason ?? null,
  }));
}
