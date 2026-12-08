/**
 * 本地模拟后端（合成数据，仅 localhost 页面内使用，不发起任何真实网络请求）。
 *
 * 模拟语义：
 *  - 普通读通道只有 normalSlots（4）个槽位；
 *  - 一旦调用方让在途请求超过槽位，就视为“占用紧急读通道”，计入 emergencyUses；
 *  - 响应时长按 latencies 表“重放”，支持不等长响应（长/短分面混合）。
 */

/** 生成 32 个分面的不等长延迟重放表（确定性，含两个明显的慢分面）。 */
export function defaultLatencyReplay(facetCount = 32) {
  const latencies = new Array(facetCount);
  for (let i = 0; i < facetCount; i += 1) {
    // 确定性伪随机：20~140ms 的短响应
    latencies[i] = 20 + ((i * 73 + 41) % 120);
  }
  // 两个慢分面：用于验证“长响应未结束时后续短分面已开始”
  if (facetCount > 5) latencies[5] = 1600;
  if (facetCount > 21) latencies[21] = 1000;
  return latencies;
}

/** 确定性的合成计数：同一 (facetId, filterKey) 永远得到同一计数。 */
export function syntheticCount(facetId, filterKey) {
  let h = 2166136261;
  const s = `${filterKey}#${facetId}`;
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) % 5000;
}

/**
 * @param {object} opts
 * @param {number[]} opts.latencies 每个分面的响应时长（ms），按下标取模复用。
 * @param {number} [opts.normalSlots] 普通读通道槽位数，默认 4。
 */
export function createMockBackend({ latencies, normalSlots = 4 }) {
  let inFlight = 0;
  let peak = 0;
  let emergencyUses = 0;
  const events = [];
  let clock = 0;
  const now = () => {
    // 单调逻辑时钟，避免测试/页面依赖墙钟精度
    clock += 1;
    return clock;
  };

  return {
    /**
     * 模拟一次分面计数查询。
     * @returns {Promise<number>} 合成计数
     */
    fetchCount(facetId, filterKey) {
      const latency = latencies[facetId % latencies.length];
      inFlight += 1;
      if (inFlight > peak) peak = inFlight;
      if (inFlight > normalSlots) emergencyUses += 1; // 超过并发额度 -> 占用紧急读通道
      events.push({ type: 'start', facetId, at: now(), inFlight });
      return new Promise((resolve) => {
        setTimeout(() => {
          inFlight -= 1;
          events.push({ type: 'end', facetId, at: now(), inFlight });
          resolve(syntheticCount(facetId, filterKey));
        }, latency);
      });
    },
    stats() {
      return { inFlight, peak, emergencyUses };
    },
    events,
  };
}
