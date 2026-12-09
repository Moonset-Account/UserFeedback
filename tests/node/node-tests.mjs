/*
 * node-tests.mjs
 * 纯 Node 核心测试：无第三方依赖，覆盖正常/边界条件、32/45 组规模、往返与性能。
 * 运行：node tests/node/node-tests.mjs
 */

import {
  buildReceiptFromModel,
  collectField,
  encodeFormUrlEncoded,
  parseFormUrlEncoded,
  encodeJsonReceipt,
  parseJsonReceipt,
  pairsEqual,
  containsAny,
  REASON
} from '../../js/receipt-core.js';
import {
  makeDataset,
  makeEdgeDataset,
  collectInternalSentinels,
  EDGE_EXPECTED_PAIRS,
  EDGE_LEAK_NEEDLES
} from '../../js/synthetic-data.js';

let passed = 0;
let failed = 0;
const failures = [];

function test(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`  ✔ ${name}`);
  } catch (err) {
    failed += 1;
    failures.push({ name, err });
    console.log(`  ✘ ${name}\n      ${err.message}`);
  }
}

function assert(cond, message) {
  if (!cond) throw new Error(message || '断言失败');
}

function assertEqual(actual, expected, message) {
  if (actual !== expected) {
    throw new Error(`${message || '值不相等'}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
}

console.log('\n[1] 边界夹具：精确顺序与抑制规则');

test('边界回执键值对与期望顺序完全一致（含重复值）', () => {
  const ds = makeEdgeDataset();
  const receipt = buildReceiptFromModel(ds.groups);
  assert(pairsEqual(receipt.pairs, EDGE_EXPECTED_PAIRS),
    `实际：${JSON.stringify(receipt.pairs, null, 0)}`);
  assertEqual(receipt.pairs.length, EDGE_EXPECTED_PAIRS.length, '键值对数量');
});

test('内部/禁用/录入关闭/未勾选/空值 五类抑制原因齐全', () => {
  const ds = makeEdgeDataset();
  const receipt = buildReceiptFromModel(ds.groups);
  const reasons = new Set(receipt.suppressed.map((s) => s.reason));
  for (const r of [REASON.INTERNAL, REASON.DISABLED_FIELDSET,
    REASON.ENTRY_DISABLED, REASON.UNCHECKED, REASON.EMPTY_VALUE]) {
    assert(reasons.has(r), `缺少抑制原因 ${r}`);
  }
});

test('抑制明细不包含任何被抑制的值（数据最小化）', () => {
  const ds = makeEdgeDataset();
  const receipt = buildReceiptFromModel(ds.groups);
  const text = JSON.stringify(receipt.suppressed);
  for (const needle of EDGE_LEAK_NEEDLES) {
    assert(text.indexOf(needle) === -1, `抑制明细泄漏：${needle}`);
  }
  assert(!('value' in receipt.suppressed[0]), '抑制记录不得携带 value 字段');
});

test('回执内内部项计数恒为零', () => {
  const ds = makeEdgeDataset();
  const receipt = buildReceiptFromModel(ds.groups);
  assertEqual(receipt.stats.internalItemsInReceipt, 0, 'internalItemsInReceipt');
});

test('重复 checkbox 值全部保留且保持 DOM 顺序', () => {
  const ds = makeEdgeDataset();
  const receipt = buildReceiptFromModel(ds.groups);
  const dups = receipt.pairs.filter((p) => p.key === 'e.checks' && p.value === 'dup');
  assertEqual(dups.length, 2, 'dup 应出现两次');
  const checks = receipt.pairs.filter((p) => p.key === 'e.checks');
  assertEqual(checks[0].value, 'dup');
  assertEqual(checks[1].value, 'dup');
  assertEqual(checks[2].value, 'uniq');
});

test('纯空白文本是真实输入必须外发，空字符串不外发', () => {
  const ds = makeEdgeDataset();
  const receipt = buildReceiptFromModel(ds.groups);
  assert(!!receipt.pairs.find((p) => p.key === 'e.blank_text' && p.value === '   '),
    '空白文本缺失');
  assert(!receipt.pairs.some((p) => p.key === 'e.empty_text'), '空文本不应外发');
});

test('legend 豁免输入可外发，同组内部字段与 fieldset 内字段拦截', () => {
  const ds = makeEdgeDataset();
  const receipt = buildReceiptFromModel(ds.groups);
  assert(!!receipt.pairs.find((p) => p.key === 'd.legend_pub'), 'legend 公开字段缺失');
  assert(!receipt.pairs.some((p) => p.key === 'd.legend_internal'), 'legend 内部字段泄漏');
  assert(!receipt.pairs.some((p) => p.key === 'd.trapped_text'), 'fieldset 禁用字段泄漏');
  assert(!receipt.pairs.some((p) => p.key === 'd.trapped_checks'), 'fieldset 禁用多选泄漏');
});

test('单选选中内部选项时整键抑制，不产生任何键值对', () => {
  const ds = makeEdgeDataset();
  const receipt = buildReceiptFromModel(ds.groups);
  assert(!receipt.pairs.some((p) => p.key === 'e.radio_internal'),
    '内部 radio 选项泄漏');
});

console.log('\n[2] 序列化与服务端读回模拟');

test('urlencoded 往返保留顺序、重复键与特殊字符', () => {
  const pairs = [
    { key: 'k.1', value: 'dup' },
    { key: 'k.1', value: 'dup' },
    { key: 'spaced key', value: '  前后空格  ' },
    { key: 'symbols', value: 'a+b=c&d=e' },
    { key: '中文键', value: '中文=值%100' },
    { key: 'nl', value: '换行\n第二行' }
  ];
  const body = encodeFormUrlEncoded(pairs);
  const back = parseFormUrlEncoded(body);
  assert(pairsEqual(back, pairs), `往返不一致：${JSON.stringify(back)}`);
});

test('空回执编码为空字符串，解析回空数组', () => {
  assertEqual(encodeFormUrlEncoded([]), '');
  assertEqual(parseFormUrlEncoded('').length, 0);
});

test('JSON 回执可解析、内部项计数为零且无内部值', () => {
  const ds = makeEdgeDataset();
  const receipt = buildReceiptFromModel(ds.groups);
  const text = encodeJsonReceipt(receipt, { datasetId: ds.id });
  const parsed = parseJsonReceipt(text);
  assertEqual(parsed.stats.internalItemsInReceipt, 0);
  assert(pairsEqual(parsed.pairs, receipt.pairs), 'JSON pairs 顺序不一致');
  for (const needle of EDGE_LEAK_NEEDLES) {
    assert(text.indexOf(needle) === -1, `JSON 泄漏：${needle}`);
  }
});

test('非法 JSON 回执格式被拒绝', () => {
  let threw = false;
  try {
    parseJsonReceipt(JSON.stringify({ format: 'something-else', pairs: [] }));
  } catch (_) {
    threw = true;
  }
  assert(threw, '非法格式未被拒绝');
});

console.log('\n[3] 32 组 / 45 组规模与题面计数');

for (const n of [32, 45]) {
  test(`${n} 组：每组内部哨兵在两种载荷中零泄漏`, () => {
    const ds = makeDataset(n, { withDisabledFieldset: true });
    const receipt = buildReceiptFromModel(ds.groups);
    const needles = collectInternalSentinels(ds);
    assert(needles.length >= n, `哨兵数量异常：${needles.length}`);
    const urlBody = encodeFormUrlEncoded(receipt.pairs);
    const jsonBody = encodeJsonReceipt(receipt, { datasetId: ds.id });
    for (const needle of needles) {
      assert(!containsAny(urlBody, [needle]), `urlencoded 泄漏：${needle}`);
      assert(!containsAny(jsonBody, [needle]), `json 泄漏：${needle}`);
    }
  });

  test(`${n} 组：重复 checkbox 值成对保留，数量不少于 ${(n - 1) * 2}（末组在禁用字段组内）`, () => {
    const ds = makeDataset(n, { withDisabledFieldset: true });
    const receipt = buildReceiptFromModel(ds.groups);
    const dupCount = receipt.pairs.filter((p) => /^dup-/.test(p.value)).length;
    assert(dupCount >= (n - 1) * 2, `重复值数量 ${dupCount} < ${(n - 1) * 2}`);
  });

  test(`${n} 组：内部项计数为零，被抑制内部项仅计数不留值`, () => {
    const ds = makeDataset(n, { withDisabledFieldset: true });
    const receipt = buildReceiptFromModel(ds.groups);
    assertEqual(receipt.stats.internalItemsInReceipt, 0);
    assert(receipt.stats.suppressedInternalCount >= n, '被抑制内部项计数异常');
    const serialized = JSON.stringify(receipt.suppressed);
    for (const needle of collectInternalSentinels(ds)) {
      assert(serialized.indexOf(needle) === -1, '抑制结构出现内部值');
    }
  });

  test(`${n} 组：服务端读回与发送顺序逐键逐值一致`, () => {
    const ds = makeDataset(n, { withDisabledFieldset: true });
    const receipt = buildReceiptFromModel(ds.groups);
    const back = parseFormUrlEncoded(encodeFormUrlEncoded(receipt.pairs));
    assert(pairsEqual(back, receipt.pairs), '读回顺序不一致');
    assertEqual(back.length, receipt.pairs.length, '读回数量');
  });
}

test('32 组切换 45 组再切回：回执稳定且重复值不少', () => {
  const d32 = makeDataset(32, { withDisabledFieldset: true });
  const d45 = makeDataset(45, { withDisabledFieldset: true });
  const r32a = buildReceiptFromModel(d32.groups);
  const r45 = buildReceiptFromModel(d45.groups);
  const r32b = buildReceiptFromModel(makeDataset(32, { withDisabledFieldset: true }).groups);
  assert(pairsEqual(r32a.pairs, r32b.pairs), '同种子数据集回执应确定性一致');
  assert(r45.pairs.length > r32a.pairs.length, '45 组键值应更多');
  const dup32 = r32b.pairs.filter((p) => /^dup-/.test(p.value)).length;
  assert(dup32 >= 62, `32 组重复值不足：${dup32}`);
});

test('关闭全部录入：公开键值对归零，内部字段仍然不泄漏', () => {
  const ds = makeDataset(32, { withDisabledFieldset: true });
  for (const g of ds.groups) {
    for (const f of g.fields) {
      if (f.policy === 'public') f.entryEnabled = false;
    }
  }
  const receipt = buildReceiptFromModel(ds.groups);
  assertEqual(receipt.pairs.length, 0, '录入关闭后应无外发键值对');
  const body = encodeFormUrlEncoded(receipt.pairs) + encodeJsonReceipt(receipt);
  for (const needle of collectInternalSentinels(ds)) {
    assert(body.indexOf(needle) === -1, '录入关闭后内部值泄漏');
  }
});

test('legend 豁免字段受录入开关约束：关闭时同样零外发', () => {
  const ds = makeEdgeDataset();
  const legendField = ds.groups[1].fields.find((f) => f.key === 'd.legend_pub');
  assertEqual(legendField.legendAllowed, true, '夹具应包含 legend 豁免字段');
  legendField.entryEnabled = false;
  const receipt = buildReceiptFromModel(ds.groups);
  assert(!receipt.pairs.some((p) => p.key === 'd.legend_pub'),
    'legend 字段在录入关闭后不得外发');
  const reason = receipt.suppressed.find((s) => s.key === 'd.legend_pub');
  assertEqual(reason.reason, REASON.ENTRY_DISABLED, '抑制原因应为录入关闭');
});

test('legend 豁免不绕过内部策略：legend 内内部字段恒抑制', () => {
  const ds = makeEdgeDataset();
  const receipt = buildReceiptFromModel(ds.groups);
  assert(!receipt.pairs.some((p) => p.key === 'd.legend_internal'),
    'legend 内内部字段泄漏');
  const rec = receipt.suppressed.find((s) => s.key === 'd.legend_internal');
  assertEqual(rec.reason, REASON.INTERNAL);
});

console.log('\n[4] 朴素全量收集对照（演示缺陷与修复差异）');

test('朴素收集会泄漏全部内部哨兵，而本实现零泄漏', () => {
  const ds = makeDataset(32, { withDisabledFieldset: true });
  // 模拟“无策略门禁”的错误实现：把所有字段值都拼进载荷。
  const naiveLeak = [];
  for (const g of ds.groups) {
    for (const f of g.fields) {
      if (typeof f.value === 'string') naiveLeak.push(`${f.key}=${f.value}`);
      for (const o of f.options || []) {
        if (o.checked) naiveLeak.push(`${f.key}=${o.value}`);
      }
    }
  }
  const needles = collectInternalSentinels(ds);
  const naiveHits = needles.filter((n) => naiveLeak.join('&').indexOf(n) !== -1);
  assertEqual(naiveHits.length, needles.length, '朴素实现应泄漏全部哨兵（对照基线）');

  const receipt = buildReceiptFromModel(ds.groups);
  const safeBody = encodeFormUrlEncoded(receipt.pairs) + encodeJsonReceipt(receipt);
  const safeHits = needles.filter((n) => safeBody.indexOf(n) !== -1);
  assertEqual(safeHits.length, 0, '本实现必须零泄漏');
});

console.log('\n[5] 性能（本地合成数据，确定性计时）');

test('45 组模型收集 + 双序列化 + 读回平均耗时低于 20ms', () => {
  const ds = makeDataset(45, { withDisabledFieldset: true });
  const start = process.hrtime.bigint();
  const rounds = 50;
  let totalPairs = 0;
  for (let i = 0; i < rounds; i += 1) {
    const receipt = buildReceiptFromModel(ds.groups);
    const body = encodeFormUrlEncoded(receipt.pairs);
    encodeJsonReceipt(receipt);
    totalPairs += parseFormUrlEncoded(body).length;
  }
  const elapsedMs = Number(process.hrtime.bigint() - start) / 1e6;
  assert(totalPairs > 0, '计时过程应产生键值对');
  assert(elapsedMs / rounds < 20, `平均耗时 ${elapsedMs / rounds}ms 超过 20ms`);
  console.log(`      50 轮总耗时 ${elapsedMs.toFixed(2)}ms，平均 ${(elapsedMs / rounds).toFixed(3)}ms/轮`);
});

test('collectField 对未知类型默认拒绝（防御性默认）', () => {
  const bucket = [];
  const result = collectField({ key: 'x', kind: 'mystery', policy: 'public', entryEnabled: true }, bucket);
  assertEqual(result.pairs.length, 0);
  assertEqual(bucket[0].reason, REASON.INTERNAL);
});

console.log(`\n结果：${passed} 通过 / ${failed} 失败，共 ${passed + failed} 项\n`);
if (failed > 0) {
  for (const f of failures) {
    console.error(`失败：${f.name}\n${f.err.stack}\n`);
  }
  process.exit(1);
}
