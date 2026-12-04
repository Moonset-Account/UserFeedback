import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { settleAll, computeSlicesForUsage } from '../src/index.mjs';
import { h, HOUR, shuffled } from './helpers.mjs';

/** 不变量：切片必须连续、半开、无缝无叠地覆盖整条用量区间。 */
function assertContinuousCover(slices, usageStart, usageEnd) {
  assert.ok(slices.length > 0, '至少应有一个切片');
  assert.equal(slices[0].start, usageStart, '首切片必须从用量起点开始');
  assert.equal(slices[slices.length - 1].end, usageEnd, '末切片必须到用量终点结束');
  for (let i = 0; i < slices.length; i += 1) {
    const s = slices[i];
    assert.ok(s.start < s.end, `切片 ${i} 必须非空`);
    if (i > 0) assert.equal(slices[i - 1].end, s.start, `切片 ${i - 1} 与 ${i} 必须首尾相接`);
  }
}

describe('半开区间边界 [from, to)', () => {
  const resources = [{ id: 'r', parentId: null }];

  test('费率在终止时刻结束：恰好在终止点的用量不再命中该费率', () => {
    const result = settleAll({
      resources,
      rates: [{ id: 'rate-a', resourceId: 'r', revision: 1, effectiveFrom: h(0), effectiveTo: h(10), price: '2' }],
      usages: [{ id: 'u', resourceId: 'r', start: h(10), end: h(20), quantity: 5 }],
    });
    const s = result.settlements[0];
    assert.equal(s.slices.length, 1);
    assert.equal(s.slices[0].status, 'unconfigured');
    assert.equal(s.slices[0].source, null);
    assert.equal(s.slices[0].amount, '0.00');
  });

  test('用量与费率完全重合时整条命中', () => {
    const slices = computeSlicesForUsage({
      resources,
      rates: [{ id: 'rate-a', resourceId: 'r', revision: 1, effectiveFrom: h(0), effectiveTo: h(10), price: '2' }],
      usage: { id: 'u', resourceId: 'r', start: h(0), end: h(10), quantity: 5 },
    });
    assertContinuousCover(slices, h(0), h(10));
    assert.equal(slices.length, 1);
    assert.equal(slices[0].status, 'priced');
    assert.equal(slices[0].source.rateId, 'rate-a');
    assert.equal(slices[0].amount, '10.00'); // 2 * 5
  });

  test('首尾相接的两版费率在分界点各自正确（前版不含终点，后版含起点）', () => {
    const result = settleAll({
      resources,
      rates: [
        { id: 'a1', resourceId: 'r', revision: 1, effectiveFrom: h(0), effectiveTo: h(5), price: '1' },
        { id: 'a2', resourceId: 'r', revision: 2, effectiveFrom: h(5), effectiveTo: h(10), price: '3' },
      ],
      usages: [{ id: 'u', resourceId: 'r', start: h(0), end: h(10), quantity: 10 }],
    });
    const s = result.settlements[0];
    assertContinuousCover(s.slices, h(0), h(10));
    assert.deepEqual(
      s.slices.map((x) => [x.start / HOUR, x.end / HOUR, x.source.rateId, x.amount]),
      [
        [0, 5, 'a1', '5.00'], // 1 * 5
        [5, 10, 'a2', '15.00'], // 3 * 5
      ],
    );
    assert.equal(s.totalAmount, '20.00');
  });

  test('effectiveTo 为 null 表示开放-ended', () => {
    const slices = computeSlicesForUsage({
      resources,
      rates: [{ id: 'open', resourceId: 'r', revision: 1, effectiveFrom: h(1), effectiveTo: null, price: '4' }],
      usage: { id: 'u', resourceId: 'r', start: h(0), end: h(100), quantity: 100 },
    });
    assertContinuousCover(slices, h(0), h(100));
    assert.deepEqual(
      slices.map((x) => [x.start / HOUR, x.end / HOUR, x.status, x.source?.rateId ?? null]),
      [
        [0, 1, 'unconfigured', null],
        [1, 100, 'priced', 'open'],
      ],
    );
    // [1,100) 共 99 小时，总量 100 按时长分摊：100*99/100=99 单位 -> 4*99 = 396
    assert.equal(slices[1].amount, '396.00');
  });

  test('接受 ISO 字符串时间输入并输出 ISO', () => {
    const slices = computeSlicesForUsage({
      resources: [{ id: 'r', parentId: null }],
      rates: [
        {
          id: 'iso-rate', resourceId: 'r', revision: 1,
          effectiveFrom: '2026-01-01T00:00:00.000Z',
          effectiveTo: '2026-01-02T00:00:00.000Z',
          price: '2',
        },
      ],
      usage: {
        id: 'iso-u', resourceId: 'r',
        start: '2026-01-01T00:00:00.000Z',
        end: '2026-01-01T12:00:00.000Z',
        quantity: '6',
      },
    });
    assert.equal(slices.length, 1);
    assert.equal(slices[0].startIso, '2026-01-01T00:00:00.000Z');
    assert.equal(slices[0].endIso, '2026-01-01T12:00:00.000Z');
    assert.equal(slices[0].durationMs, 12 * HOUR);
    assert.equal(slices[0].amount, '12.00'); // 2 * 6
  });
});

describe('资源树逐层回退', () => {
  // root -> product -> instance 三层，只有 root 有价
  const resources = [
    { id: 'root', parentId: null },
    { id: 'prod', parentId: 'root' },
    { id: 'inst', parentId: 'prod' },
  ];

  test('产品/实例缺段时逐层回退到根，来源记录为根版本与完整路径', () => {
    const result = settleAll({
      resources,
      rates: [{ id: 'root-r', resourceId: 'root', revision: 7, effectiveFrom: h(0), effectiveTo: h(24), price: '0.5' }],
      usages: [{ id: 'u', resourceId: 'inst', start: h(0), end: h(24), quantity: 48 }],
    });
    const s = result.settlements[0];
    assert.equal(s.slices.length, 1);
    const src = s.slices[0].source;
    assert.equal(src.rateId, 'root-r');
    assert.equal(src.revision, 7);
    assert.equal(src.layerId, 'root');
    // source.layerPath 是“命中费率所在层”的根->层路径（此处费率挂在根）
    assert.deepEqual(src.layerPath, [{ id: 'root', name: 'root' }]);
    // settlement.resourcePath 是用量节点的完整根->实例路径
    assert.deepEqual(s.resourcePath, [
      { id: 'root', name: 'root' },
      { id: 'prod', name: 'prod' },
      { id: 'inst', name: 'inst' },
    ]);
    assert.equal(s.slices[0].amount, '24.00'); // 0.5 * 48
  });

  test('中间层配置覆盖根层：切片来源是中间层而非根', () => {
    const result = settleAll({
      resources,
      rates: [
        { id: 'root-r', resourceId: 'root', revision: 1, effectiveFrom: h(0), effectiveTo: h(24), price: '1' },
        { id: 'prod-r', resourceId: 'prod', revision: 1, effectiveFrom: h(6), effectiveTo: h(18), price: '9' },
      ],
      usages: [{ id: 'u', resourceId: 'inst', start: h(0), end: h(24), quantity: 24 }],
    });
    const s = result.settlements[0];
    assertContinuousCover(s.slices, h(0), h(24));
    assert.deepEqual(
      s.slices.map((x) => [x.start / HOUR, x.end / HOUR, x.source.rateId, x.amount]),
      [
        [0, 6, 'root-r', '6.00'], // qty 6 * 1
        [6, 18, 'prod-r', '108.00'], // qty 12 * 9
        [18, 24, 'root-r', '6.00'], // qty 6 * 1
      ],
    );
  });
});

describe('显式暂停截停回退', () => {
  const resources = [
    { id: 'root', parentId: null },
    { id: 'child', parentId: 'root' },
  ];

  test('暂停区间输出 paused 且不使用父层价格', () => {
    const result = settleAll({
      resources,
      rates: [
        { id: 'root-r', resourceId: 'root', revision: 1, effectiveFrom: h(0), effectiveTo: h(100), price: '10' },
        { id: 'pause-1', resourceId: 'child', revision: 1, effectiveFrom: h(40), effectiveTo: h(50), kind: 'pause', reason: '升级窗口' },
      ],
      usages: [{ id: 'u', resourceId: 'child', start: h(0), end: h(100), quantity: 100 }],
    });
    const s = result.settlements[0];
    assertContinuousCover(s.slices, h(0), h(100));
    assert.deepEqual(
      s.slices.map((x) => [x.start / HOUR, x.end / HOUR, x.status, x.source ? x.source.rateId : null, x.amount]),
      [
        [0, 40, 'priced', 'root-r', '400.00'],
        [40, 50, 'paused', 'pause-1', '0.00'],
        [50, 100, 'priced', 'root-r', '500.00'],
      ],
    );
    const pauseSlice = s.slices[1];
    assert.equal(pauseSlice.source.kind, 'pause');
    assert.equal(pauseSlice.source.reason, '升级窗口');
    assert.equal(pauseSlice.unitPrice, null);
    assert.equal(s.counts.paused, 1);
    assert.equal(s.totalAmount, '900.00'); // 暂停的 10 小时不计费
  });

  test('paused:true 别名同样识别为暂停', () => {
    const slices = computeSlicesForUsage({
      resources,
      rates: [
        { id: 'p', resourceId: 'child', revision: 1, effectiveFrom: h(0), effectiveTo: h(10), paused: true },
        { id: 'r', resourceId: 'root', revision: 1, effectiveFrom: h(0), effectiveTo: h(10), price: '1' },
      ],
      usage: { id: 'u', resourceId: 'child', start: h(0), end: h(10), quantity: 10 },
    });
    assert.equal(slices[0].status, 'paused');
    assert.equal(slices[0].source.rateId, 'p');
  });

  test('暂停与完全未配置在同一结算中分别显示', () => {
    const result = settleAll({
      resources,
      rates: [
        { id: 'root-r', resourceId: 'root', revision: 1, effectiveFrom: h(0), effectiveTo: h(30), price: '1' },
        { id: 'pause-1', resourceId: 'child', revision: 1, effectiveFrom: h(10), effectiveTo: h(20), kind: 'pause' },
      ],
      usages: [{ id: 'u', resourceId: 'child', start: h(0), end: h(40), quantity: 40 }],
    });
    const s = result.settlements[0];
    // [0,10) root 价1；[10,20) 暂停截停；[20,30) root 价1；[30,40) 根费率终止且子层无配置 => unconfigured
    assert.deepEqual(
      s.slices.map((x) => [x.start / HOUR, x.end / HOUR, x.status, x.source ? x.source.rateId : null]),
      [
        [0, 10, 'priced', 'root-r'],
        [10, 20, 'paused', 'pause-1'],
        [20, 30, 'priced', 'root-r'],
        [30, 40, 'unconfigured', null],
      ],
    );
    assert.deepEqual(s.counts, { priced: 2, paused: 1, unconfigured: 1 });
    assert.equal(s.totalAmount, '20.00'); // 10+10 小时各 1 单位/小时 * 1
  });
});

describe('同层重叠修订竞争', () => {
  const resources = [{ id: 'r', parentId: null }];

  test('重叠区间取修订号最高者，非重叠段各用各版', () => {
    const result = settleAll({
      resources,
      rates: [
        { id: 'rev1', resourceId: 'r', revision: 1, effectiveFrom: h(0), effectiveTo: h(80), price: '5' },
        { id: 'rev2', resourceId: 'r', revision: 2, effectiveFrom: h(40), effectiveTo: h(120), price: '9' },
      ],
      usages: [{ id: 'u', resourceId: 'r', start: h(0), end: h(120), quantity: 120 }],
    });
    const s = result.settlements[0];
    assertContinuousCover(s.slices, h(0), h(120));
    // [40,80) 重叠区 rev2 胜出；[80,120) rev1 已终止仍由 rev2 命中，
    // 两段决策身份相同（同一 rev2 版本），按规则合并为一条 [40,120) 切片。
    assert.deepEqual(
      s.slices.map((x) => [x.start / HOUR, x.end / HOUR, x.source.rateId, x.source.revision, x.amount]),
      [
        [0, 40, 'rev1', 1, '200.00'], // 40 单位 * 5
        [40, 120, 'rev2', 2, '720.00'], // 80 单位 * 9（含重叠区 40h）
      ],
    );
    assert.equal(s.totalAmount, '920.00');
  });

  test('输入乱序（高修订先到）与正序结果一致', () => {
    const base = {
      resources,
      usages: [{ id: 'u', resourceId: 'r', start: h(0), end: h(120), quantity: 120 }],
      rates: [
        { id: 'rev1', resourceId: 'r', revision: 1, effectiveFrom: h(0), effectiveTo: h(80), price: '5' },
        { id: 'rev2', resourceId: 'r', revision: 2, effectiveFrom: h(40), effectiveTo: h(120), price: '9' },
        { id: 'rev3', resourceId: 'r', revision: 3, effectiveFrom: h(70), effectiveTo: h(100), price: '1' },
      ],
    };
    const a = settleAll(base);
    const b = settleAll({ ...base, rates: shuffled(base.rates, 7), usages: shuffled(base.usages, 11) });
    assert.deepEqual(b.settlements, a.settlements);
  });
});

describe('相邻同价不同来源保留来源', () => {
  test('子层价与父层价数值相同但版本不同 -> 不合并', () => {
    const resources = [
      { id: 'root', parentId: null },
      { id: 'child', parentId: 'root' },
    ];
    const result = settleAll({
      resources,
      rates: [
        { id: 'root-same-price', resourceId: 'root', revision: 1, effectiveFrom: h(50), effectiveTo: h(100), price: '3.00' },
        { id: 'child-same-price', resourceId: 'child', revision: 1, effectiveFrom: h(0), effectiveTo: h(50), price: '3.00' },
      ],
      usages: [{ id: 'u', resourceId: 'child', start: h(0), end: h(100), quantity: 100 }],
    });
    const s = result.settlements[0];
    assert.equal(s.slices.length, 2, '必须保留两条切片');
    assert.equal(s.slices[0].amount, '150.00');
    assert.equal(s.slices[1].amount, '150.00');
    assert.notEqual(s.slices[0].source.rateId, s.slices[1].source.rateId);
    assert.equal(s.slices[0].source.layerId, 'child');
    assert.equal(s.slices[1].source.layerId, 'root');
    // 即使金额完全相同，切片 id 与来源各自独立
    assert.notEqual(s.slices[0].sliceId, s.slices[1].sliceId);
  });

  test('同一来源被无关层端点切开后仍合并为一条', () => {
    const resources = [
      { id: 'root', parentId: null },
      { id: 'child', parentId: 'root' },
    ];
    const result = settleAll({
      resources,
      rates: [
        { id: 'child-rate', resourceId: 'child', revision: 1, effectiveFrom: h(0), effectiveTo: h(100), price: '2' },
        // 父层存在一个端点落在子层覆盖内部，但父层永远不会被选中
        { id: 'root-irrelevant', resourceId: 'root', revision: 1, effectiveFrom: h(30), effectiveTo: h(70), price: '99' },
      ],
      usages: [{ id: 'u', resourceId: 'child', start: h(0), end: h(100), quantity: 100 }],
    });
    const s = result.settlements[0];
    assert.equal(s.slices.length, 1);
    assert.equal(s.slices[0].source.rateId, 'child-rate');
    assert.equal(s.slices[0].start, h(0));
    assert.equal(s.slices[0].end, h(100));
    assert.equal(s.slices[0].amount, '200.00');
  });
});
