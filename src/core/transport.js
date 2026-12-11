// 传输层：真实 fetch、确定性延迟包装、网络记录包装、脚本化测试传输。

import { INTERNAL_MARKERS, INTERNAL_URL_PATTERN, delayMsForUrl } from './config.js';

export function bodyHasInternalMarker(text) {
  const body = String(text ?? '');
  return INTERNAL_MARKERS.some((marker) => body.includes(marker));
}

export function isInternalUrl(url) {
  return INTERNAL_URL_PATTERN.test(String(url));
}

// 真实 HTTP 传输（浏览器与 Node 24 均有全局 fetch）。
export function createHttpTransport({ fetchImpl = globalThis.fetch } = {}) {
  return {
    async getJson(url, options = {}) {
      const response = await fetchImpl(url, {
        method: 'GET',
        headers: { Accept: 'application/json' },
        signal: options.signal
      });
      const text = await response.text();
      if (!response.ok) {
        const error = new Error(`HTTP ${response.status}：${url}`);
        error.status = response.status;
        error.url = url;
        throw error;
      }
      let data;
      try {
        data = JSON.parse(text);
      } catch (cause) {
        const error = new Error(`响应不是合法 JSON：${url}（${cause.message}）`);
        error.cause = cause;
        throw error;
      }
      return { url, status: response.status, text, data };
    }
  };
}

const defaultSleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// 在“响应兑现”前加入确定性延迟，用来复现乱序回执；底层请求照常立即发出。
export function createLatencyTransport(base, { speed = 1, sleep = defaultSleep, delayFn = delayMsForUrl } = {}) {
  return {
    async getJson(url, options = {}) {
      const result = await base.getJson(url, options);
      const delayMs = delayFn(url, speed);
      if (delayMs > 0) {
        await sleep(delayMs);
      }
      return { ...result, simulatedDelayMs: delayMs };
    }
  };
}

// 网络记录存储：UI 与测试共用同一份条目，便于核验“内审请求数为零 / 注解副本命中为零”。
export function createNetworkLog() {
  return {
    entries: [],
    listeners: new Set(),
    nextId: 1,
    subscribe(fn) {
      this.listeners.add(fn);
      return () => this.listeners.delete(fn);
    },
    emit() {
      for (const fn of this.listeners) fn(this.entries);
    },
    clear() {
      this.entries = [];
      this.nextId = 1;
      this.emit();
    },
    counts() {
      return {
        total: this.entries.length,
        internalRequests: this.entries.filter((e) => e.internalUrl).length,
        markerHits: this.entries.filter((e) => e.markerHit).length,
        bytes: this.entries.reduce((sum, e) => sum + (Number(e.bytes) || 0), 0)
      };
    }
  };
}

export function createRecordingTransport(base, netLog) {
  return {
    async getJson(url, options = {}) {
      const entry = {
        id: netLog.nextId += 1,
        url: String(url),
        startedAt: Date.now(),
        status: null,
        bytes: 0,
        simulatedDelayMs: 0,
        internalUrl: isInternalUrl(url),
        markerHit: false,
        error: null
      };
      netLog.entries.push(entry);
      netLog.emit();
      try {
        const result = await base.getJson(url, options);
        entry.status = result.status;
        entry.bytes = new TextEncoder().encode(result.text).length;
        entry.simulatedDelayMs = result.simulatedDelayMs ?? 0;
        entry.markerHit = bodyHasInternalMarker(result.text);
        return result;
      } catch (error) {
        entry.error = error.message;
        throw error;
      } finally {
        entry.finishedAt = Date.now();
        netLog.emit();
      }
    }
  };
}

// 测试用脚本化传输：routes 为 Map<url, () => Promise<{status,text,data}>> 或静态结果。
// 测试可返回受控 deferred，精确安排旧/新名单回执顺序。
export function createScriptedTransport(routes) {
  return {
    async getJson(url) {
      const handler = routes.get(url);
      if (!handler) {
        const error = new Error(`scripted transport 未登记 URL：${url}`);
        error.status = 404;
        throw error;
      }
      const result = typeof handler === 'function' ? await handler(url) : await handler;
      return { url, status: result.status ?? 200, text: result.text ?? JSON.stringify(result.data), data: result.data };
    }
  };
}

export function jsonResponse(data, status = 200) {
  const text = JSON.stringify(data);
  return { status, text, data };
}

// 简单可控 deferred（测试编排回执顺序用）。
export function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}
