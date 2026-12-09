#!/usr/bin/env node
/*!
 * tests/run-tests.js —— 零依赖真实测试（Node 内置 assert + 自写极小 runner）。
 *
 * 测试数据全部为随题合成样例；堆栈来自：
 *   1) 本进程真实 require 构建产物 dist/app.buildA/B.js 后调用 LocationLab.captureStack()
 *      （Node 内置 V8 的真实 Error.stack，与 Chrome 同为 V8 堆栈格式）；
 *   2) 若 tools/capture-stack.js 已运行，则额外读取 fixtures/real-browser-stack.build*.json
 *      （headless Chrome 真实浏览器堆栈）做同一套断言与跨运行时列约定比对。
 *
 * 运行：node tests/run-tests.js   （会先确定性重建 dist 与 7057 字节样例）
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');

const M = require('../src/mapping/mapper');
const { buildAll, ROOT } = require('../tools/build');
const { makeLeakySample, TARGET_BYTES } = require('../tools/make-leaky-sample');

// ---------------------------------------------------------------- 极小 runner
let passes = 0;
let failures = 0;
let skipped = 0;
const failureDetails = [];
const tests = [];

function test(name, fn) { tests.push({ name: name, fn: fn }); }
function skip(name, reason) { tests.push({ name: name, skip: reason }); }

async function run() {
  for (const t of tests) {
    if (t.skip) { skipped++; console.log('  ⏭ SKIP ' + t.name + ' — ' + t.skip); continue; }
    try {
      await t.fn();
      passes++;
      console.log('  ✓ ' + t.name);
    } catch (e) {
      failures++;
      failureDetails.push({ name: t.name, error: e && e.stack ? e.stack : String(e) });
      console.log('  ✗ FAIL ' + t.name);
      console.log('      ' + String(e && e.message ? e.message : e).split('\n').join('\n      '));
    }
  }
  console.log('\n================ 测试汇总 ================');
  console.log('通过 ' + passes + ' / 失败 ' + failures + ' / 跳过 ' + skipped + ' / 合计 ' + tests.length);
  if (failureDetails.length) {
    console.log('\n---- 失败详情 ----');
    for (const d of failureDetails) console.log('\n[' + d.name + ']\n' + d.error);
    process.exitCode = 1;
  } else {
    console.log('ALL TESTS PASSED');
  }
}

// ---------------------------------------------------------------- 准备产物
console.log('准备：确定性构建 A/B 与 7057 字节泄漏样例…');
const built = buildAll();
makeLeakySample();
const pkgA = built.results[0];
const pkgB = built.results[1];
const index = built.index;
assert.strictEqual(pkgA.cfg.key, 'A');
assert.strictEqual(pkgB.cfg.key, 'B');
assert.notStrictEqual(pkgA.buildId, pkgB.buildId, '两个构建 buildId 必须不同');

// 在同一进程加载两个真实 bundle，分别保留各自的 LocationLab（闭包绑定各自 BUILD_ID/调用链）
const labA = require(path.join(ROOT, 'dist', 'app.buildA.js')) || globalThis.LocationLab;
const LocationLabA = globalThis.LocationLab;
const labB = require(path.join(ROOT, 'dist', 'app.buildB.js')) || globalThis.LocationLab;
const LocationLabB = globalThis.LocationLab;
assert.ok(LocationLabA && LocationLabA.captureStack, 'buildA bundle 应暴露 LocationLab');
assert.ok(LocationLabB && LocationLabB.captureStack, 'buildB bundle 应暴露 LocationLab');
assert.strictEqual(LocationLabA.buildId, pkgA.buildId);
assert.strictEqual(LocationLabB.buildId, pkgB.buildId);

const columnConvention = M.detectColumnConvention();
const columnZeroBased = columnConvention.convention === 'zero-based';
console.log('实测 V8 列约定: ' + columnConvention.convention +
  '（探针打印列=' + columnConvention.printedCol + '，标记 1-based 列=3）');

// ---------------------------------------------------------------- 工具函数
function readLines(relOrAbs) {
  const abs = path.isAbsolute(relOrAbs) ? relOrAbs : path.join(ROOT, relOrAbs);
  return fs.readFileSync(abs, 'utf8').replace(/\r\n/g, '\n').split('\n');
}
function findLine1(lines, needle) {
  const i = lines.findIndex((l) => l.includes(needle));
  return i === -1 ? null : i + 1;
}
function unitLines(sourceMap, unitName) {
  const i = sourceMap.sources.indexOf(unitName);
  assert.notStrictEqual(i, -1, '内部包应含单元 ' + unitName);
  return sourceMap.sourcesContent[i].replace(/\r\n/g, '\n').split('\n');
}
function sensitiveTokensForCalibration(channel) {
  const file = path.join(ROOT, 'src', 'build-' + channel.toLowerCase(), 'units', 'calibration-core.js');
  const content = fs.readFileSync(file, 'utf8');
  const tokens = new Set();
  const marker = content.match(/CALIB_ORIGINAL_TEXT_MARKER\s*=\s*'([^']+)'/);
  if (marker) tokens.add(marker[1]);
  const lit = /'([^'\n]{6,})'/g;
  let m;
  while ((m = lit.exec(content)) !== null) {
    const t = m[1];
    if (/[一-鿿]/.test(t) || t.includes('CALIB_') || t.includes('MARKER') || t.includes('校准')) tokens.add(t);
  }
  return Array.from(tokens);
}
function findSensitiveHit(haystack, tokens) {
  for (const t of tokens) if (t && haystack.includes(t)) return t;
  return null;
}
function mapAllFor(stack, pkg, kind, expected) {
  return M.mapAllBundleFrames(stack, pkg, kind, expected, { columnZeroBased: columnZeroBased });
}

// ================================================================ G1 VLQ
test('VLQ 编解码对正负整数与边界值往返一致', () => {
  const values = [0, 1, -1, 2, -2, 31, 32, 63, 64, 127, 128, 1024, 12345, -12345, 268435455, -268435455];
  for (const v of values) {
    const encoded = M.encodeVLQ(v);
    const decoded = M.decodeVLQ(encoded + ';', 0);
    assert.strictEqual(decoded.value, v, 'VLQ 往返失败: ' + v + ' -> ' + encoded);
    assert.strictEqual(decoded.next, encoded.length);
  }
});

test('已知 VLQ 零段 "AAAA" 解码为单个全字段零段', () => {
  const lines = M.decodeMappings('AAAA');
  assert.strictEqual(lines.length, 1);
  assert.strictEqual(lines[0].length, 1);
  const s = lines[0][0];
  assert.deepStrictEqual({ gCol: s.gCol, s: s.s, oLine: s.oLine, oCol: s.oCol },
    { gCol: 0, s: 0, oLine: 0, oCol: 0 });
});

test('encodeMappings/decodeMappings 对多行稠密段往返且保持行结构', () => {
  const original = [
    [{ gCol: 0, s: 0, oLine: 0, oCol: 0 }, { gCol: 1, s: 0, oLine: 0, oCol: 1 }],
    [],
    [{ gCol: 0, s: 1, oLine: 2, oCol: 3 }]
  ];
  const mappings = M.encodeMappings(original);
  const decoded = M.decodeMappings(mappings);
  assert.strictEqual(decoded.length, 3, '分号行数应等于生成行数');
  assert.deepStrictEqual(decoded[0].map((s) => [s.gCol, s.s, s.oLine, s.oCol]), [[0, 0, 0, 0], [1, 0, 0, 1]]);
  assert.strictEqual(decoded[1].length, 0);
  assert.deepStrictEqual(decoded[2].map((s) => [s.gCol, s.s, s.oLine, s.oCol]), [[0, 1, 2, 3]]);
});

test('非法 VLQ 字符应抛出错误（防御性输入）', () => {
  assert.throws(() => M.decodeVLQ('@', 0), /非法 VLQ/);
});

// ================================================================ G2 堆栈解析
test('parseStack 解析标准 V8 帧（含函数名/URL/行列）', () => {
  const stack = [
    'Error: boom',
    '    at calibrateCoordinate (http://127.0.0.1:8123/dist/app.buildA.js:42:25)',
    '    at appendLedgerRecord (http://127.0.0.1:8123/dist/app.buildA.js:12:22)'
  ].join('\n');
  const frames = M.parseStack(stack);
  assert.strictEqual(frames.length, 2);
  assert.strictEqual(frames[0].fn, 'calibrateCoordinate');
  assert.strictEqual(frames[0].file, 'http://127.0.0.1:8123/dist/app.buildA.js');
  assert.strictEqual(frames[0].line, 42);
  assert.strictEqual(frames[0].col, 25);
  assert.strictEqual(M.channelOfFile(frames[0].file), 'A');
  assert.strictEqual(M.channelOfFile(frames[1].file), 'A');
});

test('parseStack 兼容无函数名帧与 eval 嵌套括号帧', () => {
  const stack = [
    '    at http://127.0.0.1:8123/web/capture-a.html:12:20',
    '    at __zqColCalib (eval at <anonymous> (node:internal/1), <anonymous>:2:3)'
  ].join('\n');
  const frames = M.parseStack(stack);
  assert.strictEqual(frames.length, 2);
  assert.strictEqual(frames[0].fn, null);
  assert.strictEqual(frames[0].line, 12);
  assert.strictEqual(frames[0].col, 20);
  assert.strictEqual(frames[1].fn, '__zqColCalib');
  assert.strictEqual(frames[1].line, 2);
  assert.strictEqual(frames[1].col, 3);
});

test('parseStack 对空串/垃圾输入返回空数组而不是抛错', () => {
  assert.deepStrictEqual(M.parseStack(''), []);
  assert.deepStrictEqual(M.parseStack(null), []);
  assert.deepStrictEqual(M.parseStack('some random log line\nanother line\n'), []);
});

// ================================================================ G3 真实 V8 列级预言机
test('真实 Node V8 列约定探针给出已知约定', () => {
  assert.ok(['v8-1based', 'zero-based'].includes(columnConvention.convention));
  assert.ok(columnConvention.printedCol === 3 || columnConvention.printedCol === 2,
    '探针打印列应为 3(1-based) 或 2(0-based)，实际 ' + columnConvention.printedCol);
});

test('列级端到端预言机：真实 columnProbeCall 堆栈经双包映射后精确命中源 token', () => {
  const probe = LocationLabA.captureColumnProbe();
  assert.strictEqual(probe.threw, true);
  const frames = M.parseStack(probe.stack);
  const idx = frames.findIndex((f) => f.fn === 'columnProbeCall');
  assert.notStrictEqual(idx, -1, '真实堆栈应包含 columnProbeCall 帧:\n' + probe.stack);
  const expected = { buildId: pkgA.buildId, channel: 'A', fileChannel: 'A' };
  const opts = { frameIndex: idx, columnZeroBased: columnZeroBased };

  const ri = M.mapStackWithSourceMap(probe.stack, pkgA.sourceMap, expected, opts);
  const rp = M.mapStackWithSummary(probe.stack, pkgA.publicSummary, expected, opts);
  assert.ok(ri.ok, '内部包映射失败: ' + JSON.stringify(ri));
  assert.ok(rp.ok, '公开摘要映射失败: ' + JSON.stringify(rp));
  assert.strictEqual(ri.result.unit, 'src/shared/column-probe.js');
  assert.strictEqual(rp.result.unit, 'src/shared/column-probe.js');
  assert.strictEqual(ri.result.column, rp.result.column, '双包列坐标必须一致');

  const probeLines = unitLines(pkgA.sourceMap, 'src/shared/column-probe.js');
  const token = 'COLUMN_PROBE_TARGET_XYZ';
  const tokenLine1 = findLine1(probeLines, token); // 独立从源码定位调用行
  assert.notStrictEqual(tokenLine1, null, '探针源码应含 token 调用行');
  const tokenCol1 = probeLines[tokenLine1 - 1].indexOf(token) + 1; // 独立从源码计算列
  assert.strictEqual(ri.result.line, tokenLine1, '内部包应映射到探针调用行 ' + tokenLine1);
  assert.strictEqual(rp.result.line, tokenLine1, '公开摘要应映射到探针调用行 ' + tokenLine1);
  assert.strictEqual(tokenCol1, 10, '探针 token 在调用行的 1-based 列应为 10，实际 ' + tokenCol1);
  assert.strictEqual(rp.result.column, tokenCol1,
    '映射列 ' + rp.result.column + ' 应精确等于 token 起始列 ' + tokenCol1 +
    '（约定=' + columnConvention.convention + '，原始行=' + JSON.stringify(probeLines[tokenLine1 - 1]) + '）');
  assert.strictEqual(probeLines[tokenLine1 - 1].slice(rp.result.column - 1, rp.result.column - 1 + token.length), token);
});

// ================================================================ G4 构建 A 演示堆栈：双包一致 + 锚点
test('构建 A 真实演示堆栈：内部包与公开摘要对所有 bundle 帧给出一致位置', () => {
  const demo = LocationLabA.captureStack();
  assert.strictEqual(demo.threw, true);
  assert.strictEqual(demo.code, 'CALIB_OUT_OF_RANGE');
  assert.ok(demo.stack.includes('app.buildA.js'));
  const expected = { buildId: pkgA.buildId, channel: 'A', fileChannel: 'A' };
  const intResults = mapAllFor(demo.stack, pkgA.sourceMap, 'internal', expected);
  const pubResults = mapAllFor(demo.stack, pkgA.publicSummary, 'summary', expected);
  assert.ok(intResults.length >= 5, '应映射出至少 5 个 bundle 帧，实际 ' + intResults.length + '\n' + demo.stack);
  assert.strictEqual(intResults.length, pubResults.length, '双包映射帧数必须相同');
  for (let i = 0; i < intResults.length; i++) {
    const a = intResults[i], b = pubResults[i];
    assert.notStrictEqual(a.status, 'error', '内部包第 ' + i + ' 帧映射错误: ' + JSON.stringify(a));
    assert.notStrictEqual(b.status, 'error', '公开摘要第 ' + i + ' 帧映射错误: ' + JSON.stringify(b));
    assert.strictEqual(a.unit, b.unit, '帧' + i + ' 单元不一致');
    assert.strictEqual(a.line, b.line, '帧' + i + ' 行不一致');
    assert.strictEqual(a.column, b.column, '帧' + i + ' 列不一致');
    const lines = unitLines(pkgA.sourceMap, a.unit);
    assert.ok(a.line >= 1 && a.line <= lines.length, '映射行越界');
    const srcLine = lines[a.line - 1];
    assert.ok(a.column >= 1 && a.column <= srcLine.length + 1, '映射列越界');
    assert.ok(/\S/.test(srcLine[a.column - 1] || ''), '映射列应指向非空白字符: ' + a.unit + ':' + a.line + ':' + a.column);
  }
});

test('构建 A 关键调用链锚点行全部命中源码真实行', () => {
  const demo = LocationLabA.captureStack();
  const expected = { buildId: pkgA.buildId, channel: 'A', fileChannel: 'A' };
  const results = mapAllFor(demo.stack, pkgA.publicSummary, 'summary', expected);
  const anchorChecks = [
    { unit: 'src/units/calibration-core.js', needle: "super(message)", label: 'CalibrationFault 构造帧' },
    { unit: 'src/units/calibration-core.js', needle: "throw new CalibrationFault('CALIB_OUT_OF_RANGE'", label: '校准越界抛出帧' },
    { unit: 'src/units/ledger.js', needle: 'const calibrated = calibrateCoordinate(point);', label: '台账调用校准帧' },
    { unit: 'src/units/dispatch.js', needle: 'return appendLedgerRecord(request);', label: '分发调用台账帧' },
    { unit: 'src/units/entry.js', needle: 'return dispatchRequest(request);', label: '入口调用分发帧' },
    { unit: 'src/shared/lab-bootstrap.js', needle: 'const result = runLocationDemo(42);', label: '实验室捕获帧' }
  ];
  for (const ac of anchorChecks) {
    const lines = unitLines(pkgA.sourceMap, ac.unit);
    const expectedLine = findLine1(lines, ac.needle);
    assert.notStrictEqual(expectedLine, null, '源码中找不到锚点: ' + ac.unit + ' :: ' + ac.needle);
    const hit = results.some((r) => r.unit === ac.unit && r.line === expectedLine);
    assert.ok(hit, ac.label + ' 应映射到 ' + ac.unit + ':' + expectedLine + '，实际映射: ' +
      JSON.stringify(results.map((r) => r.unit + ':' + r.line + ':' + r.column)));
  }
});

// ================================================================ G5 构建 B 行号漂移与旧摘要失效
test('构建 B 同一逻辑帧的原始行号相对 A 发生平移', () => {
  const linesA = unitLines(pkgA.sourceMap, 'src/units/calibration-core.js');
  const linesB = unitLines(pkgB.sourceMap, 'src/units/calibration-core.js');
  const throwA = findLine1(linesA, "throw new CalibrationFault('CALIB_OUT_OF_RANGE'");
  const throwB = findLine1(linesB, "throw new CalibrationFault('CALIB_OUT_OF_RANGE'");
  assert.ok(throwA && throwB);
  assert.notStrictEqual(throwA, throwB, '构建 B 校准抛出行应与 A 不同（A=' + throwA + ' B=' + throwB + '）');
  assert.ok(throwB > throwA, '构建 B 因头部扩写，行号应下移');
  assert.notStrictEqual(pkgA.publicSummary.lines.length, pkgB.publicSummary.lines.length, '行表记录数应随源码变化');
});

test('构建 B 真实堆栈用 B 自己的双包正确映射且双包一致', () => {
  const demoB = LocationLabB.captureStack();
  assert.strictEqual(demoB.threw, true);
  assert.ok(demoB.stack.includes('app.buildB.js'));
  const expectedB = { buildId: pkgB.buildId, channel: 'B', fileChannel: 'B' };
  const ri = mapAllFor(demoB.stack, pkgB.sourceMap, 'internal', expectedB);
  const rp = mapAllFor(demoB.stack, pkgB.publicSummary, 'summary', expectedB);
  assert.strictEqual(ri.length, rp.length);
  for (let i = 0; i < ri.length; i++) {
    assert.notStrictEqual(ri[i].status, 'error', JSON.stringify(ri[i]));
    assert.notStrictEqual(rp[i].status, 'error', JSON.stringify(rp[i]));
    assert.deepStrictEqual([ri[i].unit, ri[i].line, ri[i].column], [rp[i].unit, rp[i].line, rp[i].column]);
  }
  const throwB = findLine1(unitLines(pkgB.sourceMap, 'src/units/calibration-core.js'),
    "throw new CalibrationFault('CALIB_OUT_OF_RANGE'");
  assert.ok(rp.some((r) => r.unit.endsWith('calibration-core.js') && r.line === throwB),
    'B 堆栈校准帧应落在新行号 ' + throwB);
});

test('旧摘要（buildA）映射新构建（buildB）堆栈必须被 buildId 指纹拒绝', () => {
  const demoB = LocationLabB.captureStack();
  const expectedB = { buildId: pkgB.buildId, channel: 'B', fileChannel: 'B' };
  const opts = { columnZeroBased: columnZeroBased };
  const r1 = M.mapStackWithSummary(demoB.stack, pkgA.publicSummary, expectedB, opts);
  assert.strictEqual(r1.ok, false);
  assert.strictEqual(r1.code, 'BUILD_MISMATCH');
  const r2 = M.mapStackWithSourceMap(demoB.stack, pkgA.sourceMap, expectedB, opts);
  assert.strictEqual(r2.ok, false);
  assert.strictEqual(r2.code, 'BUILD_MISMATCH');

  const cache = M.createSummaryCache();
  cache.put(pkgA.publicSummary);
  const rc = cache.mapStack(demoB.stack, expectedB, opts);
  assert.strictEqual(rc.ok, false);
  assert.strictEqual(rc.code, 'NO_SUMMARY', '缓存中只有 A 摘要时不得用 A 摘要冒充 B');
  cache.put(pkgB.publicSummary);
  const rc2 = cache.mapStack(demoB.stack, expectedB, opts);
  assert.ok(rc2.ok, '装入 B 摘要后应映射成功: ' + JSON.stringify(rc2));
  assert.strictEqual(rc2.result.buildId, pkgB.buildId);
});

test('即使绕过指纹校验，A 行表映射 B 堆栈也会得到错误行（证明失效机制必要）', () => {
  const demoB = LocationLabB.captureStack();
  const frames = M.parseStack(demoB.stack);
  const idx = frames.findIndex((f) => f.fn === 'calibrateCoordinate');
  assert.notStrictEqual(idx, -1);
  const opts = { frameIndex: idx, columnZeroBased: columnZeroBased };
  // 故意不传 expected，模拟“旧摘要被沿用”的错误用法
  const rogue = M.mapStackWithSummary(demoB.stack, pkgA.publicSummary, {}, opts);
  const correctLineB = findLine1(unitLines(pkgB.sourceMap, 'src/units/calibration-core.js'),
    "throw new CalibrationFault('CALIB_OUT_OF_RANGE'");
  if (rogue.ok) {
    assert.notStrictEqual(rogue.result.line, correctLineB,
      '跨构建沿用旧行表不应得到 B 的正确行号（实际得到 ' + rogue.result.line + '）');
  } else {
    assert.ok(['NO_GENERATED_LINE', 'BAD_SUMMARY'].includes(rogue.code), '跨构建行错位应表现为无记录或格式错误');
  }
});

// ================================================================ G6 公开摘要大小与数据最小化
test('两个公开摘要均为合法 location-summary/1 且字节数 <= 2048', () => {
  for (const p of [pkgA, pkgB]) {
    const raw = fs.readFileSync(path.join(ROOT, 'dist/public', 'public-summary.' + p.cfg.label + '.json'), 'utf8');
    const bytes = M.byteLength(raw);
    assert.ok(bytes <= M.PUBLIC_SUMMARY_MAX_BYTES, p.cfg.label + ' 摘要 ' + bytes + 'B 超过 2048');
    assert.strictEqual(p.publicSummary.format, 'location-summary/1');
    assert.ok(p.publicSummary.lines.every((r) => Array.isArray(r) && r.length === 3 && r.every(Number.isInteger)));
    assert.ok(!('sourcesContent' in p.publicSummary));
    assert.ok(!('sources' in p.publicSummary), '公开摘要不得携带 sources 原文数组');
    console.log('    公开摘要 ' + p.cfg.label + ' = ' + bytes + ' B（上限 2048），记录 ' + p.publicSummary.lines.length + ' 条');
  }
});

test('公开摘要与 dist/public 全目录不含任何校准原文标记或中文校准段落', () => {
  const tokensA = sensitiveTokensForCalibration('A');
  const tokensB = sensitiveTokensForCalibration('B');
  const tokens = Array.from(new Set(tokensA.concat(tokensB)));
  assert.ok(tokens.some((t) => t.includes('CALIB_ORIGINAL_TEXT_MARKER')), '敏感词表应包含校准标记');

  function walk(dir, out) {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const abs = path.join(dir, ent.name);
      if (ent.isDirectory()) walk(abs, out);
      else if (/\.(json|txt|js|html|map)$/.test(ent.name)) out.push(abs);
    }
    return out;
  }
  const files = walk(path.join(ROOT, 'dist', 'public'), []);
  assert.ok(files.length >= 4); // 两个摘要 + 两个 manifest
  for (const f of files) {
    const text = fs.readFileSync(f, 'utf8');
    const hit = findSensitiveHit(text, tokens);
    assert.strictEqual(hit, null, path.relative(ROOT, f) + ' 出现校准原文片段: ' + hit);
    assert.ok(!text.includes('sourcesContent'), path.relative(ROOT, f) + ' 不得出现 sourcesContent');
  }
});

test('阳性对照：7057 字节客户样例确实含校准原文，内部包也含（证明扫描有牙齿）', () => {
  const sampleRaw = fs.readFileSync(path.join(ROOT, 'fixtures', 'customer-sample-7057.json'), 'utf8');
  assert.strictEqual(M.byteLength(sampleRaw), TARGET_BYTES, '客户样例必须恰好 7057 字节');
  assert.ok(sampleRaw.includes('CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057'), '样例应能读出校准标记');
  assert.ok(sampleRaw.includes('【内部校准原文·第2段】'), '样例应能读出中文校准原文');
  assert.ok(sampleRaw.includes('sourcesContent'), '旧样例的泄漏载体是 sourcesContent');
  const internalA = fs.readFileSync(path.join(ROOT, 'dist/internal/location-package.buildA.json'), 'utf8');
  assert.ok(internalA.includes('CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057'), '内部包按设计包含校准原文');
  const hitInSample = findSensitiveHit(sampleRaw, sensitiveTokensForCalibration('A'));
  assert.ok(hitInSample, '扫描器必须能在 7057 样例中命中敏感片段，否则检测无效');
});

// ================================================================ G7 Chrome 真实浏览器夹具（若已捕获）
for (const key of ['A', 'B']) {
  const fixturePath = path.join(ROOT, 'fixtures', 'real-browser-stack.build' + key + '.json');
  if (!fs.existsSync(fixturePath)) {
    skip('Chrome 真实堆栈夹具 build' + key, '未运行 tools/capture-stack.js；Node V8 真实堆栈已在 G3-G5 覆盖');
    continue;
  }
  test('Chrome headless 真实堆栈 build' + key + '：双包映射、列预言机与构建隔离', () => {
    const fx = JSON.parse(fs.readFileSync(fixturePath, 'utf8'));
    const pkg = key === 'A' ? pkgA : pkgB;
    assert.strictEqual(fx.channel, key);
    assert.strictEqual(fx.buildId, pkg.buildId, 'Chrome 夹具 buildId 应与构建一致');
    const chromeZeroBased = fx.columnConvention && fx.columnConvention.convention === 'zero-based';
    assert.strictEqual(!!fx.columnConvention, true, '夹具应含 Chrome 列约定探针');
    assert.strictEqual(fx.columnConvention.convention, columnConvention.convention,
      'Chrome 与 Node V8 列约定应一致');
    const opts = { columnZeroBased: chromeZeroBased };
    const expected = { buildId: fx.buildId, channel: key, fileChannel: key };

    const ri = M.mapAllBundleFrames(fx.demo.stack, pkg.sourceMap, 'internal', expected, opts);
    const rp = M.mapAllBundleFrames(fx.demo.stack, pkg.publicSummary, 'summary', expected, opts);
    assert.ok(ri.length >= 5, 'Chrome 演示堆栈应映射多帧: ' + fx.demo.stack);
    assert.strictEqual(ri.length, rp.length);
    for (let i = 0; i < ri.length; i++) {
      assert.notStrictEqual(ri[i].status, 'error', JSON.stringify(ri[i]));
      assert.deepStrictEqual([ri[i].unit, ri[i].line, ri[i].column], [rp[i].unit, rp[i].line, rp[i].column]);
    }
    // Chrome 列探针精确 token 预言机
    const frames = M.parseStack(fx.columnProbeStack);
    const idx = frames.findIndex((f) => f.fn === 'columnProbeCall');
    assert.notStrictEqual(idx, -1, 'Chrome 列探针堆栈缺 columnProbeCall 帧');
    const pr = M.mapStackWithSummary(fx.columnProbeStack, pkg.publicSummary, expected,
      Object.assign({ frameIndex: idx }, opts));
    assert.ok(pr.ok, JSON.stringify(pr));
    const probeLines = unitLines(pkg.sourceMap, 'src/shared/column-probe.js');
    const token = 'COLUMN_PROBE_TARGET_XYZ';
    const tokenLine1 = findLine1(probeLines, token);
    const tokenCol1 = probeLines[tokenLine1 - 1].indexOf(token) + 1;
    assert.strictEqual(pr.result.line, tokenLine1, 'Chrome 探针应映射到调用行 ' + tokenLine1);
    assert.strictEqual(pr.result.column, tokenCol1, 'Chrome 堆栈列映射应精确命中 token（期望列 ' + tokenCol1 + '）');

    // 跨构建隔离：Chrome B 堆栈不得用 A 摘要
    if (key === 'B') {
      const stale = M.mapStackWithSummary(fx.demo.stack, pkgA.publicSummary,
        { buildId: fx.buildId, channel: 'B', fileChannel: 'B' }, opts);
      assert.strictEqual(stale.ok, false);
      assert.strictEqual(stale.code, 'BUILD_MISMATCH');
    }
  });
}

// ================================================================ G8 边界与错误输入
test('映射边界：空堆栈/错误格式/越界帧序号/坏摘要', () => {
  const expected = { buildId: pkgA.buildId };
  assert.strictEqual(M.mapStackWithSummary('', pkgA.publicSummary, expected).code, 'NO_FRAMES');
  assert.strictEqual(M.mapStackWithSummary('no stack here', pkgA.publicSummary, expected).code, 'NO_FRAMES');
  const oneFrame = '    at x (http://127.0.0.1/x.js:1:1)';
  const oor = M.mapStackWithSummary(oneFrame, pkgA.publicSummary, expected, { frameIndex: 9 });
  assert.strictEqual(oor.code, 'FRAME_INDEX_OOR');
  const bad = M.mapStackWithSummary(oneFrame, { format: 'nope' }, expected);
  assert.strictEqual(bad.code, 'BAD_SUMMARY');
  assert.strictEqual(M.checkBuildMatch(null, expected).ok, false);
  assert.strictEqual(M.checkBuildMatch({ buildId: 'x' }, { buildId: 'y' }).code, 'BUILD_MISMATCH');
  // 未知生成行（生成专用前置行/他文件行）
  const unknown = M.mapStackWithSummary('    at z (http://127.0.0.1/dist/app.buildA.js:2:1)',
    pkgA.publicSummary, { buildId: pkgA.buildId, channel: 'A' });
  assert.strictEqual(unknown.ok, false);
  assert.strictEqual(unknown.code, 'NO_GENERATED_LINE');
});

test('内部源图对无映射段位置返回 NO_MAPPING（防御性）', () => {
  // 第 1 行是构建前置注释行，mappings 中为空行，列 0 无段
  const r = M.mapStackWithSourceMap('    at x (http://127.0.0.1/dist/app.buildA.js:1:1)',
    pkgA.sourceMap, { buildId: pkgA.buildId, channel: 'A' });
  assert.strictEqual(r.ok, false);
  assert.ok(['NO_MAPPING', 'BUILD_MISMATCH'].includes(r.code));
});

// ================================================================ G9 性能
test('性能：重复映射真实堆栈 2000 次应在宽松阈值内完成', () => {
  const demo = LocationLabA.captureStack();
  const expected = { buildId: pkgA.buildId, channel: 'A', fileChannel: 'A' };
  const t0 = Date.now();
  let checksum = 0;
  for (let i = 0; i < 2000; i++) {
    const r = M.mapStackWithSummary(demo.stack, pkgA.publicSummary, expected,
      { columnZeroBased: columnZeroBased });
    assert.ok(r.ok);
    checksum += r.result.line + r.result.column;
  }
  const elapsed = Date.now() - t0;
  console.log('    2000 次摘要映射耗时 ' + elapsed + ' ms（checksum=' + checksum + '）');
  assert.ok(elapsed < 3000, '映射性能异常: ' + elapsed + 'ms');

  const t1 = Date.now();
  for (let i = 0; i < 500; i++) {
    const r = M.mapStackWithSourceMap(demo.stack, pkgA.sourceMap, expected,
      { columnZeroBased: columnZeroBased });
    assert.ok(r.ok);
  }
  const elapsedInternal = Date.now() - t1;
  console.log('    500 次 VLQ 源图映射耗时 ' + elapsedInternal + ' ms');
  assert.ok(elapsedInternal < 3000, '内部源图映射性能异常: ' + elapsedInternal + 'ms');
});

run().catch((e) => {
  console.error('测试 runner 异常:', e && e.stack ? e.stack : e);
  process.exit(1);
});
