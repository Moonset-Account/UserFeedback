/**
 * Node HTTP 适配器（供 tests/run.mjs 与 scripts/verify.mjs 使用，仅依赖内置模块）。
 * 与浏览器适配器实现同一 get(url) 接口；requests 记录实际请求，供外部目标断言。
 */
import http from 'node:http';
import https from 'node:https';

/**
 * @param {object} [opts]
 * @param {number} [opts.timeoutMs]
 * @param {number} [opts.maxBodyBytes]
 */
export function createNodeHttpAdapter(opts = {}) {
  const timeoutMs = opts.timeoutMs ?? 8000;
  const maxBodyBytes = opts.maxBodyBytes ?? 2 * 1024 * 1024;
  return {
    name: 'node-http',
    /** @type {string[]} */
    requests: [],
    async get(url) {
      this.requests.push(url);
      const u = new URL(url);
      const lib = u.protocol === 'https:' ? https : http;
      const started = Date.now();
      return await new Promise((resolve, reject) => {
        const req = lib.request(
          {
            method: 'GET',
            protocol: u.protocol,
            hostname: u.hostname,
            port: u.port || (u.protocol === 'https:' ? 443 : 80),
            path: `${u.pathname}${u.search}`,
            headers: { Accept: '*/*', 'User-Agent': 'release-precheck/1.0 (synthetic-local)' },
          },
          (res) => {
            const chunks = [];
            let size = 0;
            let truncated = false;
            res.on('data', (chunk) => {
              size += chunk.length;
              if (size <= maxBodyBytes) chunks.push(chunk);
              else truncated = true;
            });
            res.on('end', () => {
              const buf = Buffer.concat(chunks);
              resolve({
                url,
                status: res.statusCode || 0,
                ok: (res.statusCode || 0) >= 200 && (res.statusCode || 0) < 300,
                contentType: res.headers['content-type'] || '',
                bytes: size,
                text: buf.toString('utf8'),
                truncated,
                ms: Date.now() - started,
              });
            });
          },
        );
        req.on('error', reject);
        req.setTimeout(timeoutMs, () => {
          req.destroy(new Error(`请求超时 ${timeoutMs}ms: ${url}`));
        });
        req.end();
      });
    },
  };
}
