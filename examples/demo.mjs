// 可运行的端到端演示：node examples/demo.mjs
// 使用本地合成数据，不访问网络、不依赖第三方包。
import { settleAll, IntervalBilling } from '../src/index.mjs';

const H = 3600_000;
const h = (n) => n * H;

const resources = [
  { id: 'db', name: '数据库平台', parentId: null },
  { id: 'mysql', name: 'MySQL 产品', parentId: 'db' },
  { id: 'm1', name: 'MySQL 实例 1', parentId: 'mysql' },
  { id: 'pg1', name: 'PostgreSQL 实例 1', parentId: 'db' },
];

// 故意乱序：高修订 v2 排在低修订 v1 前面
const rates = [
  { id: 'r-db-1', resourceId: 'db', revision: 1, effectiveFrom: h(0), effectiveTo: h(100), price: '1.00' },
  { id: 'r-my-v2', resourceId: 'mysql', revision: 2, effectiveFrom: h(60), effectiveTo: h(120), price: '6.00' },
  { id: 'r-my-v1', resourceId: 'mysql', revision: 1, effectiveFrom: h(10), effectiveTo: h(90), price: '5.00' },
  { id: 'r-m1-pause', resourceId: 'm1', revision: 1, effectiveFrom: h(40), effectiveTo: h(50), kind: 'pause', reason: '维护窗口' },
];

const usages = [
  { id: 'u1', resourceId: 'm1', start: h(0), end: h(100), quantity: 100 },
  { id: 'u2', resourceId: 'pg1', start: h(0), end: h(100), quantity: 50 },
];

function printSettlement(s) {
  console.log(`\n用量 ${s.usageId}（资源 ${s.resourcePath.map((n) => n.name).join(' / ')}）`);
  console.log(`  区间 ${new Date(s.start).toISOString()} ~ ${new Date(s.end).toISOString()}，总量 ${s.quantity}`);
  for (const sl of s.slices) {
    const range = `[${(sl.start / H).toFixed(0)}h, ${(sl.end / H).toFixed(0)}h)`;
    const src = sl.source
      ? `${sl.source.layerId}#${sl.source.rateId}(rev${sl.source.revision}${sl.source.kind === 'pause' ? ',暂停' : ''})`
      : '无配置';
    console.log(
      `  ${range.padEnd(12)} ${sl.status.padEnd(12)} 来源=${src.padEnd(34)} 分摊量=${sl.quantity} 金额=${sl.amount}`,
    );
  }
  console.log(`  合计金额：${s.totalAmount}（精确口径 ${s.totalAmountExact}）  计数 ${JSON.stringify(s.counts)}`);
}

console.log('=== 1) settleAll 全量结算（输入乱序）===');
const result = settleAll({ resources, rates, usages });
for (const s of result.settlements) printSettlement(s);
console.log('\n总计：', JSON.stringify(result.totals, null, 2));

console.log('\n=== 2) IntervalBilling 事后插入父层历史修订，只重取受影响切片 ===');
const engine = new IntervalBilling({ resources, rates: [
  { id: 'r-db-1', resourceId: 'db', revision: 1, effectiveFrom: h(0), effectiveTo: h(100), price: '1.00' },
  { id: 'r-my-v1', resourceId: 'mysql', revision: 1, effectiveFrom: h(20), effectiveTo: h(80), price: '5.00' },
], usages: [{ id: 'uC', resourceId: 'm1', start: h(0), end: h(100), quantity: 100 }] });
engine.settle();
console.log('插入前 uC：');
printSettlement(engine.getSettlement('uC'));

const resp = engine.insertRateVersion({
  id: 'r-db-hist-rev2',
  resourceId: 'db',
  revision: 2,
  effectiveFrom: h(10),
  effectiveTo: h(90),
  price: '2.00',
  reason: '补录历史调价',
});
console.log(`\n插入 r-db-hist-rev2 后：候选用量 ${resp.candidateUsageIds}，实际受影响 ${resp.affectedUsageIds}`);
console.log(`本次只返回 ${resp.affectedSlices.length} 条变化切片：`);
for (const sl of resp.affectedSlices) {
  console.log(`  [${sl.start / H}h, ${sl.end / H}h) ${sl.status} <- ${sl.source.rateId}(${sl.source.layerId}) 金额=${sl.amount}`);
}
console.log('插入后 uC 完整切片链（注意 [20h,80h) 被子层 r-my-v1 盖住，未出现在受影响列表）：');
printSettlement(engine.getSettlement('uC'));

console.log('\n演示完成。');
