// mock-factory.js —— 纯前端模拟“印厂登记服务”
// 真实后端语义全部在 localStorage 内实现，跨窗口共享：
//   * 同一印次标记（runId）的正式印全厂只登记一份，重复请求幂等返回同一回执；
//   * 不同印次标记可使用相同正文（按 bodyHash 内容寻址）；
//   * 回执带版别、有效印章顺序、原提交窗、全局序号；
//   * 独立统计每个请求实际收到的正文字节，便于服务端侧核验“只传一次完整正文”。
//
// 端点：
//   POST trial   试印登记
//   POST formal  正式印登记（幂等）
//   GET  receipts 查询某印次全部回执
//   GET  stats    服务端统计
//   POST reset    清空（仅测试用）

import { Control, NetworkError } from './control.js';
import { BODY_BYTES, hashBody } from './body.js';

const RUNS_KEY = 'stamp:factory:runs';
const STATS_KEY = 'stamp:factory:stats';
const SEQ_KEY = 'stamp:factory:seq';

// 版别：试印 = 1，正式印 = 2（正式印永远高于试印）
export const VERSION = { trial: 1, formal: 2 };

// 有效印章顺序（数组顺序即盖章顺序，不得重排）
export const STAMPS = {
  trial: ['试印校验章', '试印骑缝章'],
  formal: ['受理章', '正式生产章', '出厂核验章'],
};

function readJSON(key, fallback) {
  const raw = localStorage.getItem(key);
  return raw === null ? fallback : JSON.parse(raw);
}

function writeJSON(key, value) {
  localStorage.setItem(key, JSON.stringify(value));
}

function delay(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

// 跨窗口互斥：两个 iframe 可能同时登记，必须串行化写操作
function withLock(task) {
  if (typeof navigator !== 'undefined' && navigator.locks && navigator.locks.request) {
    return navigator.locks.request('stamp:factory:write-lock', async () => task());
  }
  // 理论兜底（现代浏览器均支持 Locks API）
  return Promise.resolve().then(task);
}

function nextSeq() {
  const seq = (readJSON(SEQ_KEY, 0) || 0) + 1;
  writeJSON(SEQ_KEY, seq);
  return seq;
}

function loadRuns() {
  return readJSON(RUNS_KEY, {});
}

function loadStats() {
  return readJSON(STATS_KEY, {
    formalRegistrations: 0,   // 正式印实际登记份数
    formalDuplicateRejects: 0, // 被幂等合并的重复正式印次数
    trialRegistrations: 0,
    bodyBytesByRun: {},       // 服务端实际收到的完整正文字节（按印次）
    requests: [],             // 端点调用流水
  });
}

async function waitIfHeld(endpoint) {
  const deadline = Date.now() + 20000; // 测试安全保护，避免永久挂起
  while (Control.isHeld(endpoint)) {
    if (Date.now() > deadline) throw new Error(`端点 ${endpoint} 滞留超时`);
    await delay(10);
  }
}

async function transport(endpoint, task) {
  // 网络短断：请求直接无法到达印厂
  if (Control.getMode() === 'offline') {
    throw new NetworkError(endpoint);
  }
  // 回执迟到注入：请求在客户端侧挂起，直到控制台放行
  await waitIfHeld(endpoint);
  await delay(Control.getLatency());
  return task();
}

// 核验请求里的正文：完整上传须为 16 KiB 且哈希匹配；引用上传要求印厂已存有该正文
async function verifyPayload(runs, runId, payload) {
  const { bodyHash, body, bodyRef } = payload || {};
  if (!bodyHash) throw new Error('缺少正文哈希');

  const knownHashes = new Set();
  for (const run of Object.values(runs)) {
    for (const r of run.receipts) knownHashes.add(r.bodyHash);
  }

  if (bodyRef) {
    if (!knownHashes.has(bodyHash)) {
      throw new Error('印厂不存在该正文哈希，不能以引用方式提交');
    }
    return { fullUpload: false, receivedBytes: 0 };
  }
  if (typeof body !== 'string') throw new Error('缺少正文内容');
  const actualHash = await hashBody(body);
  if (actualHash !== bodyHash) throw new Error('正文与哈希不匹配');
  if (new TextEncoder().encode(body).length !== BODY_BYTES) {
    throw new Error('正文必须恰好为 16 KiB');
  }
  return { fullUpload: true, receivedBytes: BODY_BYTES };
}

export const MockFactory = {
  async trial(payload) {
    return transport('trial', () =>
      withLock(async () => {
        const runs = loadRuns();
        const stats = loadStats();
        const { runId, windowId } = payload;
        const check = await verifyPayload(runs, runId, payload);

        const receipt = {
          id: `rcp-${nextSeq()}`,
          runId,
          kind: 'trial',
          version: VERSION.trial,
          seq: nextSeq(),
          windowId,
          bodyHash: payload.bodyHash,
          stamps: [...STAMPS.trial],
          duplicate: false,
          createdAt: Date.now(),
        };

        const run = runs[runId] || { receipts: [], formalReceiptId: null };
        run.receipts = [...run.receipts, receipt];
        runs[runId] = run;
        writeJSON(RUNS_KEY, runs);

        stats.trialRegistrations += 1;
        stats.bodyBytesByRun[runId] = (stats.bodyBytesByRun[runId] || 0) + check.receivedBytes;
        stats.requests.push({ endpoint: 'trial', runId, windowId, receivedBytes: check.receivedBytes, at: receipt.createdAt });
        writeJSON(STATS_KEY, stats);
        return receipt;
      }),
    );
  },

  async formal(payload) {
    return transport('formal', () =>
      withLock(async () => {
        const runs = loadRuns();
        const stats = loadStats();
        const { runId, windowId } = payload;
        const run = runs[runId] || { receipts: [], formalReceiptId: null };

        // 幂等：同一印次标记的正式印只登记一份
        if (run.formalReceiptId) {
          const existing = run.receipts.find((r) => r.id === run.formalReceiptId);
          stats.formalDuplicateRejects += 1;
          stats.requests.push({ endpoint: 'formal', runId, windowId, receivedBytes: 0, duplicate: true, at: Date.now() });
          writeJSON(STATS_KEY, stats);
          return { ...existing, duplicate: true };
        }

        const check = await verifyPayload(runs, runId, payload);
        const receipt = {
          id: `rcp-${nextSeq()}`,
          runId,
          kind: 'formal',
          version: VERSION.formal,
          seq: nextSeq(),
          windowId,
          bodyHash: payload.bodyHash,
          stamps: [...STAMPS.formal],
          duplicate: false,
          createdAt: Date.now(),
        };

        run.receipts = [...run.receipts, receipt];
        run.formalReceiptId = receipt.id;
        runs[runId] = run;
        writeJSON(RUNS_KEY, runs);

        stats.formalRegistrations += 1;
        stats.bodyBytesByRun[runId] = (stats.bodyBytesByRun[runId] || 0) + check.receivedBytes;
        stats.requests.push({ endpoint: 'formal', runId, windowId, receivedBytes: check.receivedBytes, at: receipt.createdAt });
        writeJSON(STATS_KEY, stats);
        return receipt;
      }),
    );
  },

  async receipts(runId) {
    return transport('receipts', () =>
      withLock(async () => {
        const runs = loadRuns();
        const run = runs[runId];
        if (!run) return [];
        return [...run.receipts].sort((a, b) => a.seq - b.seq);
      }),
    );
  },

  async stats() {
    return transport('stats', () => withLock(loadStats));
  },

  async reset() {
    return withLock(() => {
      localStorage.removeItem(RUNS_KEY);
      localStorage.removeItem(STATS_KEY);
      localStorage.removeItem(SEQ_KEY);
    });
  },
};
