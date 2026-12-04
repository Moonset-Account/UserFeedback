// 测试共用的本地合成数据与时间工具。
// 全部时间以 epoch 毫秒整数表示，h(n) = n 小时，避免时区与浮点干扰。

export const HOUR = 3600_000;
export const h = (hours) => hours * HOUR;

/**
 * 主场景资源树：
 *   db（根：数据库平台）
 *     ├─ mysql（产品）
 *     │    └─ m1（MySQL 实例）
 *     └─ pg（产品）
 *          └─ pg1（PG 实例）
 *   standalone（另一个根：独立节点，无任何费率）
 */
export const MAIN_RESOURCES = [
  { id: 'db', name: '数据库平台', parentId: null },
  { id: 'mysql', name: 'MySQL 产品', parentId: 'db' },
  { id: 'm1', name: 'MySQL 实例 1', parentId: 'mysql' },
  { id: 'pg', name: 'PostgreSQL 产品', parentId: 'db' },
  { id: 'pg1', name: 'PG 实例 1', parentId: 'pg' },
  { id: 'standalone', name: '独立节点', parentId: null },
];

/**
 * 主场景费率（故意乱序给出：高修订的 v2 排在低修订 v1 之前）：
 * - r-db-1：根层基线价 1.00，覆盖 [0,100)
 * - r-my-v1：mysql 层 rev1 价 5.00，[10,90)
 * - r-my-v2：mysql 层 rev2 价 6.00，[60,120)（与 v1 在 [60,90) 重叠，rev2 胜）
 * - r-m1-pause：m1 层显式暂停，[40,50)，截住向 mysql/db 的回退
 */
export const MAIN_RATES = [
  { id: 'r-db-1', resourceId: 'db', revision: 1, effectiveFrom: h(0), effectiveTo: h(100), price: '1.00' },
  { id: 'r-my-v2', resourceId: 'mysql', revision: 2, effectiveFrom: h(60), effectiveTo: h(120), price: '6.00' },
  { id: 'r-my-v1', resourceId: 'mysql', revision: 1, effectiveFrom: h(10), effectiveTo: h(90), price: '5.00' },
  { id: 'r-m1-pause', resourceId: 'm1', revision: 1, effectiveFrom: h(40), effectiveTo: h(50), kind: 'pause', reason: '计划性维护' },
];

/**
 * 主场景用量（故意乱序）：
 * - u1 m1 [0,100) qty100：覆盖回退、重叠竞争、暂停截停全部情形
 * - u2 pg1 [0,100) qty50：子层无费率，逐层回退到根 db
 * - u3 standalone [0,20) qty7：森林中无根费率 -> 完全未配置
 * - u4 pg1 [200,210) qty10：根费率已终止 -> 未配置
 * - u5 m1 [100,110) qty40：mysql rev2 仍覆盖（[60,120)）
 * - u6 m1 [95,105) qty20：整体落在 mysql rev2 区间
 */
export const MAIN_USAGES = [
  { id: 'u1', resourceId: 'm1', start: h(0), end: h(100), quantity: 100 },
  { id: 'u2', resourceId: 'pg1', start: h(0), end: h(100), quantity: 50 },
  { id: 'u3', resourceId: 'standalone', start: h(0), end: h(20), quantity: 7 },
  { id: 'u4', resourceId: 'pg1', start: h(200), end: h(210), quantity: 10 },
  { id: 'u5', resourceId: 'm1', start: h(100), end: h(110), quantity: 40 },
  { id: 'u6', resourceId: 'm1', start: h(95), end: h(105), quantity: 20 },
];

/** 深拷贝并打乱数组顺序（Fisher–Yates，使用确定性种子的简单 LCG）。 */
export function shuffled(items, seed = 42) {
  const arr = [...items];
  let s = seed >>> 0;
  const rand = () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
  for (let i = arr.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

/** 从结算结果中按 usageId 取结算。 */
export function byId(result, id) {
  const s = result.settlements.find((x) => x.usageId === id);
  if (!s) throw new Error(`结算结果中找不到用量 ${id}`);
  return s;
}

/** 把切片压缩成便于断言的元组：[起小时, 止小时, 状态, 来源rateId, 金额]。 */
export function sliceTuples(settlement) {
  return settlement.slices.map((sl) => [
    sl.start / HOUR,
    sl.end / HOUR,
    sl.status,
    sl.source ? sl.source.rateId : null,
    sl.amount,
  ]);
}
