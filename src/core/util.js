// 深拷贝（持久化记录均为 JSON 安全数据），模拟 IndexedDB 结构化克隆的隔离语义，
// 防止调用方拿到缓存对象后直接改写内部记录。
export function clone(value) {
  return value === undefined ? value : JSON.parse(JSON.stringify(value));
}

export function percentile(sortedValues, p) {
  if (sortedValues.length === 0) return 0;
  const idx = Math.min(
    sortedValues.length - 1,
    Math.max(0, Math.ceil((p / 100) * sortedValues.length) - 1)
  );
  return sortedValues[idx];
}

export function summarizeTimings(timings) {
  const sorted = timings.slice().sort((a, b) => a - b);
  return {
    count: sorted.length,
    min: sorted[0] || 0,
    p50: percentile(sorted, 50),
    p95: percentile(sorted, 95),
    max: sorted[sorted.length - 1] || 0,
  };
}
