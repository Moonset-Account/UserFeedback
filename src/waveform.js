/**
 * 合成波形包模拟（纯本地、确定性，不访问网络）。
 *
 * 题面场景：静音带（区间元数据）立即可以画；波形以“包”为单位迟到，
 * 到达顺序/延迟是模拟出来的异步过程。固定种子保证测试与视觉可复现。
 */

/** 确定性 PRNG（mulberry32）。 */
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function hashString(str) {
  let h = 2166136261 >>> 0;
  for (let i = 0; i < str.length; i += 1) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

/**
 * 为一个区间生成一段合成波形样本（-1..1），带包络，看起来像真实音频。
 * 同一种子永远得到同一数组。
 */
export function generateSegmentSamples(interval, trackId, sampleCount = 180) {
  const rand = mulberry32(hashString(`${trackId}:${interval.id}:wave`));
  const samples = new Float32Array(sampleCount);
  const duration = interval.end - interval.start;
  for (let i = 0; i < sampleCount; i += 1) {
    const p = i / (sampleCount - 1);
    // 多频率叠加 + 确定性噪声 + 首尾淡入淡出
    const wave = 0.55 * Math.sin(p * Math.PI * 2 * (2 + duration))
      + 0.3 * Math.sin(p * Math.PI * 2 * 7.3 + hashString(interval.id) % 7)
      + 0.18 * (rand() * 2 - 1);
    const envelope = Math.min(1, p * 8, (1 - p) * 8);
    samples[i] = Math.max(-1, Math.min(1, wave * envelope * 0.8));
  }
  return samples;
}

/**
 * 构造一条轨道的波形包描述。每个区间对应一个迟到的包；
 * 延迟错开，且轨 A 的第一个包故意最晚（复现“A 轨迟到波形”的叙事）。
 */
export function buildWaveformPackets(track, options = {}) {
  const baseDelay = options.baseDelay ?? 140;
  const packetGap = options.packetGap ?? 220;
  const trackOrder = options.trackOrder ?? { A: 0, B: 1 };
  const trackOffset = (trackOrder[track.id] ?? 0) * 120;
  return track.intervals.map((interval, index) => ({
    trackId: track.id,
    intervalId: interval.id,
    name: interval.name,
    start: interval.start,
    end: interval.end,
    delayMs: baseDelay + trackOffset + index * packetGap + (track.id === 'A' ? 160 : 0),
    samples: generateSegmentSamples(interval, track.id),
  }));
}

/**
 * 波形包运输器：按 delayMs 逐个触发 onPacket，全部到齐后 onSettled。
 * 返回 cancel()。所有定时器都是本地 setTimeout，不涉及网络。
 */
export function schedulePackets(packets, handlers = {}, timers = {}) {
  const setTimeoutFn = timers.setTimeout ?? globalThis.setTimeout.bind(globalThis);
  const clearTimeoutFn = timers.clearTimeout ?? globalThis.clearTimeout.bind(globalThis);
  const timersIds = [];
  let cancelled = false;
  let arrived = 0;

  packets.forEach((packet) => {
    const id = setTimeoutFn(() => {
      if (cancelled) return;
      arrived += 1;
      handlers.onPacket?.(packet, arrived, packets.length);
      if (arrived === packets.length) handlers.onSettled?.(packets);
    }, packet.delayMs);
    timersIds.push(id);
  });

  return {
    cancel() {
      cancelled = true;
      timersIds.forEach((id) => clearTimeoutFn(id));
    },
    get cancelled() { return cancelled; },
  };
}
