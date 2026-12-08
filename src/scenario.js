// 合成回放场景生成器（纯本地、确定性数据，不访问网络）。
//
// 题面 32 次回放：第 1..16 次属于旧一代 G1（序号 1..16），
// 第 17 次起设备重新编号为 G2，序号重新从 1 开始（1..16）。
//
// 两种传输策略：
//   incremental —— 正确做法：每个更新只携带“刚出现的那一条读数”（16 字节）。
//   snapshot    —— 题面复现的旧做法：每个更新把当前代截至该点的完整前缀重发一遍。
//                  32 次半程换号时总量恰为 4352 字节。

import { READING_SIZE, encodeReading, concatBytes } from './codec.js';

export const PRESET_32 = {
  key: 'preset-32',
  name: '题面回放 · 32 次更新（16 + 16 半程换号）',
  updates: 32,
  renumberAt: 16,
  oldGen: 1,
  newGen: 2,
};

export const PRESET_45 = {
  key: 'preset-45',
  name: '扩展性回放 · 45 次更新（22 + 23 半程换号）',
  updates: 45,
  renumberAt: 22, // floor(45/2)：旧代 22 条，新代 23 条
  oldGen: 1,
  newGen: 2,
};

export const PRESETS = [PRESET_32, PRESET_45];

/** 确定性合成测量值（正弦基线 + 代际偏移 + 序号斜坡），同一参数永远同一结果。 */
function syntheticValue(index, gen, seq) {
  const base = 20 + 4.5 * Math.sin(index / 2.7);
  const generationOffset = gen === 2 ? 3.0 : 0;
  return Number((base + generationOffset + 0.08 * seq).toFixed(3));
}

/**
 * 生成一个回放场景。
 * @returns {{
 *   key:string, name:string, updates:Array, renumberAt:number,
 *   oldGen:number, newGen:number, generations:Array<{gen:number,count:number,startIndex:number,endIndex:number}>
 * }}
 */
export function generateScenario(options = {}) {
  const updates = Math.max(1, Math.floor(Number(options.updates) || 32));
  const renumberAt = options.renumberAt != null
    ? Math.max(0, Math.min(updates, Math.floor(Number(options.renumberAt))))
    : Math.floor(updates / 2);
  const oldGen = Number(options.oldGen) || 1;
  const newGen = Number(options.newGen) || oldGen + 1;
  const name = options.name || `自定义 · ${updates} 次更新（${renumberAt} + ${updates - renumberAt} 换号）`;

  const list = [];
  const genInfo = new Map();

  for (let i = 1; i <= updates; i += 1) {
    const isNewGeneration = i > renumberAt;
    const gen = isNewGeneration ? newGen : oldGen;
    const seq = isNewGeneration ? i - renumberAt : i;
    const tick = i * 1000; // 合成单调刻度
    const value = syntheticValue(i, gen, seq);
    const record = encodeReading({ gen, seq, tick, value });

    const update = {
      index: i,
      gen,
      seq,
      tick,
      value,
      generationChanged: i === renumberAt + 1 && renumberAt > 0,
      record,                 // 本条新读数的 16 字节编码
      frame: record,          // 增量帧：更新载荷只有这一条读数
      size: READING_SIZE,
    };
    list.push(update);

    if (!genInfo.has(gen)) {
      genInfo.set(gen, { gen, count: 0, startIndex: i, endIndex: i });
    }
    const info = genInfo.get(gen);
    info.count += 1;
    info.endIndex = i;
  }

  return {
    key: options.key || `custom-${updates}-${renumberAt}`,
    name,
    updates: list,
    renumberAt,
    oldGen,
    newGen,
    generations: Array.from(genInfo.values()),
  };
}

/** 正确的增量帧序列：每帧仅含当次新读数。 */
export function buildIncrementalFrames(scenario) {
  return scenario.updates.map((u) => ({
    updateIndex: u.index,
    gen: u.gen,
    seq: u.seq,
    frame: u.frame,
    size: u.size,
    recordCount: 1,
    strategy: 'incremental',
  }));
}

/**
 * 旧版全序列快照帧序列（仅用于复现题面 4352 与对比核验，不进入正确接收路径）：
 * 每个更新把“当前代从序号 1 到当前序号”的全部记录重新编码发送。
 */
export function buildSnapshotFrames(scenario) {
  const accumulators = new Map(); // gen -> Uint8Array[]
  return scenario.updates.map((u) => {
    if (!accumulators.has(u.gen)) accumulators.set(u.gen, []);
    const acc = accumulators.get(u.gen);
    acc.push(u.record);
    const frame = concatBytes(acc); // 拷贝，避免与场景记录共享缓冲
    return {
      updateIndex: u.index,
      gen: u.gen,
      seq: u.seq,
      frame,
      size: frame.length,
      recordCount: acc.length,
      strategy: 'snapshot',
    };
  });
}

/** 计算两种策略在每个更新点之后的累计字节曲线（供图表与测试）。 */
export function buildByteCurves(scenario) {
  const inc = buildIncrementalFrames(scenario);
  const snap = buildSnapshotFrames(scenario);
  let incBytes = 0;
  let snapBytes = 0;
  return scenario.updates.map((u, i) => {
    incBytes += inc[i].size;
    snapBytes += snap[i].size;
    return {
      update: u.index,
      gen: u.gen,
      seq: u.seq,
      renumberAt: scenario.renumberAt,
      incrementalDelta: inc[i].size,
      snapshotDelta: snap[i].size,
      incrementalBytes: incBytes,
      snapshotBytes: snapBytes,
      snapshotRecordCount: snap[i].recordCount,
    };
  });
}

/** 理论快照总量（读数条数口径 × 16），便于测试与文档对照。 */
export function expectedSnapshotBytes(renumberAt, totalUpdates) {
  const oldCount = renumberAt;
  const newCount = totalUpdates - renumberAt;
  const oldRecords = (oldCount * (oldCount + 1)) / 2;
  const newRecords = (newCount * (newCount + 1)) / 2;
  return (oldRecords + newRecords) * READING_SIZE;
}
