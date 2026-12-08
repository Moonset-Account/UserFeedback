// 生成随题合成的全部本地样例（确定性、无随机、无网络）：
//   data/releases.json
//   data/diagnostics-alternating.json   —— 32 卡 v1/v2 严格交替（成对共享生成位置）
//   data/diagnostics-threeway.json      —— 32 卡 v1/v2/v3 三版交错
//   data/diagnostics-edge.json          —— 未知版本 / 无映射 / 非法坐标 / 损坏地图 边界卡
//   data/maps/v{1,2,3}/bundle.js.map    —— 三个同名 bundle.js 的真实 Source Map v3
//   data/maps/bad/bundle.js.map         —— 损坏地图（边界用）
//   data/bundles/v{1,2,3}/bundle.js    —— 三个同名生成脚本样例
//
// 每张诊断卡的 expected 由本脚本依据“ authored 原始源码行 + token 列”计算，
// 因此样例的原始行列是可独立核对的合成真值。

import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { encodeVlq } from '../src/core/vlq.js';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const DATA_DIR = join(ROOT, 'data');

// 6 个“相同生成位置热点”：三代脚本在这些 1-based 生成坐标附近都有诊断。
// 同一热点在不同版本地图中指向完全不同的原始文件/行/列。
const HOTSPOTS = [
  { genLine: 12, genCol: 3 },
  { genLine: 19, genCol: 18 },
  { genLine: 27, genCol: 7 },
  { genLine: 35, genCol: 11 },
  { genLine: 44, genCol: 5 },
  { genLine: 53, genCol: 22 },
];

const NAMES = ['checkout', 'calcTotal', 'applyCoupon', 'charge', 'formatMoney', 'submitOrder'];

const MESSAGES = [
  "TypeError: Cannot read properties of undefined (reading 'price')",
  'RangeError: Invalid array length in calcTotal',
  "TypeError: coupon.discount is not a function",
  'Error: synthetic payment gateway returned 500',
  'ReferenceError: formatMoney is not defined',
  "TypeError: Cannot read properties of null (reading 'id')",
  'Error: submitOrder failed: cart is empty',
  'TypeError: cannot destructure property "items" of cart',
];

const BASE_TS = Date.UTC(2026, 11, 9, 8, 0, 0); // 固定合成时间基准

// 每个发布版本的原始源码块：块签名所在行即地图目标行，token 起点即目标列。
const RELEASE_SPECS = [
  {
    releaseId: 'v1',
    label: '灰度版本 v1.0.0（两版同名脚本之旧版）',
    version: '1.0.0',
    sourceFile: 'src/checkout.js',
    totalLines: 112,
    filler: (n) => `// [v1 合成样例] checkout 模块占位行 ${n}`,
    blocks: [
      { line: 13, text: 'function checkout(cart, user) {', token: 'checkout', body: ['  const total = calcTotal(cart.items);', '  return charge(user, total);', '}'] },
      { line: 24, text: 'function calcTotal(items) {', token: 'calcTotal', body: ['  return items.reduce((sum, it) => sum + it.price, 0);', '}'] },
      { line: 38, text: 'function applyCoupon(total, coupon) {', token: 'applyCoupon', body: ['  if (!coupon) return total;', '  return total - coupon.discount;', '}'] },
      { line: 62, text: 'function charge(user, amount) {', token: 'charge', body: ['  return paymentGateway.charge(user.id, amount);', '}'] },
      { line: 81, text: 'function formatMoney(value) {', token: 'formatMoney', body: ["  return '¥' + value.toFixed(2);", '}'] },
      { line: 106, text: 'function submitOrder(cart, user) {', token: 'submitOrder', body: ['  const paid = charge(user, calcTotal(cart.items));', '  return { orderId: uid(), paid };', '}'] },
    ],
  },
  {
    releaseId: 'v2',
    label: '灰度版本 v2.0.0（两版同名脚本之新版，已重构）',
    version: '2.0.0',
    sourceFile: 'src/checkout.js',
    totalLines: 96,
    filler: (n) => `// [v2 合成样例] 重构后 checkout 模块占位行 ${n}`,
    blocks: [
      { line: 6, text: 'export function checkout(cart, user) {', token: 'checkout', body: ['  const total = calcTotal(cart.items);', '  return charge(user, total);', '}'] },
      { line: 12, text: 'export function calcTotal(items) {', token: 'calcTotal', body: ['  return items.reduce((sum, item) => sum + item.price, 0);', '}'] },
      { line: 29, text: 'export function applyCoupon(total, coupon) {', token: 'applyCoupon', body: ['  return coupon ? total - coupon.discount : total;', '}'] },
      { line: 44, text: 'export function charge(user, amount) {', token: 'charge', body: ['  return gateway.charge(user.id, amount);', '}'] },
      { line: 66, text: 'export function formatMoney(value) {', token: 'formatMoney', body: ["  return new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' }).format(value);", '}'] },
      { line: 91, text: 'export function submitOrder(cart, user) {', token: 'submitOrder', body: ['  const paid = charge(user, calcTotal(cart.items));', '  return { orderId: makeId(), paid };', '}'] },
    ],
  },
  {
    releaseId: 'v3',
    label: '灰度版本 v3.1.0（第三个发布版本，TS 迁移）',
    version: '3.1.0',
    sourceFile: 'src/order/checkout.ts',
    totalLines: 104,
    filler: (n) => `// [v3 合成样例] order/checkout.ts 占位行 ${n}`,
    blocks: [
      { line: 12, text: 'export function checkout(cart: Cart, user: User): Order {', token: 'checkout', body: ['  const total = calcTotal(cart.items);', '  return submitOrder(cart, user);', '}'] },
      { line: 21, text: 'export function calcTotal(items: Item[]): number {', token: 'calcTotal', body: ['  return items.reduce((sum, it) => sum + it.price, 0);', '}'] },
      { line: 37, text: 'export function applyCoupon(total: number, coupon?: Coupon): number {', token: 'applyCoupon', body: ['  return coupon ? total - coupon.discount : total;', '}'] },
      { line: 54, text: 'export function charge(user: User, amount: number): Promise<Receipt> {', token: 'charge', body: ['  return payment.charge(user.id, amount);', '}'] },
      { line: 72, text: 'export function formatMoney(value: number): string {', token: 'formatMoney', body: ['  return `¥${value.toFixed(2)}`;', '}'] },
      { line: 97, text: 'export function submitOrder(cart: Cart, user: User): Order {', token: 'submitOrder', body: ['  const paid = await charge(user, calcTotal(cart.items));', '  return { orderId: orderId(), paid };', '}'] },
    ],
  },
];

const SPECS_BY_ID = new Map(RELEASE_SPECS.map((s) => [s.releaseId, s]));

function ensureDir(path) {
  mkdirSync(path, { recursive: true });
}

function writeJson(relPath, value) {
  const full = join(DATA_DIR, relPath);
  ensureDir(dirname(full));
  writeFileSync(full, `${JSON.stringify(value, null, 2)}\n`, 'utf8');
  return full;
}

function writeText(relPath, text) {
  const full = join(DATA_DIR, relPath);
  ensureDir(dirname(full));
  writeFileSync(full, text, 'utf8');
  return full;
}

/** 把绝对坐标段模型编码为 Source Map mappings 字符串（状态增量与解码器约定一致）。 */
function encodeMappings(genLines) {
  let prevSource = 0;
  let prevOrigLine = 0;
  let prevOrigCol = 0;
  let prevName = 0;

  return genLines
    .map((segments) => {
      if (!segments || segments.length === 0) return '';
      let prevGenCol = 0; // 生成列增量每行重置
      return segments
        .map((seg) => {
          const fields = [seg.genCol - prevGenCol];
          prevGenCol = seg.genCol;
          if (seg.sourceIndex !== undefined) {
            fields.push(seg.sourceIndex - prevSource);
            prevSource = seg.sourceIndex;
            fields.push(seg.origLine - prevOrigLine);
            prevOrigLine = seg.origLine;
            fields.push(seg.origCol - prevOrigCol);
            prevOrigCol = seg.origCol;
            if (seg.nameIndex !== undefined) {
              fields.push(seg.nameIndex - prevName);
              prevName = seg.nameIndex;
            }
          }
          return fields.map(encodeVlq).join('');
        })
        .join(',');
    })
    .join(';');
}

/** 为一个发布版本构造源码内容、Source Map 与同名生成 bundle。 */
function buildReleaseArtifacts(spec) {
  // 1) 原始源码行（预填合成占位，再放置真实块）
  const sourceLines = Array.from({ length: spec.totalLines }, (_, i) => spec.filler(i + 1));
  const tokenColumns = [];
  for (const block of spec.blocks) {
    const placed = [block.text, ...(block.body ?? [])];
    placed.forEach((text, offset) => {
      const lineNo = block.line + offset;
      if (lineNo < 1 || lineNo > spec.totalLines) {
        throw new Error(`${spec.releaseId} 块 ${block.token} 超出源码行数`);
      }
      sourceLines[lineNo - 1] = text;
    });
    const col0 = block.text.indexOf(block.token);
    if (col0 < 0) throw new Error(`${spec.releaseId} 签名行缺少 token ${block.token}: ${block.text}`);
    tokenColumns[spec.blocks.indexOf(block)] = col0 + 1; // 1-based 列
  }

  // 2) mappings：60 个生成行；热点行含“行首锚段 + 热点目标段”
  const GENERATED_LINES = 60;
  const genLines = Array.from({ length: GENERATED_LINES }, () => []);
  spec.blocks.forEach((block, k) => {
    const hotspot = HOTSPOTS[k];
    const lineIndex = hotspot.genLine - 1;
    const tokenCol1 = tokenColumns[k];
    genLines[lineIndex].push({
      genCol: 0,
      sourceIndex: 0,
      origLine: block.line - 1, // 锚到签名行行首（0-based）
      origCol: 0,
    });
    genLines[lineIndex].push({
      genCol: hotspot.genCol - 1,
      sourceIndex: 0,
      origLine: block.line - 1,
      origCol: tokenCol1 - 1,
      nameIndex: k,
    });
    genLines[lineIndex].sort((a, b) => a.genCol - b.genCol);
  });

  const map = {
    version: 3,
    file: 'bundle.js', // 三代脚本同名的关键事实
    sourceRoot: '',
    sources: [spec.sourceFile],
    names: NAMES,
    sourcesContent: [sourceLines.join('\n')],
    mappings: encodeMappings(genLines),
  };
  writeJson(`maps/${spec.releaseId}/bundle.js.map`, map);

  // 3) 同名生成脚本 bundle.js：热点行在诊断列处放置锚定语句
  const bundleLines = Array.from({ length: GENERATED_LINES + 2 }, (_, i) => {
    const n = i + 1;
    return `/* synthetic generated bundle · ${spec.releaseId} · line ${n} */ var __bundle_${spec.releaseId}_${n} = ${n};`;
  });
  spec.blocks.forEach((block, k) => {
    const h = HOTSPOTS[k];
    const indent = ' '.repeat(h.genCol - 1);
    bundleLines[h.genLine - 1] = `${indent}throw new Error('synthetic diagnostic anchor ${block.name}@${spec.releaseId}');`;
  });
  bundleLines[GENERATED_LINES] = '';
  bundleLines[GENERATED_LINES + 1] = '//# sourceMappingURL=bundle.js.map';
  writeText(`bundles/${spec.releaseId}/bundle.js`, `${bundleLines.join('\n')}\n`);

  return { tokenColumns };
}

function expectedFor(releaseId, hotspotIndex) {
  const spec = SPECS_BY_ID.get(releaseId);
  const block = spec.blocks[hotspotIndex];
  // token 列在 buildReleaseArtifacts 中计算；这里重新计算以保持单一事实
  const col1 = block.text.indexOf(block.token) + 1;
  return { source: spec.sourceFile, line: block.line, column: col1, name: block.name };
}

function arrivalDelay(i) {
  return 40 + ((i * 53) % 90); // 确定性 40..129ms 抖动，制造交错抵达
}

function makeCard(id, index, releaseId, hotspotIndex, messageOffset = 0) {
  const h = HOTSPOTS[hotspotIndex];
  return {
    id,
    releaseId,
    fileName: 'bundle.js',
    generated: { line: h.genLine, column: h.genCol },
    message: MESSAGES[(index + messageOffset) % MESSAGES.length],
    level: 'error',
    occurredAt: new Date(BASE_TS + index * 1370).toISOString(),
    arrivalDelayMs: arrivalDelay(index),
    expected: expectedFor(releaseId, hotspotIndex),
  };
}

function buildAlternating() {
  const cards = [];
  for (let i = 0; i < 32; i += 1) {
    const pair = Math.floor(i / 2); // 每对 (2k, 2k+1) 共享同一生成位置
    const k = pair % HOTSPOTS.length;
    const releaseId = i % 2 === 0 ? 'v1' : 'v2'; // 严格轮流属于两版
    cards.push(makeCard(`ERR-A-${String(i + 1).padStart(4, '0')}`, i, releaseId, k));
  }
  return {
    scenarioId: 'alternating',
    title: '场景 A · 两版严格交替 32 卡（v1 ↔ v2，成对同一生成位置）',
    description: '灰度两代脚本同名 bundle.js；32 条诊断按 v1、v2 严格交替抵达，每对卡在相同生成坐标处。正确管线按卡片 releaseId 取各自地图，每版地图仅完整读取一次。',
    cardCount: cards.length,
    cards,
  };
}

function buildThreeway() {
  const cycle = ['v1', 'v2', 'v3'];
  const cards = [];
  for (let i = 0; i < 32; i += 1) {
    const group = Math.floor(i / 3); // 每三元组共享同一生成位置
    const k = group % HOTSPOTS.length;
    const releaseId = cycle[i % 3]; // 三版交错
    cards.push(makeCard(`ERR-B-${String(i + 1).padStart(4, '0')}`, i, releaseId, k, 3));
  }
  return {
    scenarioId: 'threeway',
    title: '场景 B · 切换第三个发布版本后三版交错 32 卡（v1/v2/v3）',
    description: '在两版回放之外切换到第三个发布版本 v3 并交错回放；三元组共享生成坐标但三版原始行列各不相同。缓存按 releaseId 键控，三版地图各最多完整读取一次。',
    cardCount: cards.length,
    cards,
  };
}

function buildEdge() {
  const cards = [
    {
      id: 'ERR-C-0001',
      releaseId: 'vX-unknown',
      fileName: 'bundle.js',
      generated: { ...HOTSPOTS[0] },
      message: 'Error: 来自未登记灰度版本的合成诊断',
      level: 'error',
      occurredAt: new Date(BASE_TS + 100).toISOString(),
      arrivalDelayMs: 10,
      expected: null,
    },
    {
      id: 'ERR-C-0002',
      releaseId: 'v1',
      fileName: 'bundle.js',
      generated: { line: 7, column: 1 }, // 该生成行在地图中无任何段
      message: 'TypeError: 诊断落在没有映射的生成行（合成边界）',
      level: 'error',
      occurredAt: new Date(BASE_TS + 200).toISOString(),
      arrivalDelayMs: 20,
      expected: null,
    },
    {
      id: 'ERR-C-0003',
      releaseId: 'v2',
      fileName: 'bundle.js',
      generated: { line: 0, column: 1 }, // 非法 1-based 坐标
      message: 'Error: 上报坐标异常（line=0，合成边界）',
      level: 'error',
      occurredAt: new Date(BASE_TS + 300).toISOString(),
      arrivalDelayMs: 30,
      expected: null,
    },
    {
      id: 'ERR-C-0004',
      releaseId: 'bad-map',
      fileName: 'bundle.js',
      generated: { ...HOTSPOTS[0] },
      message: 'Error: 该版本定位资料损坏（合成边界）',
      level: 'error',
      occurredAt: new Date(BASE_TS + 400).toISOString(),
      arrivalDelayMs: 40,
      expected: null,
    },
    makeCard('ERR-C-0005', 5, 'v1', 0), // 正常卡，与 A0 同位置，应正确还原
    {
      id: 'ERR-C-0006',
      releaseId: 'v3',
      fileName: 'bundle.js',
      generated: { line: 999, column: 1 }, // 超出地图生成行数
      message: 'RangeError: 生成行超出 source map 范围（合成边界）',
      level: 'error',
      occurredAt: new Date(BASE_TS + 600).toISOString(),
      arrivalDelayMs: 60,
      expected: null,
    },
  ];
  return {
    scenarioId: 'edge',
    title: '场景 C · 正常 + 边界条件样例（6 卡）',
    description: '覆盖未知发布版本、无映射行、非法坐标、损坏 Source Map、超范围行与一张正常卡；管线必须结构化降级而不是崩溃。',
    cardCount: cards.length,
    cards,
  };
}

export function buildAll() {
  ensureDir(DATA_DIR);
  for (const spec of RELEASE_SPECS) buildReleaseArtifacts(spec);

  // 损坏地图：含非法 VLQ 字符 '@'
  writeJson('maps/bad/bundle.js.map', {
    version: 3,
    file: 'bundle.js',
    sources: ['src/broken.js'],
    names: [],
    mappings: '@@@@',
  });

  const releases = {
    schema: 'feedback-studio.synthetic-releases/v1',
    note: '全部为随题合成的本地样例；v1/v2/v3 的生成脚本同名 bundle.js，但地图与原始行列互不相同。',
    releases: [
      {
        releaseId: 'v1',
        label: RELEASE_SPECS[0].label,
        version: '1.0.0',
        fileName: 'bundle.js',
        mapPath: 'maps/v1/bundle.js.map',
        bundlePath: 'bundles/v1/bundle.js',
        sourceFile: RELEASE_SPECS[0].sourceFile,
      },
      {
        releaseId: 'v2',
        label: RELEASE_SPECS[1].label,
        version: '2.0.0',
        fileName: 'bundle.js',
        mapPath: 'maps/v2/bundle.js.map',
        bundlePath: 'bundles/v2/bundle.js',
        sourceFile: RELEASE_SPECS[1].sourceFile,
      },
      {
        releaseId: 'v3',
        label: RELEASE_SPECS[2].label,
        version: '3.1.0',
        fileName: 'bundle.js',
        mapPath: 'maps/v3/bundle.js.map',
        bundlePath: 'bundles/v3/bundle.js',
        sourceFile: RELEASE_SPECS[2].sourceFile,
      },
      {
        releaseId: 'bad-map',
        label: '损坏地图样例（边界）',
        version: 'broken',
        fileName: 'bundle.js',
        mapPath: 'maps/bad/bundle.js.map',
        bundlePath: null,
        sourceFile: 'src/broken.js',
        defensive: true,
      },
    ],
  };
  writeJson('releases.json', releases);
  writeJson('diagnostics-alternating.json', buildAlternating());
  writeJson('diagnostics-threeway.json', buildThreeway());
  writeJson('diagnostics-edge.json', buildEdge());

  return { releases };
}

function main() {
  buildAll();
  console.log('[build-fixtures] 合成样例已生成到 data/');
  console.log(`[build-fixtures] hotspots=${HOTSPOTS.length}, alternating=32, threeway=32, edge=6, maps=4`);
}

// 仅在被直接执行时运行（被测试/核验脚本 import 时不产生副作用）
if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  main();
}
