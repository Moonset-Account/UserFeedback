import test from 'node:test';
import assert from 'node:assert/strict';
import {
  GROUPS,
  LAYOUTS,
  LEAF_MODES,
  expectedEffectiveFullscreen,
  getGroup,
  normalizeLayout,
  normalizeMode,
  orderedGroups,
  resolveLeafAllow,
} from '../web/shared/embed-config.js';

test('配置：两组各含两页，分组 id 唯一', () => {
  assert.equal(GROUPS.length, 2);
  const ids = GROUPS.map((group) => group.id);
  assert.equal(new Set(ids).size, ids.length);
  assert.deepEqual(ids, ['narration', 'attribution']);
  for (const group of GROUPS) {
    assert.equal(group.leaves.length, 2, `${group.id} 应有两页`);
    const leafIds = group.leaves.map((leaf) => leaf.id);
    assert.equal(new Set(leafIds).size, leafIds.length);
    for (const leaf of group.leaves) {
      assert.match(leaf.src, /^\/previews\/[a-z-]+\.html$/);
      assert.ok(leaf.signature.length > 0, '每页都应有签名文字');
      assert.equal(leaf.requestsFullscreen, true, '两组的子页都声明需要全屏');
    }
  }
});

test('配置：祖先与本级声明共同决定有效资格', () => {
  const narration = getGroup('narration');
  const attribution = getGroup('attribution');
  assert.equal(narration.ancestorAllows, true);
  assert.equal(narration.localAllows, true);
  assert.equal(attribution.ancestorAllows, false);
  assert.equal(attribution.localAllows, false);

  // 两组合取：仅讲解组在声明模式下成立。
  assert.equal(expectedEffectiveFullscreen(narration, LEAF_MODES.DECLARED), true);
  assert.equal(expectedEffectiveFullscreen(attribution, LEAF_MODES.DECLARED), false);
});

test('配置：署名组即使本级声明允许，祖先禁止时仍为关闭', () => {
  const hypothetical = { ancestorAllows: false, localAllows: true };
  assert.equal(expectedEffectiveFullscreen(hypothetical, LEAF_MODES.DECLARED), false);
  const opposite = { ancestorAllows: true, localAllows: false };
  assert.equal(expectedEffectiveFullscreen(opposite, LEAF_MODES.DECLARED), false);
  const bothAllow = { ancestorAllows: true, localAllows: true };
  assert.equal(expectedEffectiveFullscreen(bothAllow, LEAF_MODES.DECLARED), true);
});

test('配置：第二级不再申请权限时，祖先声明仍然生效', () => {
  const narration = getGroup('narration');
  const attribution = getGroup('attribution');
  assert.equal(expectedEffectiveFullscreen(narration, LEAF_MODES.SILENT), true);
  assert.equal(expectedEffectiveFullscreen(attribution, LEAF_MODES.SILENT), false);
});

test('配置：silent 模式不写内页 allow，声明模式按分组写入', () => {
  const narration = getGroup('narration');
  const attribution = getGroup('attribution');
  assert.equal(resolveLeafAllow(narration, LEAF_MODES.DECLARED), 'fullscreen');
  assert.equal(resolveLeafAllow(attribution, LEAF_MODES.DECLARED), "fullscreen 'none'");
  assert.equal(resolveLeafAllow(narration, LEAF_MODES.SILENT), null);
  assert.equal(resolveLeafAllow(attribution, LEAF_MODES.SILENT), null);
});

test('配置：非法输入回落到安全默认值，未知分组返回 null', () => {
  assert.equal(normalizeLayout('nope'), LAYOUTS.SIDE_BY_SIDE);
  assert.equal(normalizeLayout(null), LAYOUTS.SIDE_BY_SIDE);
  assert.equal(normalizeLayout(LAYOUTS.SWAPPED), LAYOUTS.SWAPPED);
  assert.equal(normalizeMode('nope'), LEAF_MODES.DECLARED);
  assert.equal(normalizeMode(LEAF_MODES.SILENT), LEAF_MODES.SILENT);
  assert.equal(getGroup('unknown'), null);
  assert.equal(getGroup(''), null);
  assert.equal(getGroup(undefined), null);
  assert.equal(resolveLeafAllow(null, LEAF_MODES.DECLARED), null);
});

test('配置：次序互换只改变顺序，不改变权限结论', () => {
  const normal = orderedGroups(LAYOUTS.SIDE_BY_SIDE).map((group) => group.id);
  const swapped = orderedGroups(LAYOUTS.SWAPPED).map((group) => group.id);
  assert.deepEqual(normal, ['narration', 'attribution']);
  assert.deepEqual(swapped, ['attribution', 'narration']);
  assert.deepEqual(
    [...normal].sort(),
    [...swapped].sort(),
    '互换后集合应保持不变',
  );
  for (const layout of [LAYOUTS.SIDE_BY_SIDE, LAYOUTS.SWAPPED, 'unknown']) {
    for (const group of orderedGroups(layout)) {
      const expected = group.id === 'narration';
      assert.equal(expectedEffectiveFullscreen(group, LEAF_MODES.DECLARED), expected);
      assert.equal(expectedEffectiveFullscreen(group, LEAF_MODES.SILENT), expected);
    }
  }
});
