import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { IntervalBilling, settleAll, sliceFingerprint } from '../src/index.mjs';
import { MAIN_RESOURCES, MAIN_RATES, MAIN_USAGES, shuffled, h } from './helpers.mjs';

const clone = (v) => JSON.parse(JSON.stringify(v));

describe('insertRateVersion：事后插入历史修订的定向重算', () => {
  // 树：R（根）下有 C、D 两个子层；X 是另一棵树的根。
  const resources = [
    { id: 'R', name: '根平台', parentId: null },
    { id: 'C', name: '产品C', parentId: 'R' },
    { id: 'D', name: '产品D', parentId: 'R' },
    { id: 'X', name: '无关根', parentId: null },
  ];
  const usages = [
    { id: 'uC', resourceId: 'C', start: h(0), end: h(100), quantity: 100 },
    { id: 'uD', resourceId: 'D', start: h(0), end: h(100), quantity: 100 },
    { id: 'uX', resourceId: 'X', start: h(0), end: h(100), quantity: 100 },
  ];
  const initialRates = [
    { id: 'rR1', resourceId: 'R', revision: 1, effectiveFrom: h(0), effectiveTo: h(100), price: '1.00' },
    { id: 'rC1', resourceId: 'C', revision: 1, effectiveFrom: h(20), effectiveTo: h(80), price: '5.00' },
    { id: 'rX1', resourceId: 'X', revision: 1, effectiveFrom: h(0), effectiveTo: h(100), price: '1.00' },
  ];

  test('父层改价（历史修订端点交错）只重取父层切片，被子层盖住的切片原样保留', () => {
    const engine = new IntervalBilling({ resources, rates: initialRates, usages });
    engine.settle();

    const beforeUC = engine.getSettlement('uC');
    const childSliceBefore = clone(beforeUC.slices[1]); // [20,80) 被子层 rC1 覆盖
    assert.equal(childSliceBefore.source.rateId, 'rC1');
    const uXCacheBefore = engine.getSettlement('uX');

    // 事后补录父层历史修订：rev2 价 2，区间 [10,90)，端点恰好插入子层覆盖区两侧
    const response = engine.insertRateVersion({
      id: 'rR2-hist',
      resourceId: 'R',
      revision: 2,
      effectiveFrom: h(10),
      effectiveTo: h(90),
      price: '2.00',
      reason: '补录历史调价',
    });

    // 候选与受影响用量：R 子树内的 uC/uD；另一棵树的 uX 不在范围
    assert.deepEqual(response.candidateUsageIds.sort(), ['uC', 'uD']);
    assert.deepEqual(response.affectedUsageIds.sort(), ['uC', 'uD']);
    assert.equal(response.changed, true);

    // 返回的受影响切片全部来自父层 R，没有任何子层 C 的切片
    assert.ok(response.affectedSlices.length >= 3);
    for (const sl of response.affectedSlices) {
      assert.equal(sl.source.layerId, 'R', `受影响切片不应来自子层：${sl.source.rateId}`);
    }
    assert.ok(!response.affectedSlices.some((sl) => sl.source.rateId === 'rC1'));

    // uC 最新切片链：父层新旧版本与子层覆盖交错
    const afterUC = engine.getSettlement('uC');
    assert.deepEqual(
      afterUC.slices.map((s) => [s.start / 3600_000, s.end / 3600_000, s.source.rateId, s.amount]),
      [
        [0, 10, 'rR1', '10.00'], // 旧父版仍覆盖 [0,10)
        [10, 20, 'rR2-hist', '20.00'], // 新父修订在子层区间外
        [20, 80, 'rC1', '300.00'], // 子层盖住，价格来源不变
        [80, 90, 'rR2-hist', '20.00'], // 子层结束后新父修订
        [90, 100, 'rR1', '10.00'], // 新父修订终止，旧父版继续
      ],
    );
    assert.equal(afterUC.totalAmount, '360.00');

    // 被子层盖住的切片：切片身份与计费指纹（时间/状态/来源/金额/分摊量）完全不变。
    // 注：ordinal index 会因前面插入切片而后移，不属于计费身份。
    const childSliceAfter = afterUC.slices.find((s) => s.source.rateId === 'rC1');
    assert.equal(childSliceAfter.sliceId, childSliceBefore.sliceId);
    assert.equal(sliceFingerprint(childSliceAfter), sliceFingerprint(childSliceBefore));

    // diff 视角：uC 有 1 条不变切片（正是子层切片），4 条新增、2 条移除
    const diffUC = response.recomputed.find((r) => r.usageId === 'uC');
    assert.equal(diffUC.changed, true);
    assert.equal(diffUC.unchangedSlices.length, 1);
    assert.equal(diffUC.unchangedSlices[0].source.rateId, 'rC1');
    // 新增身份：[0,10) rR1、[10,20) rR2、[80,90) rR2、[90,100) rR1
    assert.deepEqual(
      diffUC.addedSlices.map((s) => [s.start / 3600_000, s.end / 3600_000, s.source.rateId]),
      [
        [0, 10, 'rR1'],
        [10, 20, 'rR2-hist'],
        [80, 90, 'rR2-hist'],
        [90, 100, 'rR1'],
      ],
    );
    assert.equal(diffUC.removedSlices.length, 2);
    assert.deepEqual(
      diffUC.removedSlices.map((s) => [s.start / 3600_000, s.end / 3600_000, s.source.rateId]),
      [
        [0, 20, 'rR1'],
        [80, 100, 'rR1'],
      ],
    );

    // uD（只有父层）整条改价：[0,10) rR1 10；[10,90) rR2 160；[90,100) rR1 10
    const uD = engine.getSettlement('uD');
    assert.deepEqual(
      uD.slices.map((s) => [s.start / 3600_000, s.end / 3600_000, s.source.rateId, s.amount]),
      [
        [0, 10, 'rR1', '10.00'],
        [10, 90, 'rR2-hist', '160.00'],
        [90, 100, 'rR1', '10.00'],
      ],
    );
    assert.equal(uD.totalAmount, '180.00');

    // 无关子树 uX 的缓存对象未被触碰（定向重算的直接证据）
    assert.equal(engine.getSettlement('uX'), uXCacheBefore);
    assert.equal(engine.getSettlement('uX').totalAmount, '100.00');
    assert.deepEqual(response.candidateUsageIds.includes('uX'), false);
  });

  test('插入一笔填补空白的历史费率：unconfigured 段被新切片替换并返回', () => {
    const engine = new IntervalBilling({
      resources: [{ id: 'R', parentId: null }, { id: 'C', parentId: 'R' }],
      rates: [],
      usages: [{ id: 'u', resourceId: 'C', start: h(0), end: h(100), quantity: 100 }],
    });
    engine.settle();
    assert.equal(engine.getSettlement('u').slices[0].status, 'unconfigured');

    const resp = engine.insertRateVersion({
      id: 'r-fill', resourceId: 'C', revision: 1,
      effectiveFrom: h(30), effectiveTo: h(70), price: '9.00',
    });

    assert.deepEqual(resp.affectedUsageIds, ['u']);
    assert.equal(resp.affectedSlices.length, 3);
    const s = engine.getSettlement('u');
    assert.deepEqual(
      s.slices.map((x) => [x.start / 3600_000, x.end / 3600_000, x.status, x.source?.rateId ?? null, x.amount]),
      [
        [0, 30, 'unconfigured', null, '0.00'],
        [30, 70, 'priced', 'r-fill', '360.00'], // 40 单位 * 9
        [70, 100, 'unconfigured', null, '0.00'],
      ],
    );
    assert.equal(s.totalAmount, '360.00');
  });

  test('结算后插入显式暂停：暂停切片截停父层回退，只返回变化切片', () => {
    const engine = new IntervalBilling({
      resources: [{ id: 'R', parentId: null }, { id: 'C', parentId: 'R' }],
      rates: [{ id: 'rR', resourceId: 'R', revision: 1, effectiveFrom: h(0), effectiveTo: h(100), price: '1.00' }],
      usages: [{ id: 'u', resourceId: 'C', start: h(0), end: h(100), quantity: 100 }],
    });
    engine.settle();
    assert.equal(engine.getSettlement('u').slices.length, 1);

    const resp = engine.insertRateVersion({
      id: 'pC', resourceId: 'C', revision: 1,
      effectiveFrom: h(40), effectiveTo: h(60), kind: 'pause',
    });

    const s = engine.getSettlement('u');
    assert.deepEqual(
      s.slices.map((x) => [x.start / 3600_000, x.end / 3600_000, x.status, x.source?.rateId ?? null, x.amount]),
      [
        [0, 40, 'priced', 'rR', '40.00'],
        [40, 60, 'paused', 'pC', '0.00'],
        [60, 100, 'priced', 'rR', '40.00'],
      ],
    );
    assert.equal(s.totalAmount, '80.00');
    // 旧的整条父层切片被移除，三条新切片全部作为受影响切片返回
    assert.equal(resp.changes.filter((c) => c.type === 'removed').length, 1);
    assert.equal(resp.affectedSlices.length, 3);
    assert.ok(resp.affectedSlices.some((x) => x.status === 'paused' && x.source.rateId === 'pC'));
  });

  test('事后插入更低修订号但更早区间的历史版本：重叠区仍由高修订胜出', () => {
    const engine = new IntervalBilling({
      resources: [{ id: 'R', parentId: null }],
      rates: [{ id: 'rHigh', resourceId: 'R', revision: 2, effectiveFrom: h(50), effectiveTo: h(150), price: '10.00' }],
      usages: [{ id: 'u', resourceId: 'R', start: h(0), end: h(150), quantity: 150 }],
    });
    engine.settle();
    assert.deepEqual(
      engine.getSettlement('u').slices.map((x) => [x.start / 3600_000, x.end / 3600_000, x.status, x.source?.rateId ?? null]),
      [
        [0, 50, 'unconfigured', null],
        [50, 150, 'priced', 'rHigh'],
      ],
    );

    // 乱序补录：rev1（更低）但覆盖更早的 [0,80)
    const resp = engine.insertRateVersion({
      id: 'rLow-hist', resourceId: 'R', revision: 1,
      effectiveFrom: h(0), effectiveTo: h(80), price: '1.00',
    });

    const s = engine.getSettlement('u');
    // 分界点在 50（高修订 rHigh 的起点）而不是 80（低修订的终点）：
    // 说明重叠区 [50,80) 由修订号最高的 rHigh 胜出；[50,150) 决策身份不变，合并为一条。
    assert.equal(s.slices[0].end, h(50));
    assert.deepEqual(
      s.slices.map((x) => [x.start / 3600_000, x.end / 3600_000, x.source.rateId, x.source.revision, x.amount]),
      [
        [0, 50, 'rLow-hist', 1, '50.00'], // 50 * 1
        [50, 150, 'rHigh', 2, '1000.00'], // 100 单位 * 10（含重叠区 30h）
      ],
    );
    assert.equal(s.totalAmount, '1050.00');

    // 增量接口只返回真正变化的切片：旧的 unconfigured [0,50) 变为 rLow；
    // rHigh [50,150) 的范围/来源/金额全部不变，进入 unchangedSlices，不在 affectedSlices 中。
    assert.deepEqual(resp.affectedUsageIds, ['u']);
    assert.equal(resp.affectedSlices.length, 1);
    assert.equal(resp.affectedSlices[0].source.rateId, 'rLow-hist');
    const diffU = resp.recomputed[0];
    assert.equal(diffU.unchangedSlices.length, 1);
    assert.equal(diffU.unchangedSlices[0].source.rateId, 'rHigh');
    assert.equal(diffU.removedSlices.length, 1); // 旧的 unconfigured 身份消失
  });

  test('未先 settle 直接 insertRateVersion：候选用量按需计算并返回全部切片', () => {
    const engine = new IntervalBilling({
      resources: [{ id: 'R', parentId: null }],
      rates: [],
      usages: [{ id: 'u', resourceId: 'R', start: h(0), end: h(10), quantity: 10 }],
    });
    const resp = engine.insertRateVersion({
      id: 'r1', resourceId: 'R', revision: 1, effectiveFrom: h(0), effectiveTo: h(10), price: '2',
    });
    assert.deepEqual(resp.affectedUsageIds, ['u']);
    assert.equal(resp.affectedSlices.length, 1);
    assert.equal(resp.affectedSlices[0].amount, '20.00');
    // 之后 settle 与缓存一致
    const result = engine.settle();
    assert.equal(result.settlements[0].totalAmount, '20.00');
  });

  test('逐条乱序插入全部费率后的全量结算 == 一次性 settleAll', () => {
    const engine = new IntervalBilling({ resources: MAIN_RESOURCES, rates: [], usages: MAIN_USAGES });
    for (const rate of shuffled(MAIN_RATES, 999)) {
      engine.insertRateVersion(rate);
    }
    const incremental = engine.settle();
    const oneShot = settleAll({ resources: MAIN_RESOURCES, rates: MAIN_RATES, usages: MAIN_USAGES });
    assert.deepEqual(incremental.settlements, oneShot.settlements);
    assert.deepEqual(incremental.totals, oneShot.totals);
  });

  test('addUsage 追加用量后可立即结算且不影响既有结果', () => {
    const engine = new IntervalBilling({
      resources: [
        { id: 'R', parentId: null },
        { id: 'C', parentId: 'R' },
      ],
      rates: [{ id: 'rR', resourceId: 'R', revision: 1, effectiveFrom: h(0), effectiveTo: h(100), price: '1' }],
      usages: [{ id: 'u1', resourceId: 'C', start: h(0), end: h(10), quantity: 10 }],
    });
    engine.settle();
    const added = engine.addUsage({ id: 'u2', resourceId: 'C', start: h(0), end: h(20), quantity: 20 });
    assert.equal(added.usageId, 'u2');
    assert.equal(added.totalAmount, '20.00');
    assert.equal(engine.getSettlement('u1').totalAmount, '10.00');
    const all = engine.settle();
    assert.equal(all.totals.usageCount, 2);
  });

  test('插入到不存在资源节点的费率抛出明确错误', () => {
    const engine = new IntervalBilling({ resources: [{ id: 'R', parentId: null }], rates: [], usages: [] });
    assert.throws(
      () => engine.insertRateVersion({ id: 'bad', resourceId: 'ghost', revision: 1, effectiveFrom: h(0), effectiveTo: h(1), price: '1' }),
      /资源节点不存在：ghost/,
    );
  });
});
