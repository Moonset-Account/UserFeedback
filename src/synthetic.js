// src/synthetic.js
// 全部数据为本地合成：不存在任何真实源码、凭据或外部站点内容。
// 32 条诊断按单元交错分布；U0 内置固定夹具（命中行 8/15/22/29），
// 在 radius=1 时窗口间隙恰好是 9 行，复现题面的“九行越界”场景。

function mulberry32(seed) {
  return function rng() {
    let t = (seed += 0x6d2b79f5);
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const RULES = [
  'no-eval',
  'hardcoded-token',
  'unchecked-return',
  'missing-await',
  'shadow-var',
  'broad-catch',
];
const PAYLOAD_WORDS = [
  'synthetic', 'placeholder', 'fixture', 'lint-remark', 'do-not-use',
  'demo-branch', 'inert-value', 'stubbed-call',
];

const UNIT_CONFIG = [
  { unitId: 'U0', name: 'synthetic/payments/core.ts', lineCount: 60 },
  { unitId: 'U1', name: 'synthetic/gateway/router.ts', lineCount: 55 },
  { unitId: 'U2', name: 'synthetic/billing/ledger.ts', lineCount: 50 },
  { unitId: 'U3', name: 'synthetic/notify/dispatcher.ts', lineCount: 45 },
];

// 固定夹具：U0 内命中行 8/15/22/29，radius=1 时间隙行 =
// 10-12、17-19、24-26，共 9 行（与题面数字一致）。
const U0_FIXTURE = new Map([
  [1, 8],
  [5, 15],
  [9, 22],
  [13, 29],
]);

function buildLines(unitId, name, lineCount, rng) {
  const lines = [];
  for (let line = 1; line <= lineCount; line += 1) {
    const token = `${unitId.toLowerCase()}-${String(line).padStart(3, '0')}`;
    const word = PAYLOAD_WORDS[Math.floor(rng() * PAYLOAD_WORDS.length)];
    const text = `// ${name} | line ${line} | token ${token} | ${word} ${Math.floor(rng() * 1e6)}`;
    lines.push({ line, text });
  }
  return lines;
}

function overlapsAny(ranges, lo, hi) {
  return ranges.some(([a, b]) => lo <= b && hi >= a);
}

/**
 * 生成 32 条诊断的标准合成数据集（可复现）。
 */
export function buildDataset() {
  const rng = mulberry32(20261209);
  const sources = UNIT_CONFIG.map((cfg) => ({
    unitId: cfg.unitId,
    name: cfg.name,
    lines: buildLines(cfg.unitId, cfg.name, cfg.lineCount, rng),
  }));
  const maxLine = new Map(sources.map((s) => [s.unitId, s.lines.length]));

  const diagnostics = [];
  const occupied = new Map(sources.map((s) => [s.unitId, []]));

  for (let k = 1; k <= 32; k += 1) {
    const unitId = UNIT_CONFIG[(k - 1) % 4].unitId;
    let line;
    if (U0_FIXTURE.has(k)) {
      line = U0_FIXTURE.get(k);
    } else {
      const cap = maxLine.get(unitId);
      do {
        line = 1 + Math.floor(rng() * cap);
      } while (
        overlapsAny(
          occupied.get(unitId),
          Math.max(1, line - 1),
          Math.min(cap, line + 1),
        )
      );
    }
    occupied.get(unitId).push([
      Math.max(1, line - 1),
      Math.min(maxLine.get(unitId), line + 1),
    ]);
    const column = 1 + Math.floor(rng() * 40);
    diagnostics.push({
      id: `D${String(k).padStart(2, '0')}`,
      unitId,
      rule: RULES[(k - 1) % RULES.length],
      line,
      column,
      message: `合成诊断 ${k}：${RULES[(k - 1) % RULES.length]}（无真实代码含义）`,
    });
  }

  const tickets = [
    { id: 'T1-regression', diagnosticIds: ['D01', 'D02', 'D03', 'D04'] },
    { id: 'T2-interleaved-8', diagnosticIds: diagnostics.slice(0, 8).map((d) => d.id) },
    { id: 'T3-all-32', diagnosticIds: diagnostics.map((d) => d.id) },
    {
      id: 'T4-duplicate-refs',
      diagnosticIds: ['D01', 'D01', 'D02', 'D02', 'D03', 'D04'],
    },
    { id: 'T5-single', diagnosticIds: ['D01'] },
  ];

  return { sources, diagnostics, tickets };
}

/**
 * 生成大规模合成数据集，用于性能测试。
 */
export function buildLargeDataset(unitCount, perUnit) {
  const rng = mulberry32(987654321);
  const sources = [];
  const diagnostics = [];
  const LINE_COUNT = 200;
  let seq = 1;

  for (let u = 0; u < unitCount; u += 1) {
    const unitId = `B${String(u).padStart(2, '0')}`;
    const name = `synthetic/bulk/module_${u}.ts`;
    sources.push({ unitId, name, lines: buildLines(unitId, name, LINE_COUNT, rng) });
    const used = [];
    for (let i = 0; i < perUnit; i += 1) {
      let line;
      do {
        line = 1 + Math.floor(rng() * LINE_COUNT);
      } while (overlapsAny(used, Math.max(1, line - 1), Math.min(LINE_COUNT, line + 1)));
      used.push([Math.max(1, line - 1), Math.min(LINE_COUNT, line + 1)]);
      diagnostics.push({
        id: `B${String(seq).padStart(4, '0')}`,
        unitId,
        rule: RULES[seq % RULES.length],
        line,
        column: 1 + Math.floor(rng() * 40),
        message: `大规模合成诊断 ${seq}`,
      });
      seq += 1;
    }
  }

  return {
    sources,
    diagnostics,
    ticket: { id: 'PERF', diagnosticIds: diagnostics.map((d) => d.id) },
  };
}
