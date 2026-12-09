/**
 * 纯逻辑单元测试（零依赖，node:test）：
 *   node --test tests/unit/
 * 覆盖主题色、合成目录边界（24 / 30 / 37）、双窗换位状态机与
 * 大量确定性交错序列下的不变量。
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  THEME_IDS,
  THEMES,
  hexToRgbString,
  expectedTitleColor,
  buildLabelSheetCSS,
} from '../../src/shared/themes.js';
import {
  MIN_LABEL_COUNT,
  MAX_LABEL_COUNT,
  DEFAULT_LABEL_COUNT,
  createLabelCatalog,
  clampCount,
} from '../../src/shared/labels.js';
import {
  createRoomModel,
  moveLabel,
  setRoomTheme,
  setDocumentTheme,
  setLinked,
  expectedColorForLabel,
  snapshotModel,
  generateInterleavingSteps,
  applySteps,
} from '../../src/shared/room-model.js';

test('主题定义：红/蓝/绿三色齐全且互不相同，hex→rgb 与 computed color 序列化一致', () => {
  assert.deepEqual(THEME_IDS, ['red', 'blue', 'green']);
  const colors = THEME_IDS.map((id) => THEMES[id].text);
  assert.equal(new Set(colors).size, 3);
  assert.equal(hexToRgbString('#d92d20'), 'rgb(217, 45, 32)');
  assert.equal(hexToRgbString('#1d4ed8'), 'rgb(29, 78, 216)');
  assert.equal(hexToRgbString('#15803d'), 'rgb(21, 128, 61)');
  for (const id of THEME_IDS) {
    const css = buildLabelSheetCSS(id);
    assert.match(css, new RegExp(`color: ${THEMES[id].text};`));
    assert.equal(expectedTitleColor(id), hexToRgbString(THEMES[id].text));
  }
});

test('数量边界：clampCount 把越界值收敛到 24..37，默认 30', () => {
  assert.equal(MIN_LABEL_COUNT, 24);
  assert.equal(MAX_LABEL_COUNT, 37);
  assert.equal(DEFAULT_LABEL_COUNT, 30);
  assert.equal(clampCount(24), 24);
  assert.equal(clampCount(37), 37);
  assert.equal(clampCount(1), 24);
  assert.equal(clampCount(999), 37);
  assert.equal(clampCount('abc'), 30);
  assert.equal(clampCount('31'), 31);
});

test('合成目录：24 / 30 / 37 边界数量正确，id 与标题唯一且同种子稳定', () => {
  for (const count of [24, 30, 37]) {
    const a = createLabelCatalog(count, 123);
    const b = createLabelCatalog(count, 123);
    assert.equal(a.length, count);
    assert.deepEqual(a, b, '同种子生成结果必须逐张一致（测试可做文字比对）');
    assert.equal(new Set(a.map((l) => l.id)).size, count, 'id 唯一');
    assert.equal(new Set(a.map((l) => l.title)).size, count, '标题唯一');
    assert.ok(a.every((l) => /^EL-\d{3}$/.test(l.id)));
    assert.ok(a.every((l) => l.code.startsWith('SYN-')));
    assert.ok(a.every((l) => typeof l.title === 'string' && l.title.length > 0));
    assert.ok(a.every((l) => l.desc.includes(l.code)));
  }
  const other = createLabelCatalog(30, 999);
  assert.notDeepEqual(createLabelCatalog(30, 1), other, '不同种子应产生不同组合');
});

test('房间模型初始态：全部展签在主窗、主题为红、联动开启', () => {
  const model = createRoomModel({ count: 30, theme: 'red' });
  assert.equal(model.locations.size, 30);
  for (const [id, loc] of model.locations) {
    assert.equal(loc, 'main', id);
  }
  assert.deepEqual(model.themes, { main: 'red', cast: 'red' });
  assert.equal(model.linked, true);
  assert.equal(expectedColorForLabel(model, 'EL-001'), 'rgb(217, 45, 32)');
  const snap = snapshotModel(model);
  assert.equal(snap.locations['EL-030'], 'main');
});

test('换位：真实记账、幂等不产生新操作语义、非法 id/目标抛错', () => {
  const model = createRoomModel({ count: 24 });
  const r1 = moveLabel(model, 'EL-001', 'cast');
  assert.deepEqual(r1, { id: 'EL-001', from: 'main', to: 'cast', moved: true, seq: 1 });
  assert.equal(model.locations.get('EL-001'), 'cast');
  assert.equal(expectedColorForLabel(model, 'EL-001'), expectedTitleColor('red'));

  const r2 = moveLabel(model, 'EL-001', 'cast');
  assert.equal(r2.moved, false, '已在目标文档时换位应幂等');
  assert.equal(model.opSeq, 2, '幂等调用仍记录序号但 moved=false（控制器据此跳过 DOM 操作）');

  moveLabel(model, 'EL-002', 'cast');
  moveLabel(model, 'EL-001', 'main');
  assert.equal(model.locations.get('EL-001'), 'main');
  assert.equal(model.locations.get('EL-002'), 'cast');

  assert.throws(() => moveLabel(model, 'EL-999', 'cast'), /未知展签/);
  assert.throws(() => moveLabel(model, 'EL-001', 'attic'), /未知目标文档/);
  assert.throws(() => createRoomModel({ theme: 'purple' }), /未知初始主题/);
  assert.throws(() => setRoomTheme(model, 'purple'), /未知主题/);
});

test('换色：联动时两文档同色；关闭联动后单文档换色互不影响', () => {
  const model = createRoomModel({ count: 30, theme: 'red', linked: true });
  setRoomTheme(model, 'blue', { source: 'cast' });
  assert.deepEqual(model.themes, { main: 'blue', cast: 'blue' });
  assert.equal(expectedColorForLabel(model, 'EL-001'), 'rgb(29, 78, 216)');

  setLinked(model, false);
  assert.equal(model.linked, false);
  // 关闭联动瞬间以主窗主题对齐（两者本就同为 blue）。
  setRoomTheme(model, 'green', { source: 'main', linked: false });
  assert.deepEqual(model.themes, { main: 'green', cast: 'blue' }, '非联动只改发起文档');
  assert.equal(expectedColorForLabel(model, 'EL-001'), 'rgb(21, 128, 61)');

  moveLabel(model, 'EL-001', 'cast');
  assert.equal(expectedColorForLabel(model, 'EL-001'), 'rgb(29, 78, 216)', '展签进入另一主题文档后取该文档当轮字色');

  setDocumentTheme(model, 'cast', 'green');
  assert.deepEqual(model.themes, { main: 'green', cast: 'green' });

  setLinked(model, true);
  assert.deepEqual(model.themes, { main: 'green', cast: 'green' }, '重新联动以主窗为准收敛');
});

test('交错序列 fuzz：24/30/37 张 × 多个种子 × 每步后全部不变量成立', () => {
  for (const count of [24, 30, 37]) {
    for (const seed of [1, 42, 20261209, 777]) {
      const model = createRoomModel({ count, theme: 'red', linked: true });
      const steps = generateInterleavingSteps({ count, steps: 120, seed });
      assert.equal(steps.length, 120);
      applySteps(model, steps);

      // 终态结构不变量
      assert.equal(model.locations.size, count);
      const ids = [...model.locations.keys()];
      assert.equal(new Set(ids).size, count);
      for (const id of ids) {
        const loc = model.locations.get(id);
        assert.ok(loc === 'main' || loc === 'cast');
        const theme = model.themes[loc];
        assert.ok(THEME_IDS.includes(theme));
        const expected = expectedTitleColor(theme);
        assert.match(expected, /^rgb\(\d+, \d+, \d+\)$/);
      }
      // 操作日志每条都有序号且可追溯
      assert.ok(model.log.length >= 120);
      for (const entry of model.log) assert.ok(entry.seq >= 1);
    }
  }
});

test('交错序列逐步断言：模拟“换位与换色交错”的关键时序', () => {
  const model = createRoomModel({ count: 30, theme: 'red' });
  const catalog = createLabelCatalog(30);

  // 1) 前 12 张投屏
  for (let i = 1; i <= 12; i += 1) moveLabel(model, catalog[i - 1].id, 'cast');
  for (let i = 1; i <= 12; i += 1) {
    assert.equal(expectedColorForLabel(model, catalog[i - 1].id), expectedTitleColor('red'));
  }
  // 2) 房间换蓝：两窗所有展签都应是蓝
  setRoomTheme(model, 'blue');
  for (const item of catalog) {
    assert.equal(expectedColorForLabel(model, item.id), expectedTitleColor('blue'), item.id);
  }
  // 3) EL-003 收回主窗；EL-013..020 投屏
  moveLabel(model, 'EL-003', 'main');
  for (let i = 13; i <= 20; i += 1) moveLabel(model, `EL-${String(i).padStart(3, '0')}`, 'cast');
  // 4) 由投屏侧发起换绿
  setRoomTheme(model, 'green', { source: 'cast' });
  for (const item of catalog) {
    assert.equal(expectedColorForLabel(model, item.id), expectedTitleColor('green'));
  }
  // 5) 同一张展签反复横跳 20 次，模型始终一致
  for (let k = 0; k < 20; k += 1) {
    moveLabel(model, 'EL-001', k % 2 === 0 ? 'cast' : 'main');
    const loc = model.locations.get('EL-001');
    assert.equal(expectedColorForLabel(model, 'EL-001'), expectedTitleColor(model.themes[loc]));
  }
  assert.equal(model.locations.size, 30);
});
