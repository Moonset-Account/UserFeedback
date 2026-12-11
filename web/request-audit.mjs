// 公开端请求审计：证明普通预览流程对“私有来源资料”的响应数为零。
// 三层观测：包装 fetch / XMLHttpRequest / Worker 构造器；结束时再扫
// PerformanceResourceTiming。只记录 URL 与判定，不读取任何响应正文。

export const PRIVATE_URL_PATTERN = /(^|\/)internal\/|\/maps?\/|build-[ab]\.map|drafts?\/|\.map(?:$|[?#])|source-?map|private-source/i;

export function isPrivateSourceUrl(url) {
  if (!url) return false;
  return PRIVATE_URL_PATTERN.test(String(url));
}

export function createRequestAudit() {
  const seen = new Set();
  const requests = [];
  const privateHits = [];

  function record(rawUrl, kind) {
    let url = String(rawUrl ?? '');
    try {
      // 相对 URL 补成绝对地址便于展示；判定仍按路径片段。
      url = new URL(url, globalThis.location?.href ?? 'http://localhost/').href;
    } catch {
      /* 保留原始字符串 */
    }
    const key = `${kind}:${url}`;
    if (seen.has(key)) return;
    seen.add(key);
    const hit = isPrivateSourceUrl(url);
    const entry = { url, kind, at: Date.now(), private: hit };
    requests.push(entry);
    if (hit) privateHits.push(entry);
    return entry;
  }

  function install(global) {
    const g = global ?? globalThis;
    if (!g || g.__thumbAuditInstalled) return;
    g.__thumbAuditInstalled = true;

    if (typeof g.fetch === 'function') {
      const origFetch = g.fetch.bind(g);
      g.fetch = function auditedFetch(input, init) {
        const url = typeof input === 'string' ? input : input?.url;
        record(url, 'fetch');
        return origFetch(input, init);
      };
    }

    if (typeof g.XMLHttpRequest === 'function') {
      const OrigXHR = g.XMLHttpRequest;
      function AuditedXHR() {
        const xhr = new OrigXHR();
        const origOpen = xhr.open;
        xhr.open = function auditedOpen(method, url, ...rest) {
          record(url, 'xhr');
          return origOpen.call(xhr, method, url, ...rest);
        };
        return xhr;
      }
      AuditedXHR.prototype = OrigXHR.prototype;
      g.XMLHttpRequest = AuditedXHR;
    }

    if (typeof g.Worker === 'function') {
      const OrigWorker = g.Worker;
      function AuditedWorker(url, options) {
        record(url, 'worker');
        return new OrigWorker(url, options);
      }
      AuditedWorker.prototype = OrigWorker.prototype;
      g.Worker = AuditedWorker;
    }
  }

  function snapshotResourceTiming() {
    const resources = [];
    try {
      const entries = globalThis.performance?.getEntriesByType?.('resource') ?? [];
      for (const e of entries) {
        const hit = isPrivateSourceUrl(e.name);
        resources.push({ url: e.name, kind: 'resource-timing', private: hit, initiatorType: e.initiatorType });
        if (hit && !privateHits.some((h) => h.url === e.name)) {
          privateHits.push({ url: e.name, kind: 'resource-timing', at: Date.now(), private: true });
        }
      }
    } catch {
      /* 某些受限环境无 performance */
    }
    return resources;
  }

  return { install, record, snapshotResourceTiming, requests, privateHits, isPrivateSourceUrl };
}
