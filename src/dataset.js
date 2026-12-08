// src/dataset.js
// 随题合成输入（全部为本地构造的确定性数据，不含任何真实主机、凭据或外部信息）。
//
// 两个验收数据集：
//   round32：32 张诊断卡（入口），每张都引用同样的 4 个共用原因；
//            回指边构成多条指回先前卡片的链（含 32→31→27→…→1 的长链）。
//   round45：45 张卡、10 个原因；其中 id=5 与 id=9 两个原因同名“内存压力”，
//            但 tag/detail/关联卡集合不同。swapTwins 只交换两条 C 行的次序，
//            稳定 id 不变，用于验证身份不依赖名称或排列顺序。
//
// 每张卡额外携带 internal 字段（stack / hostNote / host / pid / internalMarker），
// 仅用于验证“导出前剥离、包内扫描不到”，公开 UI 与 FDC1 包都不使用它们。

import { BUDGET_ROUND32_BYTES } from './protocol.js';

export const ROUND32_KEY = 'round32';
export const ROUND45_KEY = 'round45';

export function pad2(n) {
  return String(n).padStart(2, '0');
}
export function pad3(n) {
  return String(n).padStart(3, '0');
}

// ---- round32：四个共用原因 -------------------------------------------------

export const SHARED_CAUSES_32 = [
  { id: 1, name: '事件循环阻塞', tag: 'runtime', detail: '主线程长任务挤占事件循环' },
  { id: 2, name: '连接池耗尽', tag: 'pool', detail: '并行任务争抢数据库连接' },
  { id: 3, name: '磁盘写延迟', tag: 'io', detail: '诊断日志批量落盘变慢' },
  { id: 4, name: '下游超时', tag: 'upstream', detail: '工作线程等待汇总服务响应' },
];

// 回指表：key 为入口 id，值为它回指的“先前入口” id（全部严格小于自身）。
// 长链：32→31→27→23→19→15→11→7→3→1，另有 32→1 的直接回指。
export const BACKS_32 = {
  3: [1],
  4: [2],
  6: [2],
  7: [3, 1],
  9: [4],
  11: [7],
  13: [9],
  15: [11],
  17: [13],
  19: [15, 5],
  21: [17],
  23: [19],
  25: [21],
  27: [23, 11],
  29: [25],
  31: [27],
  32: [31, 1],
};

// ---- round45：含两个同名原因 ----------------------------------------------

export const CAUSES_45_BASE = [
  { id: 1, name: '事件循环阻塞', tag: 'runtime', detail: '主线程长任务挤占事件循环' },
  { id: 2, name: '连接池耗尽', tag: 'pool', detail: '并行任务争抢数据库连接' },
  { id: 3, name: '磁盘写延迟', tag: 'io', detail: '诊断日志批量落盘变慢' },
  { id: 4, name: '下游超时', tag: 'upstream', detail: '工作线程等待汇总服务响应' },
  { id: 5, name: '内存压力', tag: 'gc', detail: 'Young GC 停顿升高，堆内对象滞留' },
  { id: 6, name: '线程饥饿', tag: 'scheduler', detail: '工作线程长时间得不到时间片' },
  { id: 7, name: '缓存击穿', tag: 'cache', detail: '热点缓存失效，请求直达下游' },
  { id: 8, name: '网络抖动', tag: 'net', detail: '并行请求抖动触发重试' },
  // id=9 与 id=5 同名，但身份（id/tag/detail/关联集合）完全不同。
  { id: 9, name: '内存压力', tag: 'cache', detail: '缓存对象堆积导致重算与占用' },
  { id: 10, name: '锁竞争', tag: 'lock', detail: '多个并行段争抢同一互斥锁' },
];

export const TWIN_CAUSE_IDS = [5, 9];
export const TWIN_CAUSE_NAME = '内存压力';

export const BACKS_45_EXTRA = {
  33: [29],
  34: [30],
  36: [34],
  37: [33],
  38: [36],
  39: [35, 19],
  40: [38],
  41: [37],
  42: [40],
  43: [39],
  44: [42],
  45: [43, 32],
};

// ---- 卡片文案场景（合成） --------------------------------------------------

const SCENES = [
  { short: '渲染长帧', conclusion: (i) => `第 ${i} 路并行分支出现渲染长帧，同步布局占用主线程，应并入事件循环阻塞这条共用原因处理。` },
  { short: '任务排队', conclusion: (i) => `第 ${i} 路任务在调度队列等待超时，工作线程全部繁忙，回指链可追到更早的排队卡。` },
  { short: '连接等待', conclusion: (i) => `第 ${i} 路任务获取连接耗时升高，连接池活跃连接打满，多张卡共用同一连接池原因。` },
  { short: '日志刷盘', conclusion: (i) => `第 ${i} 路诊断日志批量落盘出现抖动，磁盘写延迟抬高，批量导出前已做字段最小化。` },
  { short: '汇总回传', conclusion: (i) => `第 ${i} 路工作线程回传汇总结果时等待下游响应，超时后重试放大了端到端延迟。` },
  { short: '线程饥饿', conclusion: (i) => `第 ${i} 路工作线程长时间得不到时间片，并行度下降，关联链回溯到最初的调度卡。` },
  { short: 'GC 停顿', conclusion: (i) => `第 ${i} 路观察到频繁 Young GC 停顿，堆内诊断对象滞留，需按稳定 id 区分同名原因。` },
  { short: '缓存击穿', conclusion: (i) => `第 ${i} 路热点缓存失效后请求直达下游，缓存侧内存压力与 GC 侧同名原因不是同一身份。` },
  { short: '网络重试', conclusion: (i) => `第 ${i} 路并行请求遇到网络抖动并触发重试，回指卡记录了首次失败的位置与时间序。` },
  { short: '锁竞争', conclusion: (i) => `第 ${i} 路多个并行段争抢同一把互斥锁，等待时间随并发数上升，建议串行化临界区。` },
];

const ERROR_IDS = new Set([7, 15, 19, 27, 32, 39, 45]);

function levelFor(id) {
  if (ERROR_IDS.has(id)) return 'error';
  if (id % 7 === 0) return 'info';
  return 'warn';
}

function metricFor(id) {
  return 40 + ((id * 53) % 900); // 40..939 ms，确定性
}

function buildInternalFields(key, id) {
  const marker = `SYNTH_INTERNAL_ONLY_${key}_${pad3(id)}`;
  const stack = [
    `Error: 合成并行诊断异常 ${key}-E${pad3(id)}（本地合成数据，非真实堆栈）`,
    `    at parallelPool.runTask (src/workers/parallelPool.js:${120 + id}:17)`,
    `    at runCardPipeline (src/diag/pipeline.js:${38 + (id % 29)}:11)`,
    `    at async Promise.all (index ${id % 8})`,
    `    at WorkerBridge.handleMessage (src/workers/bridge.js:${16 + (id % 23)}:9)`,
  ].join('\n');
  const hostIndex = ((id - 1) % 6) + 1;
  const hostNote = [
    '主机备注（合成数据，禁止随包外发）',
    `节点 synth-rack-${pad2(hostIndex)} / 卡 ${pad3(id)}`,
    `模拟负载 ${60 + ((id * 7) % 39)}%，值班备注仅用于本地防御性核验`,
  ].join('；');
  return {
    stack,
    hostNote,
    host: `synth-host-${pad2(hostIndex)}.localhost`,
    pid: 4100 + id * 7,
    internalMarker: marker,
  };
}

function makeEntry(id, sceneIndex, causeIds, backs, key) {
  const scene = SCENES[sceneIndex % SCENES.length];
  return {
    id,
    title: `并行诊断 #${pad2(id)} · ${scene.short}`,
    level: levelFor(id),
    metric: metricFor(id),
    causes: [...causeIds],
    back: [...(backs[id] ?? [])],
    summary: scene.conclusion(id),
    ...buildInternalFields(key, id),
  };
}

/** 32 入口验收数据集：每张卡引用全部 4 个共用原因。 */
export function buildRound32() {
  const entries = [];
  for (let id = 1; id <= 32; id += 1) {
    // 确定性地让场景在 32 张卡之间分布，同时保持标题中的卡号顺序。
    const sceneIndex = (id * 3 + 1) % SCENES.length;
    entries.push(makeEntry(id, sceneIndex, [1, 2, 3, 4], BACKS_32, ROUND32_KEY));
  }
  return {
    key: ROUND32_KEY,
    title: '32 入口 · 四共用原因',
    causes: SHARED_CAUSES_32.map((c) => ({ ...c })),
    entries,
  };
}

function causesForRound45(id) {
  const r = (id - 1) % 10;
  return [
    1 + r,
    1 + ((r + 2) % 10),
    1 + ((r + 4) % 10),
    1 + ((r + 7) % 10),
  ];
}

function mergeBacks() {
  return { ...BACKS_32, ...BACKS_45_EXTRA };
}

/**
 * 45 入口身份数据集。
 * @param {{swapTwins?: boolean}} options swapTwins=true 时把 id=5 与 id=9
 *        两条同名原因在原因表中的行序互换（id 与内容不变）。
 */
export function buildRound45({ swapTwins = false } = {}) {
  let causes = CAUSES_45_BASE.map((c) => ({ ...c }));
  if (swapTwins) {
    // 仅交换 id=5 与 id=9 两条同名原因在原因表中的行序；id、名称、属性不变。
    const swappedOrder = [1, 2, 3, 4, 9, 6, 7, 8, 5, 10];
    causes = swappedOrder.map((id) => CAUSES_45_BASE.find((c) => c.id === id)).map((c) => ({ ...c }));
  }
  const backs = mergeBacks();
  const entries = [];
  for (let id = 1; id <= 45; id += 1) {
    const sceneIndex = (id * 5 + 2) % SCENES.length;
    entries.push(makeEntry(id, sceneIndex, causesForRound45(id), backs, ROUND45_KEY));
  }
  return {
    key: ROUND45_KEY,
    title: swapTwins ? '45 入口 · 同名原因互换次序' : '45 入口 · 同名原因保持身份',
    causes,
    entries,
  };
}

/** 边界数据集：空图（0 入口 0 原因）。 */
export function buildEmptyGraph() {
  return { key: 'empty', title: '空数据集', causes: [], entries: [] };
}

/** 边界数据集：单入口、无原因无回指、含 Unicode 与 emoji 标题。 */
export function buildSingleUnicodeGraph() {
  return {
    key: 'unicode-one',
    title: '单条 Unicode 边界',
    causes: [{ id: 1, name: '中文原因', tag: 'unicode', detail: '含 — 与全角标点（）' }],
    entries: [
      {
        id: 1,
        title: '边界卡 · 混合中文 English 🧪 — OK',
        level: 'info',
        metric: 7,
        causes: [1],
        back: [],
        summary: '摘要含中文、English、emoji 🧪 与破折号——用于验证 UTF-8 字节计数与往返一致。',
        ...buildInternalFields('unicode-one', 1),
      },
    ],
  };
}

/** UI / 验证脚本共用的数据集清单。 */
export const DATASET_SPECS = [
  {
    id: ROUND32_KEY,
    label: '32 入口 · 各引用四个共用原因（≤6KiB 验收）',
    build: () => buildRound32(),
    budgetBytes: BUDGET_ROUND32_BYTES,
    twinSwap: false,
  },
  {
    id: ROUND45_KEY,
    label: '45 入口 · 两个同名原因互换次序仍保身份',
    build: ({ swapTwins }) => buildRound45({ swapTwins }),
    budgetBytes: null,
    twinSwap: true,
  },
];
