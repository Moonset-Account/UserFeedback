/**
 * 浏览器 HTTP 适配器（供 src/web/app.mjs 使用）。
 *
 * 安全/最小化约定：
 *  - credentials: 'omit'，不携带任何 Cookie/凭据；
 *  - 超时与响应体上限，避免异常资源拖垮预检；
 *  - 引擎在调用适配器之前已做来源白名单校验，适配器只会收到 localhost 合成目标。
 */

/**
 * @param {object} [opts]
 * @param {number} [opts.timeoutMs]
 * @param {number} [opts.maxBodyBytes]
 */
export function createBrowserHttpAdapter(opts = {}) {
  const timeoutMs = opts.timeoutMs ?? 8000;
  const maxBodyBytes = opts.maxBodyBytes ?? 1024 * 1024;
  return {
    name: 'browser-fetch',
    async get(url) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      const started = Date.now();
      try {
        const res = await fetch(url, {
          method: 'GET',
          credentials: 'omit',
          redirect: 'follow',
          cache: 'no-store',
          signal: controller.signal,
        });
        const raw = await res.text();
        const text = raw.length > maxBodyBytes ? raw.slice(0, maxBodyBytes) : raw;
        return {
          url,
          status: res.status,
          ok: res.ok,
          contentType: res.headers.get('content-type') || '',
          bytes: new TextEncoder().encode(raw).length,
          text,
          truncated: raw.length > maxBodyBytes,
          ms: Date.now() - started,
        };
      } finally {
        clearTimeout(timer);
      }
    },
  };
}
