import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Buffer } from 'node:buffer';
import { buildPlan, JIA_SOURCE, YI_SOURCE, ATOMS } from '../src/core/fixture-plan.js';
import { parseSourceMap } from '../src/core/sourcemap.js';
import {
  readDataText,
  readDataTextSync,
  dataPath,
} from './helpers.mjs';

const plan = buildPlan();

test('两个原稿单元都恰好 128 字节且与磁盘文件逐字符一致', async () => {
  assert.equal(Buffer.byteLength(JIA_SOURCE, 'utf8'), 128, 'jia 计划正文 128B');
  assert.equal(Buffer.byteLength(YI_SOURCE, 'utf8'), 128, 'yi 计划正文 128B');

  const jiaOnDisk = await readDataText('jia.js');
  const yiOnDisk = await readDataText('yi.js');
  assert.equal(jiaOnDisk, JIA_SOURCE);
  assert.equal(yiOnDisk, YI_SOURCE);
  assert.equal(Buffer.byteLength(jiaOnDisk, 'utf8'), 128);
  assert.equal(Buffer.byteLength(yiOnDisk, 'utf8'), 128);

  // 关键错误行确实存在且行号固定
  const jiaLines = jiaOnDisk.split('\n');
  const yiLines = yiOnDisk.split('\n');
  assert.match(jiaLines[2], /JIA_NEG/); // 第 3 行（数组下标 2）
  assert.match(jiaLines[3], /JIA_ZERO/); // 第 4 行
  assert.match(yiLines[2], /YI_EMPTY/);
  assert.match(yiLines[3], /YI_X/);
});

test('bundle.js 是单一物理行且与 atom 计划拼接结果一致', async () => {
  const bundleOnDisk = await readDataText('bundle.js');
  const withoutTrailingNewline = bundleOnDisk.replace(/\n+$/, '');
  assert.ok(!withoutTrailingNewline.includes('\n'), 'bundle 代码体不含换行');
  assert.ok(!withoutTrailingNewline.includes('\r'), 'bundle 代码体不含回车');
  assert.equal(withoutTrailingNewline, plan.bundle);
  assert.equal(ATOMS.length, 15);
  // 行尾保留一个换行（常规文本文件），代码本体仍是一行
  assert.equal(bundleOnDisk.endsWith('\n'), true);
});

test('磁盘 bundle.js.map 与计划编码逐字符一致，且为 v3 标准 map', async () => {
  const mapJson = JSON.parse(await readDataText('bundle.js.map'));
  assert.equal(mapJson.version, 3);
  assert.equal(mapJson.file, 'bundle.js');
  assert.deepEqual(mapJson.sources, ['jia.js', 'yi.js']);
  assert.equal(mapJson.mappings, plan.mappings, '手写/提交的 mappings 必须等于计划编码');
  assert.ok(!('sourcesContent' in mapJson), 'map 不得内嵌原稿正文（数据最小化）');

  const parsed = parseSourceMap(mapJson);
  assert.equal(parsed.segments.length, 15);
});

test('manifest.json 的列区间表与计划一致', async () => {
  const manifest = JSON.parse(await readDataText('manifest.json'));
  assert.equal(manifest.unitByteSize, 128);
  assert.equal(manifest.segments.length, plan.segments.length);
  for (let i = 0; i < plan.segments.length; i += 1) {
    const onDisk = manifest.segments[i];
    const canonical = plan.segments[i];
    assert.equal(onDisk.id, canonical.id, `segment#${i} id`);
    assert.equal(onDisk.kind, canonical.kind, `segment#${i} kind`);
    assert.equal(onDisk.generatedColumn, canonical.generatedColumn, `segment#${i} col`);
    assert.equal(onDisk.intervalEnd, canonical.intervalEnd, `segment#${i} end`);
    assert.equal(onDisk.source, canonical.source, `segment#${i} source`);
    assert.equal(onDisk.sourceLine, canonical.sourceLine, `segment#${i} line`);
  }
  assert.equal(manifest.noOriginalRanges.length, plan.noOriginalRanges.length);
  assert.equal(manifest.scenarios.length, 5);
});

test('计划几何：同一生成行上甲、乙、包装段交错出现', () => {
  const line = plan.segments.every((s) => s.generatedLine === 1);
  assert.ok(line);
  const originalSequence = plan.segments
    .filter((s) => s.kind === 'original')
    .map((s) => `${s.source}:${s.sourceLine}`);
  assert.deepEqual(originalSequence, [
    'jia.js:3',
    'yi.js:3',
    'jia.js:4',
    'yi.js:4',
  ]);
  const wrapCount = plan.segments.filter((s) => s.kind === 'wrap').length;
  assert.equal(wrapCount, 11, '15 个 segment 中 11 个是显式无原稿包装段');

  // 每个原稿 atom 的文本恰好填满它到下一个 segment 之间的区间
  for (const seg of plan.segments) {
    if (seg.kind !== 'original') continue;
    assert.equal(seg.textLength, seg.intervalEnd - seg.generatedColumn, `${seg.id} 区间与原文等长`);
  }
});

test('数据文件都位于 data/ 且可被静态服务器按路径读取', () => {
  for (const name of ['jia.js', 'yi.js', 'bundle.js', 'bundle.js.map', 'manifest.json']) {
    const text = readDataTextSync(name);
    assert.ok(text.length > 0, `${name} 非空`);
  }
  assert.ok(dataPath('bundle.js.map').endsWith('bundle.js.map'));
});
