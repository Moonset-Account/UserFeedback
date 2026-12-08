/*
 * 本地测试运行器（Node，无第三方依赖）：
 *   node tests/run-tests.mjs
 *
 * 覆盖：
 *   正常条件 —— 32 条诊断的分组计数、两个构建行号移动后仍归并、
 *              同消息同文件不同分支分别计数、45 条乱序重复记录、
 *              导出摘要 ≤ 1 KiB 且只含组与计数、顺序无关性。
 *   边界条件 —— 空输入、单条记录、非法记录、超长字段截断、
 *              非数组输入抛错、数据最小化（不泄漏原始字段）。
 */
import { createRequire } from 'module';

const require = createRequire(import.meta.url);
const G = require('../src/grouping.js');
const D = require('../data/sample-data.js');

let passed = 0;
let failed = 0;

function check(name, fn) {
  try {
    fn();
    passed++;
    console.log('  PASS  ' + name);
  } catch (err) {
    failed++;
    console.error('  FAIL  ' + name + '\n        ' + err.message);
  }
}

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function eq(actual, expected, msg) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  assert(a === e, (msg || 'not equal') + '\n        expected: ' + e + '\n        actual:   ' + a);
}

console.log('== 正常条件 ==');

check('32 条诊断聚成 6 个业务诊断点，每组计数精确', () => {
  const records = D.buildDataset32();
  assert(records.length === 32, '数据集应为 32 条，实际 ' + records.length);
  eq(G.buildSummary(records), D.expectedCounts32(), '分组计数与期望不一致');
  const total = G.buildSummary(records).reduce((s, r) => s + r[3], 0);
  assert(total === 32, '各组计数之和应为 32，实际 ' + total);
});

check('两个独立构建行号移动后，同一业务诊断仍聚成原来的点', () => {
  // 同一诊断点：build-a 在 120 行，build-b 移到 387 行。
  const a = { branch: 'payment-core', file: 'src/settle/clearing.js', message: 'clearing timeout after retry budget exhausted', build: 'build-a', line: 120, col: 3 };
  const b = { branch: 'payment-core', file: 'src/settle/clearing.js', message: 'clearing timeout after retry budget exhausted', build: 'build-b', line: 387, col: 41 };
  const rows = G.buildSummary([a, b]);
  eq(rows, [['payment-core', 'src/settle/clearing.js', 'clearing timeout after retry budget exhausted', 2]],
    '行号不同的同一诊断应归并为一组且计数为 2');
});

check('相同消息文字、同名文件但不同业务分支分别计数', () => {
  const rows = G.buildSummary(D.buildDataset32());
  const sameMsgFile = rows.filter(r =>
    r[1] === 'src/settle/clearing.js' && r[2] === 'clearing timeout after retry budget exhausted');
  assert(sameMsgFile.length === 2, '同消息同文件应分成 2 组（按分支），实际 ' + sameMsgFile.length);
  const branches = sameMsgFile.map(r => r[0]).sort();
  eq(branches, ['order-flow', 'payment-core'], '两组应分属 order-flow 与 payment-core');
  eq(sameMsgFile.map(r => r[3]).sort((x, y) => x - y), [4, 7], '两组计数应为 4 与 7');
});

check('45 条乱序重复记录：分组与计数同样成立', () => {
  const records = D.buildDataset45();
  assert(records.length === 45, '数据集应为 45 条，实际 ' + records.length);
  eq(G.buildSummary(records), D.expectedCounts45(), '45 条乱序记录的分组计数与期望不一致');
});

check('导出摘要 ≤ 1 KiB（32 条与 45 条两个数据集）', () => {
  const s32 = G.byteLength(G.exportSummary(D.buildDataset32()));
  const s45 = G.byteLength(G.exportSummary(D.buildDataset45()));
  assert(s32 <= G.SUMMARY_BYTE_LIMIT, '32 条摘要 ' + s32 + ' 字节，超过 1 KiB');
  assert(s45 <= G.SUMMARY_BYTE_LIMIT, '45 条摘要 ' + s45 + ' 字节，超过 1 KiB');
  console.log('        （32 条摘要 ' + s32 + ' 字节；45 条摘要 ' + s45 + ' 字节）');
});

check('对照复现：朴素整包导出远超 1 KiB（故障形态）', () => {
  const naive = G.byteLength(JSON.stringify(D.buildDataset32()));
  assert(naive > 1024, '朴素导出应超过 1 KiB 才能复现故障，实际 ' + naive);
  console.log('        （朴素导出 ' + naive + ' 字节）');
});

check('摘要只含发生过的组及计数，结构为 [branch, file, message, count]', () => {
  const rows = JSON.parse(G.exportSummary(D.buildDataset32()));
  assert(Array.isArray(rows) && rows.length === 6, '摘要应为 6 行');
  rows.forEach(r => {
    assert(Array.isArray(r) && r.length === 4, '每行应为 4 元组');
    assert(typeof r[0] === 'string' && typeof r[1] === 'string' &&
           typeof r[2] === 'string' && Number.isInteger(r[3]) && r[3] > 0,
      '行结构应为 [string, string, string, 正整数]');
  });
});

check('回放顺序无关：多种重排后导出串逐字节一致', () => {
  const records = D.buildDataset45();
  const base = G.exportSummary(records);
  [1, 7, 42, 999, 20261209].forEach(seed => {
    const shuffled = D.shuffle(records, seed);
    assert(G.exportSummary(shuffled) === base, 'seed=' + seed + ' 的重排改变了导出结果');
  });
});

check('数据最小化：摘要不携带 stack/userId/ts/device/region', () => {
  const json = G.exportSummary(D.buildDataset32());
  ['userId', 'stack', 'device', 'region', '"ts"', 'build-a', 'build-b', 'u-100'].forEach(token => {
    assert(json.indexOf(token) === -1, '摘要泄漏了 token: ' + token);
  });
});

console.log('== 边界条件 ==');

check('空输入：0 组，摘要为 "[]"（2 字节，仍 ≤ 1 KiB）', () => {
  eq(G.buildSummary([]), [], '空输入应得到空摘要');
  const json = G.exportSummary([]);
  assert(json === '[]', '空输入导出应为 "[]"，实际 ' + json);
  assert(G.byteLength(json) <= G.SUMMARY_BYTE_LIMIT, '空摘要不应超限');
});

check('单条记录：1 组，计数为 1', () => {
  const rows = G.buildSummary([{ branch: 'b', file: 'f.js', message: 'm', line: 1 }]);
  eq(rows, [['b', 'f.js', 'm', 1]], '单条记录应聚成 1 组');
});

check('非法记录不崩溃：null / 数字 / 字符串 / 缺字段均归入兜底组', () => {
  const rows = G.buildSummary([null, undefined, 42, 'oops', {}, { branch: 'x' }]);
  const total = rows.reduce((s, r) => s + r[3], 0);
  assert(total === 6, '6 条非法/残缺记录都应被计数，实际 ' + total);
  // null/undefined/42/'oops'/{} 全部清洗为 ('','','')，应合并为一组计数 5
  const blank = rows.find(r => r[0] === '' && r[1] === '' && r[2] === '');
  assert(blank && blank[3] === 5, '空白组应计数 5，实际 ' + JSON.stringify(blank));
});

check('超长字段被截断到 ' + G.MAX_FIELD_LEN + ' 字符（防御性上限）', () => {
  const long = 'x'.repeat(G.MAX_FIELD_LEN + 500);
  const rec = G.sanitizeRecord({ branch: 'b', file: 'f', message: long });
  assert(rec.message.length === G.MAX_FIELD_LEN, 'message 应截断，实际 ' + rec.message.length);
});

check('非字符串字段被强制转换，多余字段被丢弃', () => {
  const rec = G.sanitizeRecord({ branch: 123, file: null, message: ['m'], evil: 'drop-me', line: 9 });
  eq(rec, { branch: '123', file: '', message: 'm' }, '清洗结果不符合预期');
  assert(!('evil' in rec) && !('line' in rec), '多余字段不应保留');
});

check('非数组输入抛出 TypeError', () => {
  let threw = false;
  try { G.groupRecords('not-an-array'); } catch (e) {
    threw = e instanceof TypeError;
  }
  assert(threw, '非数组输入应抛 TypeError');
});

check('字段含分隔符/引号不会造成分组键碰撞', () => {
  const r1 = { branch: 'a","b', file: 'f', message: 'm' };
  const r2 = { branch: 'a', file: 'b","f', message: 'm' };
  const rows = G.buildSummary([r1, r2]);
  assert(rows.length === 2, '构造的键碰撞样本应分成 2 组，实际 ' + rows.length);
});

console.log('\n结果：' + passed + ' 通过，' + failed + ' 失败');
process.exit(failed === 0 ? 0 : 1);
