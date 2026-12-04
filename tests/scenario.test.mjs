import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { settleAll } from '../src/index.mjs';
import { MAIN_RESOURCES, MAIN_RATES, MAIN_USAGES, shuffled, byId, sliceTuples, h } from './helpers.mjs';

describe('主合成场景：资源树 + 多版费率 + 交错用量', () => {
  const result = settleAll({
    resources: MAIN_RESOURCES,
    rates: MAIN_RATES,
    usages: MAIN_USAGES,
    options: { moneyDecimals: 2 },
  });

  test('汇总计数与总金额（手工核算）', () => {
    assert.equal(result.ok, true);
    assert.equal(result.settlements.length, 6);
    assert.deepEqual(result.totals, {
      usageCount: 6,
      sliceCount: 10,
      pricedSlices: 7,
      pausedSlices: 1,
      unconfiguredSlices: 2,
      totalAmount: '860.00',
      totalAmountExact: '860.00',
    });
  });

  test('u1：回退 + 同层修订竞争 + 暂停截停的完整切片链', () => {
    const u1 = byId(result, 'u1');
    assert.deepEqual(
      sliceTuples(u1),
      [
        [0, 10, 'priced', 'r-db-1', '10.00'], // 根基线 1.00 × 分摊10
        [10, 40, 'priced', 'r-my-v1', '150.00'], // mysql rev1 5.00 × 30
        [40, 50, 'paused', 'r-m1-pause', '0.00'], // 显式暂停截住回退
        [50, 60, 'priced', 'r-my-v1', '50.00'], // 暂停结束后回到 mysql rev1
        [60, 100, 'priced', 'r-my-v2', '240.00'], // [60,90) 重叠 rev2 胜；[90,100) rev1 已止，rev2 连续
      ],
    );
    assert.equal(u1.sliceCount, 5);
    assert.deepEqual(u1.counts, { priced: 4, paused: 1, unconfigured: 0 });
    assert.equal(u1.totalAmount, '450.00');
    assert.equal(u1.totalAmountExact, '450.00');

    // 暂停切片携带暂停来源详情，且不暴露价格
    const pause = u1.slices[2];
    assert.equal(pause.source.kind, 'pause');
    assert.equal(pause.source.layerId, 'm1');
    assert.equal(pause.source.revision, 1);
    assert.equal(pause.source.reason, '计划性维护');
    assert.equal(pause.source.price, null);
    assert.equal(pause.unitPrice, null);
    assert.equal(pause.quantity, '10.000000'); // 暂停期用量仍分摊展示

    // 重叠区命中的是高修订 v2；amountRational 是未舍入精确分数，且恰好等于 240
    const overlapWinner = u1.slices[4];
    assert.equal(overlapWinner.source.revision, 2);
    assert.equal(overlapWinner.unitPrice, '6.00');
    assert.equal(overlapWinner.amount, '240.00');
    assert.equal(
      BigInt(overlapWinner.amountRational.numerator),
      240n * BigInt(overlapWinner.amountRational.denominator),
    );
  });

  test('u2：pg 分支无子层费率，整条回退到根 db', () => {
    const u2 = byId(result, 'u2');
    assert.deepEqual(
      sliceTuples(u2),
      [[0, 100, 'priced', 'r-db-1', '50.00']], // 1.00 × 50
    );
    assert.equal(u2.slices[0].source.rateId, 'r-db-1');
    // 费率挂在根节点 db：来源层路径只有 db；用量完整资源路径为 db>pg>pg1
    assert.equal(u2.slices[0].source.layerPath.map((n) => n.id).join('>'), 'db');
    assert.equal(u2.resourcePath.map((n) => n.id).join('>'), 'db>pg>pg1');
  });

  test('u3：独立根节点且无任何费率 -> unconfigured，来源 null，金额 0', () => {
    const u3 = byId(result, 'u3');
    assert.deepEqual(
      sliceTuples(u3),
      [[0, 20, 'unconfigured', null, '0.00']],
    );
    assert.equal(u3.slices[0].source, null);
    assert.equal(u3.totalAmount, '0.00');
    assert.equal(u3.slices[0].quantity, '7.000000');
  });

  test('u4：根费率终止后的历史区间 -> unconfigured', () => {
    const u4 = byId(result, 'u4');
    assert.deepEqual(
      sliceTuples(u4),
      [[200, 210, 'unconfigured', null, '0.00']],
    );
  });

  test('u5：mysql rev2 区间 [60,120) 覆盖 100~110，按 rev2 计价', () => {
    const u5 = byId(result, 'u5');
    assert.deepEqual(
      sliceTuples(u5),
      [[100, 110, 'priced', 'r-my-v2', '240.00']], // 6.00 × 40
    );
  });

  test('u6：[95,105) 全部落在 mysql rev2 内（含根费率已终止的 100 之后），不回退根层', () => {
    const u6 = byId(result, 'u6');
    assert.deepEqual(
      sliceTuples(u6),
      [[95, 105, 'priced', 'r-my-v2', '120.00']], // 6.00 × 20
    );
  });

  test('所有用量切片都连续覆盖且无负时长', () => {
    for (const s of result.settlements) {
      assert.equal(s.slices[0].start, s.start);
      assert.equal(s.slices.at(-1).end, s.end);
      for (let i = 1; i < s.slices.length; i += 1) {
        assert.equal(s.slices[i - 1].end, s.slices[i].start);
      }
    }
  });
});

describe('乱序输入等价性', () => {
  test('资源/费率/用量全部乱序与原序产出深度一致的结算', () => {
    const ordered = settleAll({
      resources: MAIN_RESOURCES,
      rates: MAIN_RATES,
      usages: MAIN_USAGES,
    });
    const scrambled = settleAll({
      resources: shuffled(MAIN_RESOURCES, 101),
      rates: shuffled(MAIN_RATES, 202),
      usages: shuffled(MAIN_USAGES, 303),
    });
    assert.deepEqual(scrambled.settlements, ordered.settlements);
    assert.deepEqual(scrambled.totals, ordered.totals);
  });

  test('不同舍入配置产生可预期的切片金额（除不尽分摊 + 逐片舍入）', () => {
    const resources = [{ id: 'r', parentId: null }];
    const usages = [{ id: 'u', resourceId: 'r', start: h(0), end: h(3), quantity: '1' }];
    // 两段相邻同价但不同版本（不同来源），把 3 小时切成 1h + 2h
    const rates = [
      { id: 'seg-a', resourceId: 'r', revision: 1, effectiveFrom: h(0), effectiveTo: h(1), price: '0.01' },
      { id: 'seg-b', resourceId: 'r', revision: 1, effectiveFrom: h(1), effectiveTo: h(3), price: '0.01' },
    ];
    const cents = settleAll({ resources, rates, usages, options: { moneyDecimals: 2 } });
    const four = settleAll({ resources, rates, usages, options: { moneyDecimals: 4 } });
    const trunc = settleAll({ resources, rates, usages, options: { moneyDecimals: 4, rounding: 'trunc' } });

    const c = cents.settlements[0];
    assert.deepEqual(c.slices.map((s) => s.amount), ['0.00', '0.01']); // 0.0033->0.00；0.0067->0.01
    assert.equal(c.totalAmount, '0.01'); // 逐片舍入后求和
    assert.equal(c.totalAmountExact, '0.01'); // 精确总额 = 0.01

    const f = four.settlements[0];
    assert.deepEqual(f.slices.map((s) => s.amount), ['0.0033', '0.0067']);
    assert.equal(f.totalAmount, '0.0100');

    const t = trunc.settlements[0];
    assert.deepEqual(t.slices.map((s) => s.amount), ['0.0033', '0.0066']);
    assert.equal(t.totalAmount, '0.0099'); // 截断导致的逐片损失
    assert.equal(t.totalAmountExact, '0.0100'); // 精确总额不受逐片舍入影响
  });
});
