// scenarios.js
// 全部输入均为本地合成：确定性 PRNG（mulberry32）保证每次运行结果可复现，
// 不读取任何外部数据或凭据。

// 确定性伪随机数生成器（同一 seed 产生同一序列）
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function rng() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function clamp(v, min, max) {
  return Math.min(max, Math.max(min, v));
}

/**
 * 生成一轮高度变更。
 * @param {object} p
 * @param {() => number} p.rng
 * @param {number} p.count 段落总数
 * @param {number} p.anchorId 锚点编号
 * @param {number} p.changeCount 变更段数
 * @param {'above'|'below'|'mixed'} p.area 变更区域
 * @param {number} [p.deltaMin=14] 高度变化下限（绝对值，px）
 * @param {number} [p.deltaMax=70] 高度变化上限（绝对值，px）
 * @param {boolean} [p.fractional=false] 是否产生亚像素高度
 * @param {Map<number, number>} [p.currentHeights] 当前实测高度，避免目标与现状相同
 */
export function generateChanges(p) {
  const {
    rng,
    count,
    anchorId,
    changeCount,
    area,
    deltaMin = 14,
    deltaMax = 70,
    fractional = false,
    currentHeights = null,
  } = p;

  let pool;
  if (area === 'above') {
    pool = range(1, anchorId - 1);
  } else if (area === 'below') {
    pool = range(anchorId + 1, count);
  } else {
    pool = [...range(1, anchorId - 1), ...range(anchorId + 1, count)];
  }

  const picked = sample(pool, changeCount, rng);
  return picked.map((pid) => {
    const base = currentHeights?.get(pid) ?? (90 + rng() * 120);
    const magnitude = deltaMin + rng() * (deltaMax - deltaMin);
    const sign = rng() < 0.5 ? -1 : 1;
    let target = base + sign * magnitude;
    if (fractional) target += rng() * 0.9; // 亚像素分量
    target = clamp(target, 24, 900);
    return { pid, newHeight: round2(target) };
  }).sort((a, b) => a.pid - b.pid);
}

/** 构造一组「目标高度等于当前高度」的空操作变更（边界：零增量） */
export function generateNoopChanges(rng, currentHeights, pids) {
  return sample(Array.from(pids), pids.length, rng).map((pid) => ({
    pid,
    newHeight: round2(currentHeights.get(pid)),
  }));
}

/** 读取当前所有段落实测高度（测量轮之外使用） */
export function snapshotHeights(list) {
  const map = new Map();
  for (const [pid, el] of list.els) {
    map.set(pid, el.getBoundingClientRect().height);
  }
  return map;
}

function range(from, to) {
  const out = [];
  for (let i = from; i <= to; i += 1) out.push(i);
  return out;
}

function sample(pool, n, rng) {
  const arr = pool.slice();
  const take = Math.min(n, arr.length);
  for (let i = 0; i < take; i += 1) {
    const j = i + Math.floor(rng() * (arr.length - i));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr.slice(0, take);
}

function round2(v) {
  return Math.round(v * 100) / 100;
}
