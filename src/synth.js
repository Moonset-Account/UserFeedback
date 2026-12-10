// 确定性合成波形：仅用于本地演示与测试，不含任何真实音频或外部数据。
// 概览块：4096 帧 / 512 字节正文（左右各 256 字节，16 帧/字节）。
// 精细块：1024 帧 / 2048 字节正文（左右各 1024 字节，1 帧/字节）。

import { RESOLUTIONS, blockInterval, keyFor } from './core.js';

function mulberry32(seed) {
  let t = seed >>> 0;
  return function next() {
    t = (t + 0x6d2b79f5) >>> 0;
    let x = t;
    x = Math.imul(x ^ (x >>> 15), x | 1);
    x ^= x + Math.imul(x ^ (x >>> 7), x | 61);
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  };
}

export function baseAmplitude(resolution, index) {
  // 精细块 3/4/5 的左右读数因此各不相同；概览块同样保持可区分。
  return resolution === 'coarse' ? 0.34 + 0.08 * index : 0.38 + 0.12 * index;
}

export function createBlockBody(resolution, index) {
  const spec = RESOLUTIONS[resolution];
  const body = new Uint8Array(spec.bodyBytes);
  const half = spec.channelBytes;
  const base = baseAmplitude(resolution, index);
  const rand = mulberry32(0x9e3779b9 ^ ((index + 1) * 0x85ebca6b));
  for (let ch = 0; ch < 2; ch += 1) {
    const gain = ch === 0 ? base : base * 0.8;
    const cycles = 2 + ((index * 3 + 1) % 5);
    const phase = 0.6 * index + 1.1 * ch + rand() * 0.2;
    for (let j = 0; j < half; j += 1) {
      const v = Math.sin((2 * Math.PI * cycles * (j + 0.5)) / half + phase);
      const value = Math.round(127.5 + gain * 127.5 * v);
      body[ch * half + j] = Math.max(0, Math.min(255, value));
    }
  }
  return body;
}

export function channelPeak(body, channel, channelBytes) {
  let peak = 0;
  const offset = channel * channelBytes;
  for (let j = 0; j < channelBytes; j += 1) {
    const delta = Math.abs(body[offset + j] - 128);
    if (delta > peak) peak = delta;
  }
  return Math.round((peak / 127) * 100) / 100;
}

export function synthBlock(resolution, index) {
  const spec = RESOLUTIONS[resolution];
  const body = createBlockBody(resolution, index);
  return {
    key: keyFor(resolution, index),
    resolution,
    index,
    interval: blockInterval(index, spec.blockFrames),
    body,
    bytes: body.length,
    left: channelPeak(body, 0, spec.channelBytes),
    right: channelPeak(body, 1, spec.channelBytes),
  };
}

// 即时数据源：测试用，无网络延迟。
export function makeInstantLoader() {
  return (resolution, index) => Promise.resolve(synthBlock(resolution, index));
}

// 模拟慢速网络：概览响应明显晚于精细响应，便于观察“迟到的概览”。
export function makeNetworkLoader(config) {
  return (resolution, index) =>
    new Promise((resolve) => {
      const block = synthBlock(resolution, index);
      const delay =
        config.mode === 'slow'
          ? resolution === 'coarse'
            ? config.coarseMs
            : config.fineMs
          : config.fastMs;
      setTimeout(() => resolve(block), delay);
    });
}

// 手动数据源：测试自行决定响应到达顺序。
export function makeManualLoader() {
  const waiting = [];
  const loader = (resolution, index) =>
    new Promise((resolve, reject) => {
      waiting.push({ resolution, index, resolve, reject });
    });
  const flush = async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  };
  const keysNow = () => waiting.map((w) => keyFor(w.resolution, w.index));

  return {
    loader,
    waiting,
    pendingCount: () => waiting.length,
    pendingKeys: keysNow,
    async resolveKey(key) {
      await flush(); // 让状态机先把请求交到数据源手上
      const at = keysNow().indexOf(key);
      if (at < 0) throw new Error(`没有待处理的请求：${key}（当前 ${keysNow().join(',') || '空'}）`);
      const [item] = waiting.splice(at, 1);
      item.resolve(synthBlock(item.resolution, item.index));
      await flush();
    },
    async flushAll() {
      await flush(); // 同上：先让在途请求落到 waiting
      while (waiting.length) {
        const item = waiting.shift();
        item.resolve(synthBlock(item.resolution, item.index));
      }
      await flush();
    },
  };
}
