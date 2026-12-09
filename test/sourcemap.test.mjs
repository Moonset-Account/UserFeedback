import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseSourceMap, parseMappings, isNoOriginSource } from '../src/core/sourcemap.js';
import { loadShippedSourceMap } from './helpers.mjs';

test('解析提交的 map：15 段、11 个显式无原稿、4 个原稿映射', async () => {
  const sm = await loadShippedSourceMap();
  assert.equal(sm.segments.length, 15);

  const noOrigin = sm.segments.filter((s) => s.originKind === 'no-original');
  const original = sm.segments.filter((s) => s.originKind === 'original');
  assert.equal(noOrigin.length, 11);
  assert.equal(original.length, 4);
  for (const seg of noOrigin) {
    assert.equal(seg.reason, 'one-field-segment');
    assert.equal(seg.source, null);
    assert.equal(seg.sourceLine, null);
  }
  assert.deepEqual(
    original.map((s) => [s.generatedColumn, s.source, s.sourceLine]),
    [
      [160, 'jia.js', 3],
      [211, 'yi.js', 3],
      [263, 'jia.js', 4],
      [314, 'yi.js', 4],
    ],
  );
});

test('相对状态跨 segment 持续、生成列每行重置', () => {
  // 第 1 行：col0 无原稿(A)；col10 映射 sources[0] 原行 2（零基 1）：
  //   字段增量 [10, 0, +1, 0] → U A C A（encode(10)=U, encode(1)=C）
  // 第 2 行：生成列重置为 0；映射 sources[1] 原行 1（零基 0），
  //   原行状态从 1 回到 0，增量 -1 → encode(-1)=D：[0,+1,-1,0] → A C D A
  const mappings = 'A,UACA;ACDA';
  const segments = parseMappings(mappings);
  assert.deepEqual(
    segments.map((s) => [s.generatedLine, s.generatedColumn, s.originKind, s.sourceIndex, s.sourceLine]),
    [
      [1, 0, 'no-original', null, null],
      [1, 10, 'original', 0, 2],
      [2, 0, 'original', 1, 1],
    ],
  );
});

test('显式哨兵来源（非标准但明确标记）同样判为无原稿', () => {
  const map = {
    version: 3,
    sources: ['app.js', '__no_original__', 'wrapper://runtime'],
    names: [],
    // 段0 col0 映射 sources[1]：[0,1,0,0] → A C A A
    // 段1 col20 映射 sources[2]：genDelta20→? encode(20): unsigned40 → payload8? 40&31=8,>>5=1 → digit 8|32=40='o', next B → 'oB'; srcDelta +1 → C; line delta 0 → A; col 0 → A
    mappings: 'ACAA,oBCAA',
  };
  const sm = parseSourceMap(map);
  const byCol = new Map(sm.segments.map((s) => [s.generatedColumn, s]));
  assert.equal(byCol.get(0).originKind, 'no-original');
  assert.equal(byCol.get(0).reason, 'explicit-source-marker');
  assert.equal(byCol.get(20).originKind, 'no-original');
  assert.equal(byCol.get(20).reason, 'explicit-source-marker');
  assert.equal(isNoOriginSource(null), true);
  assert.equal(isNoOriginSource('no-original:'), true);
  assert.equal(isNoOriginSource('jia.js'), false);
});

test('非法 map 输入抛错而不是静默错误归因', () => {
  assert.throws(() => parseSourceMap({ version: 2, mappings: 'A' }), /version 3/);
  assert.throws(() => parseSourceMap({ version: 3 }), /mappings/);
  assert.throws(() => parseSourceMap('{not json'), /JSON/);
  assert.throws(() => parseMappings('A?'), /非法字符/);
  assert.throws(() => parseMappings('A,ZZ'), /字段数必须为 1\/4\/5/); // Z 是合法字符但拼成 2 字段
  assert.throws(() => parseMappings('A,ABC'), /字段数/);
});
