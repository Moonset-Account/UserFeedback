/**
 * 图源（tile source）抽象。
 *
 * - InMemoryTileSource：合成图源，用与静态文件完全相同的 makeTileBytes 产出 64 字节，
 *   带调用次数/字节计数与可选延迟，供 Node 与浏览器单测使用。
 * - HttpTileSource：通过 localhost 静态服务真实 HTTP 取回 /tiles/.../*.bin，
 *   按 Response 实际 body 字节计数，供浏览器端到端核验。
 *
 * 计数口径：“从图源取回的数据”只统计 source.fetchTile 实际返回的字节数；
 * 缓存命中不会调用图源，因此不会计入。
 */

import { makeTileBytes, tileKey, tileRelativePath } from './tiles.js';

export class InMemoryTileSource {
  constructor({ delayMs = 0 } = {}) {
    this.delayMs = delayMs;
    this.stats = { fetchCalls: 0, bytesServed: 0, requests: [] };
  }

  async fetchTile(coord, version) {
    this.stats.fetchCalls += 1;
    const bytes = makeTileBytes(coord.x, coord.y, version);
    this.stats.bytesServed += bytes.byteLength;
    this.stats.requests.push({ key: tileKey(coord, version), bytes: bytes.byteLength });
    if (this.delayMs > 0) {
      await new Promise((resolve) => setTimeout(resolve, this.delayMs));
    }
    return bytes;
  }
}

export class HttpTileSource {
  /**
   * @param {object} options
   * @param {string} options.baseUrl 例如 http://127.0.0.1:8123 ；空串表示同源根路径
   * @param {typeof fetch} [options.fetchImpl] 可注入 fetch（Node 测试用）
   */
  constructor({ baseUrl = '', fetchImpl } = {}) {
    this.baseUrl = baseUrl.replace(/\/+$/, '');
    this.fetchImpl = fetchImpl || (globalThis.fetch ? globalThis.fetch.bind(globalThis) : null);
    if (!this.fetchImpl) {
      throw new Error('当前环境没有可用的 fetch 实现，请注入 fetchImpl');
    }
    this.stats = { fetchCalls: 0, bytesServed: 0, requests: [] };
  }

  urlFor(coord, version) {
    return `${this.baseUrl}/${tileRelativePath(coord, version)}`;
  }

  async fetchTile(coord, version) {
    const url = this.urlFor(coord, version);
    const response = await this.fetchImpl(url, { cache: 'no-store' });
    if (!response || !response.ok) {
      const status = response ? response.status : 'no-response';
      throw new Error(`图源返回错误 ${status}：${url}`);
    }
    const buffer = await response.arrayBuffer();
    const bytes = new Uint8Array(buffer);
    this.stats.fetchCalls += 1;
    this.stats.bytesServed += bytes.byteLength;
    this.stats.requests.push({ url, status: response.status, bytes: bytes.byteLength });
    return bytes;
  }
}
