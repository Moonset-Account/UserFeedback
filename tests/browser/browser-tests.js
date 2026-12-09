/*
 * browser-tests.js
 * 真实 DOM 环境测试：渲染实际表单控件后断言收集、抑制、顺序与交互行为。
 * 结果同时渲染到页面并写入 window.__browserTestResult（供 headless 读取）。
 */

import { createApp } from '../../js/app.js';
import {
  buildReceiptFromModel,
  pairsEqual,
  encodeFormUrlEncoded,
  parseFormUrlEncoded,
  containsAny,
  REASON
} from '../../js/receipt-core.js';
import { collectReceiptFromDom } from '../../js/dom-collector.js';
import {
  makeEdgeDataset,
  makeDataset,
  collectInternalSentinels,
  EDGE_EXPECTED_PAIRS,
  EDGE_LEAK_NEEDLES
} from '../../js/synthetic-data.js';

const results = [];

function check(name, fn) {
  try {
    const detail = fn();
    results.push({ name, pass: true, detail: detail || '通过' });
  } catch (err) {
    results.push({ name, pass: false, detail: err && err.stack ? err.stack : String(err) });
  }
}

function assert(cond, message) {
  if (!cond) throw new Error(message || '断言失败');
}

const root = document.getElementById('app');
const app = createApp(root);
app.render();

function domReceipt() {
  return collectReceiptFromDom(app.getFormRoot());
}

/* 1. 边界夹具：模型层精确顺序断言 */
check('边界夹具：模型回执与期望键值对顺序完全一致（含重复值）', () => {
  app.loadDataset('edge');
  const receipt = buildReceiptFromModel(app.getDataset().groups);
  assert(pairsEqual(receipt.pairs, EDGE_EXPECTED_PAIRS),
    `实际：${JSON.stringify(receipt.pairs)}`);
  assert(receipt.pairs.length === EDGE_EXPECTED_PAIRS.length, '长度不符');
});

/* 2. 边界夹具：DOM 层与模型层一致 */
check('边界夹具：真实 DOM 收集结果与模型层完全一致', () => {
  const model = buildReceiptFromModel(app.getDataset().groups);
  const dom = domReceipt();
  assert(pairsEqual(dom.pairs, model.pairs),
    `DOM：${JSON.stringify(dom.pairs)}`);
  assert(dom.stats.internalItemsInReceipt === 0, '内部项计数必须为零');
});

/* 3. 泄漏扫描：所有内部哨兵与禁用值均不出现在两种载荷中 */
check('边界夹具：urlencoded 与 JSON 载荷无任何内部/禁用值泄漏', () => {
  const receipt = buildReceiptFromModel(app.getDataset().groups);
  const urlBody = encodeFormUrlEncoded(receipt.pairs);
  const jsonBody = JSON.stringify(receipt.pairs);
  for (const needle of EDGE_LEAK_NEEDLES) {
    assert(!containsAny(urlBody, [needle]), `urlencoded 泄漏：${needle}`);
    assert(!containsAny(jsonBody, [needle]), `json 泄漏：${needle}`);
  }
});

/* 4. 抑制原因齐全且不含被抑制的值 */
check('边界夹具：抑制明细覆盖全部原因且不记录被抑制的值', () => {
  const receipt = buildReceiptFromModel(app.getDataset().groups);
  const reasons = new Set(receipt.suppressed.map((s) => s.reason));
  for (const r of [REASON.INTERNAL, REASON.DISABLED_FIELDSET,
    REASON.ENTRY_DISABLED, REASON.UNCHECKED, REASON.EMPTY_VALUE]) {
    assert(reasons.has(r), `缺少抑制原因：${r}`);
  }
  const serialized = JSON.stringify(receipt.suppressed);
  for (const needle of EDGE_LEAK_NEEDLES) {
    assert(serialized.indexOf(needle) === -1, `抑制明细泄漏值：${needle}`);
  }
});

/* 5. disabled fieldset：原生 disabled 级联与 legend 豁免 */
check('禁用字段组：fieldset 内控件原生 disabled，legend 内获准输入可外发', () => {
  const form = app.getFormRoot();
  const fieldset = form.querySelector('fieldset[disabled]');
  assert(!!fieldset, '应存在 disabled fieldset');
  const trapped = fieldset.querySelector('input[name="d.trapped_text"]');
  assert(trapped.disabled === true, 'fieldset 内输入应被原生禁用');
  const legendInput = fieldset.querySelector('legend input[name="d.legend_pub"]');
  assert(!!legendInput, 'legend 内应存在获准输入');
  assert(legendInput.disabled === false, 'legend 内输入不应被禁用');
  const dom = domReceipt();
  const hit = dom.pairs.find((p) => p.key === 'd.legend_pub' && p.value === 'legend-ok');
  assert(!!hit, 'legend 获准输入必须进入回执');
  assert(!dom.pairs.some((p) => p.key === 'd.trapped_text'), '禁用字段不得进入回执');
});

/* 6. 32 组：每组内部哨兵均零泄漏，内部项计数为零 */
check('32 组字段：公开回执无内部哨兵泄漏，内部项计数为零，重复值保留', () => {
  app.loadDataset('d32');
  const dataset = app.getDataset();
  assert(dataset.groups.length === 32, '应渲染 32 个字段组');
  const receipt = buildReceiptFromModel(dataset.groups);
  const dom = domReceipt();
  assert(pairsEqual(dom.pairs, receipt.pairs), 'DOM 与模型不一致');
  assert(receipt.stats.internalItemsInReceipt === 0, '内部项计数必须为零');

  const needles = collectInternalSentinels(dataset);
  const urlBody = encodeFormUrlEncoded(receipt.pairs);
  const jsonBody = JSON.stringify(receipt.pairs);
  let leaked = 0;
  for (const needle of needles) {
    if (containsAny(urlBody, [needle]) || containsAny(jsonBody, [needle])) leaked += 1;
  }
  assert(leaked === 0, `发现 ${leaked} 个内部哨兵泄漏（共 ${needles.length} 个哨兵）`);

  // 前 31 组各有两个选中的重复 checkbox；末组在禁用字段组内，被正确抑制。
  const dupPairs = receipt.pairs.filter((p) => /^dup-/.test(p.value));
  assert(dupPairs.length >= 31 * 2, `重复值数量异常：${dupPairs.length}`);
});

/* 7. 录入开关：关闭后公开字段全部退出回执，内部字段依然不泄漏 */
check('32 组：关闭录入状态后公开字段零外发，重新开启后恢复', () => {
  app.loadDataset('d32');
  app.setEntryEnabled(false);
  let receipt = buildReceiptFromModel(app.getDataset().groups);
  // legend 豁免字段同样是公开字段，受录入开关约束。
  assert(receipt.pairs.length === 0,
    `录入关闭后仍有 ${receipt.pairs.length} 个键值对外发`);
  const domOff = domReceipt();
  // DOM 层：fieldset 内控件报告 disabled-fieldset；其余公开控件报告 entry-disabled。
  assert(domOff.pairs.length === 0, 'DOM 在录入关闭后仍外发数据');

  app.setEntryEnabled(true);
  receipt = buildReceiptFromModel(app.getDataset().groups);
  assert(receipt.pairs.length > 0, '重新开启录入后应恢复外发');
  assert(receipt.stats.internalItemsInReceipt === 0, '恢复后内部项计数仍须为零');
});

/* 8. 45 组切换：规模扩展后零泄漏、顺序保持、重复值不少 */
check('切换 45 组：零泄漏、DOM/模型顺序一致、重复值完整', () => {
  app.loadDataset('d45');
  const dataset = app.getDataset();
  assert(dataset.groups.length === 45, '应渲染 45 个字段组');
  const receipt = buildReceiptFromModel(dataset.groups);
  const dom = domReceipt();
  assert(pairsEqual(dom.pairs, receipt.pairs), '45 组 DOM 与模型不一致');
  const needles = collectInternalSentinels(dataset);
  const body = encodeFormUrlEncoded(receipt.pairs) + JSON.stringify(receipt.pairs);
  for (const needle of needles) {
    assert(!containsAny(body, [needle]), `45 组泄漏：${needle}`);
  }
  const dupCount = receipt.pairs.filter((p) => /^dup-/.test(p.value)).length;
  assert(dupCount >= 44 * 2, `45 组重复值缺失：${dupCount}`);
  assert(receipt.stats.internalItemsInReceipt === 0, '内部项计数必须为零');
});

/* 9. 32→45→32 反复切换：状态不串扰、重复值不少 */
check('反复切换 32/45 组：数据集隔离，重复值与零泄漏保持不变', () => {
  app.loadDataset('d32');
  const r32a = buildReceiptFromModel(app.getDataset().groups);
  app.loadDataset('d45');
  const r45 = buildReceiptFromModel(app.getDataset().groups);
  app.loadDataset('d32');
  const r32b = buildReceiptFromModel(app.getDataset().groups);
  assert(pairsEqual(r32a.pairs, r32b.pairs), '切回 32 组后回执应与首次一致');
  assert(r45.pairs.length > r32a.pairs.length, '45 组键值对应多于 32 组');
  assert(r32b.stats.internalItemsInReceipt === 0, '内部项计数必须为零');
});

/* 10. urlencoded 往返：服务端读回顺序、重复键、特殊字符 */
check('urlencoded 往返：服务端按原顺序读回，重复键与特殊字符无损', () => {
  app.loadDataset('edge');
  const receipt = buildReceiptFromModel(app.getDataset().groups);
  const body = encodeFormUrlEncoded(receipt.pairs);
  const readback = parseFormUrlEncoded(body);
  assert(pairsEqual(readback, receipt.pairs), '读回顺序或内容不一致');

  const special = [
    { key: 'a.b', value: '  前后空格  ' },
    { key: 'a.b', value: 'a+b=c&d=e' },
    { key: '中文键', value: '中文=值%100' },
    { key: 'nl', value: '换行\n第二行' }
  ];
  const specialBody = encodeFormUrlEncoded(special);
  const specialBack = parseFormUrlEncoded(specialBody);
  assert(pairsEqual(specialBack, special),
    `特殊字符往返失败：${JSON.stringify(specialBack)}`);
});

/* 11. 模拟外发全链路：transmit 读回一致且无泄漏 */
check('模拟外发：transmit 全链路读回一致、哨兵零泄漏、统计为零', () => {
  app.loadDataset('d32');
  const record = app.transmit();
  assert(record.leaked === false, '外发载荷出现泄漏');
  assert(record.pairCount === record.readbackCount, '读回键值对数不一致');
  const parsed = JSON.parse(record.jsonBody);
  assert(parsed.stats.internalItemsInReceipt === 0, 'JSON 回执内部项计数必须为零');
  assert(Array.isArray(parsed.pairs), 'pairs 必须为有序数组');
});

/* 12. 隐藏内部字段门禁 */
check('隐藏内部字段：hidden internal 永不进入回执', () => {
  app.loadDataset('edge');
  const dom = domReceipt();
  assert(!dom.pairs.some((p) => p.key === 'system.internal_hidden'),
    '隐藏内部字段泄漏到回执');
  const body = encodeFormUrlEncoded(dom.pairs);
  assert(body.indexOf('HIDDEN_INTERNAL_NEVER_LEAK') === -1, '隐藏内部值出现在载荷中');
});

/* 渲染结果 */
const summary = document.getElementById('summary');
const list = document.getElementById('results');
const passed = results.filter((r) => r.pass).length;
const failed = results.length - passed;
summary.textContent = `共 ${results.length} 项：通过 ${passed}，失败 ${failed}`;
summary.style.color = failed ? 'var(--bad)' : 'var(--ok)';

for (const r of results) {
  const card = document.createElement('div');
  card.className = `test-case test-case--${r.pass ? 'pass' : 'fail'}`;
  const name = document.createElement('div');
  name.className = 'test-case__name';
  name.textContent = `${r.pass ? '✔' : '✘'} ${r.name}`;
  const detail = document.createElement('div');
  detail.className = 'test-case__detail';
  detail.textContent = r.detail;
  card.appendChild(name);
  card.appendChild(detail);
  list.appendChild(card);
}

window.__browserTestResult = {
  total: results.length,
  passed,
  failed,
  results
};
window.__browserTestDone = true;
