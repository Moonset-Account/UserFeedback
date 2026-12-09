/**
 * 数据传输层。
 *
 * 两种等价运行模式：
 *  - api：由 server/mock_server.py 提供 /api/v1/... 独立地址，带合成延迟、
 *    450ms 汇合窗口相关行为与请求台账（用于端到端性能/竞态核验）；
 *  - static：任何静态 HTTP 服务器（python3 -m http.server 等）直接提供
 *    data/**.json 独立文件地址，语义完全一致，只是没有人为延迟。
 *
 * 两种模式返回同一套响应信封：{ ok, content, plateId, plateName, revision, ... }。
 */

import { apiAddresses, staticAddresses } from './selection.js';

export class TransportError extends Error {
  constructor(message, { status, url, cause } = {}) {
    super(message);
    this.name = 'TransportError';
    this.status = status;
    this.url = url;
    if (cause) this.cause = cause;
  }
}

export class JsonTransport {
  /**
   * @param {object} options
   * @param {'api'|'static'} options.mode
   * @param {(url:string, init?:object)=>Promise<Response>} [options.fetchImpl]
   * @param {string|null} [options.fault] 合成故障场景（仅 api 模式附加 query）
   * @param {number} [options.detectTimeoutMs]
   */
  constructor({ mode, fetchImpl = globalThis.fetch?.bind(globalThis), fault = null, detectTimeoutMs = 1200 } = {}) {
    if (mode !== 'api' && mode !== 'static') throw new Error(`未知传输模式: ${mode}`);
    this.mode = mode;
    this.fetchImpl = fetchImpl;
    this.fault = fault;
    this.detectTimeoutMs = detectTimeoutMs;
    this.addressesFor = mode === 'api' ? apiAddresses : staticAddresses;
  }

  addresses(plateId) {
    return this.addressesFor(plateId);
  }

  async getJson(address, { signal } = {}) {
    const url = new URL(address, globalThis.location?.origin ?? 'http://127.0.0.1');
    if (this.mode === 'api' && this.fault) {
      url.searchParams.set('fault', this.fault);
    }
    let response;
    try {
      response = await this.fetchImpl(url.pathname + url.search, {
        method: 'GET',
        headers: { Accept: 'application/json' },
        cache: 'no-store',
        signal,
      });
    } catch (error) {
      if (error?.name === 'AbortError') throw error;
      throw new TransportError(`请求失败: ${address}`, { url: address, cause: error });
    }
    if (!response.ok) {
      throw new TransportError(`HTTP ${response.status} for ${address}`, { status: response.status, url: address });
    }
    let envelope;
    try {
      envelope = await response.json();
    } catch (error) {
      throw new TransportError(`响应不是合法 JSON: ${address}`, { url: address, cause: error });
    }
    if (!envelope || envelope.ok !== true) {
      throw new TransportError(`响应信封缺少 ok=true: ${address}`, { url: address });
    }
    return envelope;
  }

  async getCatalog({ signal } = {}) {
    const address = this.mode === 'api' ? '/api/v1/catalog' : 'data/catalog.json';
    return this.getJson(address, { signal });
  }
}

/**
 * 探测同源 API 是否可用：可用则走带延迟与台账的 mock 服务；
 * 否则回退到纯静态 JSON，保证「本地 HTTP 静态服务打开入口」始终可用。
 */
export async function detectTransport(options = {}) {
  const fetchImpl = options.fetchImpl ?? globalThis.fetch?.bind(globalThis);
  const timeoutMs = options.timeoutMs ?? 1200;
  const fault = options.fault ?? null;
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    const response = await fetchImpl('/api/v1/health', {
      method: 'GET',
      headers: { Accept: 'application/json' },
      cache: 'no-store',
      signal: controller.signal,
    });
    clearTimeout(timer);
    if (response.ok) {
      const health = await response.json().catch(() => null);
      if (health?.service === 'plate-atlas-mock') {
        return new JsonTransport({ mode: 'api', fetchImpl, fault });
      }
    }
  } catch {
    // 静态服务器下 /api/v1/health 为 404 或连接失败 —— 预期内的回退路径。
  }
  return new JsonTransport({ mode: 'static', fetchImpl, fault: null });
}
