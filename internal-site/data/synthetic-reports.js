// 合成采样报告（确定性、可复现，全部为本地虚构数据，不来自任何真实采集）。
//
// 设计要点：
// - 所有时间戳都落在忙区 [10ms, 30ms)，即 10ms 格 1 与格 2；
// - 晚刊 624 条点采样（题面 sampleCount），晨刊 622 条（题面 sampleCount），
//   各自包含重复采样，用于验证重放/去重；
// - 晨刊被拆成多个小批次并可乱序摄入，用于验证“拆得更细/乱序到达”时
//   公开导出字节仍完全一致；
// - 另外提供区间（interval）形态报告，验证整段上报与点采样上报等价。

export const EVENING_POINT = Object.freeze({ line: 1, column: 19 });
export const MORNING_POINT = Object.freeze({ line: 1, column: 20 });

/**
 * 确定性伪随机：0..1，固定种子，保证每次运行数据完全一致。
 */
function mulberry32(seed) {
  let a = seed >>> 0;
  return function rand() {
    a |= 0;
    a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * 生成 n 条时间戳分布在 [10, 30) 内的点采样，固定热点坐标。
 * 时间戳取毫秒整数 10..29，保证全部落在格 1、格 2。
 */
function makePointSamples(n, point, seed) {
  const rand = mulberry32(seed);
  const out = [];
  for (let i = 0; i < n; i += 1) {
    const timeMs = 10 + Math.floor(rand() * 20); // 10..29
    out.push({ timeMs, point: { ...point } });
  }
  return out;
}

/** 把数组均匀切成 k 段（用于乱序小批次）。 */
function splitChunks(arr, k) {
  const chunks = Array.from({ length: k }, () => []);
  arr.forEach((item, i) => chunks[i % k].push(item));
  return chunks;
}

const eveningSamplesAll = makePointSamples(624, EVENING_POINT, 20261211);
const morningSamplesAll = makePointSamples(622, MORNING_POINT, 987654321);

/**
 * 场景 A：晚刊单批次 624 条点采样（含相同 timeMs 的重复采样）。
 */
export const eveningSingleReport = Object.freeze({
  reportId: 'evening-batch-0001',
  version: 'evening',
  samples: eveningSamplesAll,
});

/**
 * 场景 B：晨刊拆成 4 个小批次（622 条），调用方可乱序摄入。
 * 这里给出“正常顺序”，另提供 shuffledMorningReports 表示乱序到达。
 */
const morningChunks = splitChunks(morningSamplesAll, 4);
export const morningReports = Object.freeze(
  morningChunks.map((chunk, i) => Object.freeze({
    reportId: `morning-batch-000${i + 1}`,
    version: 'morning',
    samples: chunk,
  })),
);

/** 同一批晨刊报告的乱序到达排列（确定性洗牌）。 */
export const shuffledMorningReports = Object.freeze([
  morningReports[2],
  morningReports[0],
  morningReports[3],
  morningReports[1],
]);

/**
 * 场景 C：忙区 [10,30) 的两种等价表达——
 * 一个整段区间 vs. 多个细拆区间。两者公开字节必须相同。
 */
export const wholeIntervalReport = Object.freeze({
  reportId: 'interval-whole-0001',
  version: 'evening',
  intervals: [{ startMs: 10, endMs: 30 }],
});

export const splitIntervalReports = Object.freeze([
  { reportId: 'interval-split-0001', version: 'evening', intervals: [{ startMs: 10, endMs: 15 }] },
  { reportId: 'interval-split-0002', version: 'evening', intervals: [{ startMs: 15, endMs: 22 }] },
  { reportId: 'interval-split-0003', version: 'evening', intervals: [{ startMs: 22, endMs: 30 }] },
]);

/**
 * 边界报告：
 * - 恰好落在格起点 10ms（属于格 1）；
 * - 29.999ms（仍属于格 2，不越界到格 3）；
 * - 30ms 是忙区右边界，属于格 3，单独放在“忙区外”报告里，验证 [10,30) 语义。
 */
export const boundaryReport = Object.freeze({
  reportId: 'boundary-0001',
  version: 'morning',
  samples: [
    { timeMs: 10, point: { ...MORNING_POINT } },
    { timeMs: 29.999, point: { ...MORNING_POINT } },
  ],
});

export const outsideBusyReport = Object.freeze({
  reportId: 'boundary-outside-0001',
  version: 'morning',
  samples: [{ timeMs: 30, point: { ...MORNING_POINT } }],
});

/** 各类非法/防御性输入，测试必须全部拒收且不改变状态。 */
export const malformedReports = Object.freeze([
  { label: '非对象报告', report: null },
  { label: '缺少 reportId', report: { version: 'evening', samples: [] } },
  { label: '未知版本', report: { reportId: 'bad-1', version: 'nightly-unknown', samples: [] } },
  { label: 'NaN 时间戳', report: { reportId: 'bad-2', version: 'evening', samples: [{ timeMs: NaN, point: EVENING_POINT }] } },
  { label: '负时间戳', report: { reportId: 'bad-3', version: 'evening', samples: [{ timeMs: -1, point: EVENING_POINT }] } },
  { label: 'Infinity 时间戳', report: { reportId: 'bad-4', version: 'evening', samples: [{ timeMs: Infinity, point: EVENING_POINT }] } },
  { label: '坐标为 0', report: { reportId: 'bad-5', version: 'evening', samples: [{ timeMs: 12, point: { line: 0, column: 19 } }] } },
  { label: 'samples 不是数组', report: { reportId: 'bad-6', version: 'evening', samples: {} } },
  { label: '空区间', report: { reportId: 'bad-7', version: 'evening', intervals: [{ startMs: 20, endMs: 20 }] } },
  { label: '区间反转', report: { reportId: 'bad-8', version: 'evening', intervals: [{ startMs: 30, endMs: 10 }] } },
]);
