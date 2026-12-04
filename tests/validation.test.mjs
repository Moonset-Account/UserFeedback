import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { settleAll, IntervalBilling } from '../src/index.mjs';
import { h } from './helpers.mjs';

describe('输入校验与防御性错误', () => {
  const goodTree = [{ id: 'r', parentId: null }];

  test('用量 end <= start 抛出错误', () => {
    assert.throws(
      () => settleAll({ resources: goodTree, rates: [], usages: [{ id: 'u', resourceId: 'r', start: h(10), end: h(10), quantity: 1 }] }),
      /start < end/,
    );
    assert.throws(
      () => settleAll({ resources: goodTree, rates: [], usages: [{ id: 'u', resourceId: 'r', start: h(20), end: h(10), quantity: 1 }] }),
      /start < end/,
    );
  });

  test('费率 effectiveTo <= effectiveFrom 抛出错误', () => {
    assert.throws(
      () => settleAll({
        resources: goodTree,
        rates: [{ id: 'bad', resourceId: 'r', revision: 1, effectiveFrom: h(10), effectiveTo: h(5), price: '1' }],
        usages: [],
      }),
      /effectiveFrom < effectiveTo/,
    );
  });

  test('计价费率缺少 price 抛出错误；暂停费率不需要 price', () => {
    assert.throws(
      () => settleAll({
        resources: goodTree,
        rates: [{ id: 'no-price', resourceId: 'r', revision: 1, effectiveFrom: h(0), effectiveTo: h(10) }],
        usages: [],
      }),
      /缺少 price/,
    );
    assert.doesNotThrow(() => settleAll({
      resources: goodTree,
      rates: [{ id: 'pause-ok', resourceId: 'r', revision: 1, effectiveFrom: h(0), effectiveTo: h(10), kind: 'pause' }],
      usages: [{ id: 'u', resourceId: 'r', start: h(0), end: h(10), quantity: 1 }],
    }));
  });

  test('费率/用量引用不存在的资源节点抛出错误', () => {
    assert.throws(
      () => settleAll({
        resources: goodTree,
        rates: [{ id: 'r1', resourceId: 'ghost', revision: 1, effectiveFrom: h(0), effectiveTo: h(1), price: '1' }],
        usages: [],
      }),
      /资源节点不存在：ghost/,
    );
    assert.throws(
      () => settleAll({
        resources: goodTree,
        rates: [],
        usages: [{ id: 'u', resourceId: 'ghost', start: h(0), end: h(1), quantity: 1 }],
      }),
      /资源节点不存在：ghost/,
    );
  });

  test('资源父节点不存在与树环被检出', () => {
    assert.throws(
      () => settleAll({
        resources: [{ id: 'a', parentId: 'missing' }],
        rates: [], usages: [],
      }),
      /父节点 missing 不存在/,
    );
    assert.throws(
      () => settleAll({
        resources: [
          { id: 'a', parentId: 'b' },
          { id: 'b', parentId: 'a' },
        ],
        rates: [], usages: [],
      }),
      /环/,
    );
  });

  test('重复资源 id / 重复费率 id / 重复用量 id 抛出错误', () => {
    assert.throws(
      () => settleAll({ resources: [{ id: 'r' }, { id: 'r' }], rates: [], usages: [] }),
      /资源 id 重复：r/,
    );
    assert.throws(
      () => settleAll({
        resources: goodTree,
        rates: [
          { id: 'dup', resourceId: 'r', revision: 1, effectiveFrom: h(0), effectiveTo: h(1), price: '1' },
          { id: 'dup', resourceId: 'r', revision: 2, effectiveFrom: h(1), effectiveTo: h(2), price: '1' },
        ],
        usages: [],
      }),
      /费率 id 重复：dup/,
    );
    assert.throws(
      () => settleAll({
        resources: goodTree, rates: [],
        usages: [
          { id: 'u', resourceId: 'r', start: h(0), end: h(1), quantity: 1 },
          { id: 'u', resourceId: 'r', start: h(1), end: h(2), quantity: 1 },
        ],
      }),
      /用量 id 重复：u/,
    );
  });

  test('非法时间字符串与非法 revision 抛出错误', () => {
    assert.throws(
      () => settleAll({
        resources: goodTree, rates: [],
        usages: [{ id: 'u', resourceId: 'r', start: 'not-a-date', end: h(1), quantity: 1 }],
      }),
      /无法解析为时间/,
    );
    assert.throws(
      () => settleAll({
        resources: goodTree,
        rates: [{ id: 'bad-rev', resourceId: 'r', revision: 'x', effectiveFrom: h(0), effectiveTo: h(1), price: '1' }],
        usages: [],
      }),
      /revision 必须是整数/,
    );
    assert.throws(
      () => settleAll({
        resources: goodTree,
        rates: [{ id: 'neg-rev', resourceId: 'r', revision: -1, effectiveFrom: h(0), effectiveTo: h(1), price: '1' }],
        usages: [],
      }),
      /revision 必须是非负整数/,
    );
  });

  test('负价格/负用量被拒绝', () => {
    assert.throws(
      () => settleAll({
        resources: goodTree,
        rates: [{ id: 'neg', resourceId: 'r', revision: 1, effectiveFrom: h(0), effectiveTo: h(1), price: '-1' }],
        usages: [],
      }),
      /price 不能为负/,
    );
    assert.throws(
      () => settleAll({
        resources: goodTree, rates: [],
        usages: [{ id: 'u', resourceId: 'r', start: h(0), end: h(1), quantity: '-3' }],
      }),
      /quantity 不能为负/,
    );
  });

  test('IntervalBilling.getSettlement 对未知用量抛错', () => {
    const engine = new IntervalBilling({ resources: goodTree, rates: [], usages: [] });
    assert.throws(() => engine.getSettlement('nope'), /用量不存在：nope/);
  });
});
