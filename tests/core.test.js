/**
 * core.test.js —— 核心路由层的真实测试（node --test，零依赖）。
 * 运行：npm test  或  node --test tests/core.test.js
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import {
  RELEASES,
  normalizeRelease,
  normalizePackage,
  parsePosition,
  nearestLeftSegment,
  resolveColumn,
  routeAlert,
  summarizeRows,
} from '../src/core.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');
const alertsFixture = JSON.parse(readFileSync(join(ROOT, 'data', 'alerts.json'), 'utf8'));
const sampleCases = JSON.parse(readFileSync(join(ROOT, 'data', 'sample-cases.json'), 'utf8'));

test('题面版本事实：两版包名均为 main，段边界与列12/列24 约定一致', () => {
  for (const key of ['old', 'new']) {
    assert.equal(RELEASES[key].packageName, 'main');
    const guide = RELEASES[key].segments.find((s) => s.id === 'guide');
    assert.deepEqual([guide.start, guide.end], [0, 8]);
    const footer = RELEASES[key].segments.find((s) => s.id === 'footer');
    assert.equal(footer.start, 24);
    assert.equal(footer.end, Number.POSITIVE_INFINITY);
  }
  assert.equal(RELEASES.old.segments.find((s) => s.id === 'fold').name, '折页');
  assert.equal(RELEASES.new.segments.find((s) => s.id === 'seal').name, '印章');
  assert.equal(RELEASES.old.releaseNo, 'PUB-20260115');
  assert.equal(RELEASES.new.releaseNo, 'PUB-20261120');
});

test('发布号规范化：合成发布号 / key / 中文 / 简写均可识别', () => {
  const cases = [
    ['PUB-20260115', 'old'], ['pub-20260115', 'old'], ['old', 'old'], ['旧版', 'old'], ['旧', 'old'], ['v1', 'old'], ['1', 'old'],
    ['PUB-20261120', 'new'], ['new', 'new'], ['新版', 'new'], ['新', 'new'], ['v2', 'new'], ['2', 'new'],
    [{ releaseNo: 'PUB-20260115' }, 'old'],
    [{ 发布号: '新版' }, 'new'],
  ];
  for (const [input, expected] of cases) {
    const r = normalizeRelease(input);
    assert.equal(r.ok, true, `应识别 ${JSON.stringify(input)}`);
    assert.equal(r.key, expected, `${JSON.stringify(input)} 应路由到 ${expected}`);
  }
  for (const bad of [null, undefined, '', '   ', 'PUB-99999999', 'unknown-rel', 424242]) {
    assert.equal(normalizeRelease(bad).ok, false, `坏发布号应失败：${JSON.stringify(bad)}`);
  }
});

test('包号规范化：只接受两版共用的 main（大小写/空白容错），其余拒绝', () => {
  assert.equal(normalizePackage('main').ok, true);
  assert.equal(normalizePackage(' MAIN ').value, 'main');
  assert.equal(normalizePackage('Main').value, 'main');
  assert.equal(normalizePackage(null).reason, 'package_missing');
  assert.equal(normalizePackage('').reason, 'package_empty');
  const mismatch = normalizePackage('main-old');
  assert.equal(mismatch.ok, false);
  assert.equal(mismatch.reason, 'package_mismatch');
});

test('生成位置解析：整数列、对象、行:列、r7c12、中文格式', () => {
  assert.deepEqual(parsePosition(12), { ok: true, row: null, column: 12 });
  assert.deepEqual(parsePosition('3'), { ok: true, row: null, column: 3 });
  assert.deepEqual(parsePosition({ row: 7, column: 12 }), { ok: true, row: 7, column: 12 });
  assert.deepEqual(parsePosition({ 行: 4, 列: 30 }), { ok: true, row: 4, column: 30 });
  assert.deepEqual(parsePosition('7:12'), { ok: true, row: 7, column: 12 });
  assert.deepEqual(parsePosition('4：30'), { ok: true, row: 4, column: 30 });
  assert.deepEqual(parsePosition('r7c12'), { ok: true, row: 7, column: 12 });
  assert.deepEqual(parsePosition('行7列12'), { ok: true, row: 7, column: 12 });
  assert.deepEqual(parsePosition('列30'), { ok: true, row: null, column: 30 });
});

test('生成位置防御：空值、小数、非数字、负数、布尔、危险字符串均结构化失败且不抛异常', () => {
  const bad = ['', null, undefined, 'abc', '12.5', '-3', '-1', 'NaN', 'Infinity', true, false,
    { column: 'x' }, { column: 1.5 }, { column: -2 }, { row: 'bad', column: 1 }];
  for (const v of bad) {
    let r;
    assert.doesNotThrow(() => { r = parsePosition(v); });
    assert.equal(r.ok, false, `应拒绝 ${JSON.stringify(v)}`);
  }
});

test('左侧最近有效段算法：段首 <= 列 取最大 start（段首命中包含自身）', () => {
  const sparse = [
    { id: 'g', start: 0 }, { id: 'f', start: 12 }, { id: 't', start: 24 },
  ];
  assert.equal(nearestLeftSegment(sparse, 3).id, 'g');
  assert.equal(nearestLeftSegment(sparse, 7).id, 'g');
  assert.equal(nearestLeftSegment(sparse, 11).id, 'g');
  assert.equal(nearestLeftSegment(sparse, 12).id, 'f');
  assert.equal(nearestLeftSegment(sparse, 23).id, 'f');
  assert.equal(nearestLeftSegment(sparse, 24).id, 't');
  assert.equal(nearestLeftSegment(sparse, 999).id, 't');
  assert.equal(nearestLeftSegment(sparse, -1), null);
});

test('列边界全表：0–7 无源；8–11 正文前段；列12 版本分化；18–23 后段；24+ 页尾', () => {
  const expectByCol = {
    0: ['guide', '无源'], 1: ['guide', '无源'], 2: ['guide', '无源'], 3: ['guide', '无源'],
    6: ['guide', '无源'], 7: ['guide', '无源'],
    8: ['lead', '正文前段'], 9: ['lead', '正文前段'], 10: ['lead', '正文前段'], 11: ['lead', '正文前段'],
    18: ['body', '正文后段'], 19: ['body', '正文后段'], 22: ['body', '正文后段'], 23: ['body', '正文后段'],
    24: ['footer', '页尾'], 25: ['footer', '页尾'], 30: ['footer', '页尾'], 40: ['footer', '页尾'], 999: ['footer', '页尾'],
  };
  for (const [colStr, [segId, verdict]] of Object.entries(expectByCol)) {
    const col = Number(colStr);
    for (const key of ['old', 'new']) {
      const r = resolveColumn(key, col);
      assert.equal(r.status, 'ok', `${key} col${col} 应成功`);
      assert.equal(r.segmentId, segId, `${key} col${col} 段`);
      assert.equal(r.verdict, verdict, `${key} col${col} 结论`);
      assert.equal(r.sourceFree, segId === 'guide');
    }
  }
  // 列 12 的版本对应功能
  assert.equal(resolveColumn('old', 12).segmentId, 'fold');
  assert.equal(resolveColumn('old', 12).verdict, '折页');
  assert.equal(resolveColumn('new', 12).segmentId, 'seal');
  assert.equal(resolveColumn('new', 12).verdict, '印章');
  // 列 13–17 留在版本功能段
  for (const c of [13, 15, 17]) {
    assert.equal(resolveColumn('old', c).verdict, '折页');
    assert.equal(resolveColumn('new', c).verdict, '印章');
  }
  // 非法列
  assert.equal(resolveColumn('old', -1).status, 'invalid');
  assert.equal(resolveColumn('old', 1.5).status, 'invalid');
});

test('随题样例序列：依次得到 无源 → 折页/印章 → 页尾，且期望逐条满足', () => {
  const ordered = [];
  for (const item of sampleCases.sequence) {
    const row = routeAlert(item.alert);
    assert.equal(row.status, 'ok', `${item.id} 应路由成功：${row.message ?? ''}`);
    for (const [k, v] of Object.entries(item.expect)) {
      assert.equal(row[k], v, `${item.id} 的 ${k} 应为 ${JSON.stringify(v)}，实际 ${JSON.stringify(row[k])}`);
    }
    ordered.push({ id: item.id, verdict: row.verdict, releaseKey: row.releaseKey, column: row.column });
  }
  const first = (v) => ordered.findIndex((o) => o.verdict === v);
  assert.ok(first('无源') >= 0 && first('无源') < first('折页'));
  assert.ok(first('折页') < first('印章'));
  assert.ok(first('印章') < first('页尾'));
});

test('跨版本隔离：同列 12 的两条告警各自回到自己版本，绝不串版', () => {
  const oldRow = routeAlert({ release: '旧版', package: 'main', column: 12 });
  const newRow = routeAlert({ release: '新版', package: 'main', column: 12 });
  assert.equal(oldRow.releaseKey, 'old');
  assert.equal(oldRow.verdict, '折页');
  assert.equal(newRow.releaseKey, 'new');
  assert.equal(newRow.verdict, '印章');
  // 用合成发布号同样成立
  assert.equal(routeAlert({ release: 'PUB-20260115', package: 'main', column: 12 }).verdict, '折页');
  assert.equal(routeAlert({ release: 'PUB-20261120', package: 'main', column: 12 }).verdict, '印章');
});

test('坏三元组防御：未知发布号 / 错包名 / 坏位置都返回结构化 invalid', () => {
  const cases = [
    { release: 'PUB-UNKNOWN', package: 'main', column: 12, stage: 'release' },
    { release: 'old', package: 'not-main', column: 12, stage: 'package' },
    { release: 'old', package: 'main', position: 'abc', stage: 'position' },
    { release: 'old', package: '', column: 12, stage: 'package' },
    { release: '', package: 'main', column: 12, stage: 'release' },
  ];
  for (const c of cases) {
    const row = routeAlert(c);
    assert.equal(row.status, 'invalid', `应 invalid：${JSON.stringify(c)}，得到 ${row.status}`);
    assert.equal(row.stage, c.stage);
    assert.ok(typeof row.message === 'string' && row.message.length > 0);
  }
});

test('37 条交错夹具完整性与逐条期望映射', () => {
  assert.equal(alertsFixture.length, 37);
  const ids = alertsFixture.map((a) => a.id);
  assert.equal(new Set(ids).size, 37, '告警 ID 唯一');

  const expected = {
    A01: ['old', 'guide', '无源', 3], A02: ['new', 'seal', '印章', 12],
    A03: ['old', 'fold', '折页', 12], A04: ['new', 'footer', '页尾', 30],
    A05: ['old', 'footer', '页尾', 30], A06: ['old', 'guide', '无源', 7],
    A07: ['new', 'guide', '无源', 7], A08: ['old', 'lead', '正文前段', 8],
    A09: ['new', 'lead', '正文前段', 8], A10: ['old', 'lead', '正文前段', 11],
    A11: ['new', 'lead', '正文前段', 11], A12: ['old', 'guide', '无源', 0],
    A13: ['new', 'guide', '无源', 0], A14: ['old', 'fold', '折页', 13],
    A15: ['new', 'seal', '印章', 13], A16: ['old', 'fold', '折页', 17],
    A17: ['new', 'seal', '印章', 17], A18: ['old', 'body', '正文后段', 18],
    A19: ['new', 'body', '正文后段', 18], A20: ['old', 'body', '正文后段', 23],
    A21: ['new', 'body', '正文后段', 23], A22: ['old', 'footer', '页尾', 24],
    A23: ['new', 'footer', '页尾', 24], A24: ['old', 'footer', '页尾', 25],
    A25: ['new', 'footer', '页尾', 25], A26: ['old', 'footer', '页尾', 40],
    A27: ['new', 'footer', '页尾', 40], A28: ['old', 'footer', '页尾', 999],
    A29: ['new', 'footer', '页尾', 999], A30: ['old', 'guide', '无源', 1],
    A31: ['new', 'guide', '无源', 2], A32: ['old', 'fold', '折页', 12],
    A33: ['new', 'seal', '印章', 12], A34: ['old', 'guide', '无源', 6],
    A35: ['new', 'guide', '无源', 6], A36: ['old', 'fold', '折页', 12],
    A37: ['new', 'footer', '页尾', 30],
  };
  const releaseCount = { old: 0, new: 0 };
  let transitions = 0;
  let prev = null;
  for (const alert of alertsFixture) {
    const row = routeAlert(alert);
    assert.equal(row.status, 'ok', `${alert.id} 必须路由成功：${row.message ?? ''}`);
    const exp = expected[alert.id];
    assert.ok(exp, `缺少 ${alert.id} 的期望`);
    assert.deepEqual([row.releaseKey, row.segmentId, row.verdict, row.column], exp, `${alert.id} 映射不符`);
    releaseCount[row.releaseKey] += 1;
    if (prev && prev !== row.releaseKey) transitions += 1;
    prev = row.releaseKey;
  }
  assert.deepEqual(releaseCount, { old: 19, new: 18 });
  assert.ok(transitions >= 10, `交错应产生足够版本切换，实际 ${transitions}`);
});

test('路由结论与处理顺序无关：正序 / 逆序 / 乱序投影一致', () => {
  const projection = (list) => list.map((a) => {
    const r = routeAlert(a);
    return [a.id, r.status, r.releaseKey, r.column, r.segmentId, r.verdict];
  });
  const forward = projection(alertsFixture);
  const reversed = projection([...alertsFixture].reverse());
  // 逆序只是改变处理顺序，按 id 排序后必须完全一致
  const byId = (p) => [...p].sort((a, b) => a[0].localeCompare(b[0]));
  assert.deepEqual(byId(reversed), byId(forward));
  // 固定伪随机乱序
  let seed = 20261211;
  const rand = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
  const shuffled = [...alertsFixture].sort(() => rand() - 0.5);
  assert.deepEqual(byId(projection(shuffled)), byId(forward));
});

test('summarizeRows 统计正确', () => {
  const rows = alertsFixture.map(routeAlert);
  const s = summarizeRows(rows);
  assert.equal(s.total, 37);
  assert.equal(s.ok, 37);
  assert.equal(s.invalid, 0);
  assert.equal(s.byRelease.old, 19);
  assert.equal(s.byRelease.new, 18);
  assert.equal(s.byVerdict['无源'], 9); // A01,A06,A07,A12,A13,A30,A31,A34,A35
});
