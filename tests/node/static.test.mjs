// Node 端静态核验：脚本正文体量、生成器幂等性、场景规则边界、源码结构（懒/急导入）。
import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { execFileSync } from 'node:child_process';

import {
  MODES,
  ALL_MODE_KEYS,
  INPUT_MIN,
  INPUT_MAX,
  ScenarioError,
  assertModes,
  assertInputCount,
  buildInputs,
  expectedModeBytes,
  eagerBaselineBytes,
  summarizeResources,
  loadedModeKeys,
} from '../../src/core/scenario.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');
const modesDir = join(root, 'src', 'modes');

describe('模式处理脚本正文体量', () => {
  test('轮廓=1024B、色阶=2048B、网版=4096B，合计 7 KiB', () => {
    const sizes = ALL_MODE_KEYS.map((key) => {
      const bytes = statSync(join(modesDir, MODES[key].script)).size;
      assert.equal(bytes, MODES[key].bytes, `${key} 体量不符`);
      return bytes;
    });
    assert.equal(sizes.reduce((a, b) => a + b, 0), 7 * 1024);
  });

  test('生成器幂等：重复运行后三个文件体量仍精确为 1/2/4 KiB', () => {
    const before = ALL_MODE_KEYS.map((key) => statSync(join(modesDir, MODES[key].script)).size);
    execFileSync(process.execPath, [join(root, 'tools', 'generate-modes.mjs')]);
    const after = ALL_MODE_KEYS.map((key) => statSync(join(modesDir, MODES[key].script)).size);
    assert.deepEqual(after, before);
    assert.deepEqual(after, [1024, 2048, 4096]);
  });

  test('三套脚本均可在 Node 中导入且导出正确标识', async () => {
    for (const key of ALL_MODE_KEYS) {
      const api = await import(join(modesDir, MODES[key].script));
      assert.equal(api.MODE_KEY, key);
      assert.equal(api.SCRIPT_BYTES, MODES[key].bytes);
      const out = api.processInput({ id: 7, value: 'x' });
      assert.equal(out.mode, key);
      assert.equal(out.marker, `${MODES[key].marker}#7`);
    }
  });
});

describe('场景规则边界', () => {
  test('输入数量 24 与 37 被接受，23/38/非整数/空值被拒绝', () => {
    assert.doesNotThrow(() => assertInputCount(INPUT_MIN));
    assert.doesNotThrow(() => assertInputCount(INPUT_MAX));
    assert.equal(buildInputs(24).length, 24);
    assert.equal(buildInputs(37).length, 37);
    for (const bad of [23, 38, -1, 0, 24.5, NaN, null, undefined]) {
      assert.throws(() => assertInputCount(bad), ScenarioError);
    }
  });

  test('模式列表：空/未知/重复/null 被拒绝', () => {
    for (const bad of [[], ['x'], ['contour', 'contour'], null, undefined]) {
      assert.throws(() => assertModes(bad), ScenarioError);
    }
    assert.doesNotThrow(() => assertModes(['contour', 'tone', 'screen']));
  });

  test('题面冷访问预算自洽：1+4=5KiB、2+4=6KiB、全套=7KiB', () => {
    assert.equal(expectedModeBytes(['contour', 'screen']), 5 * 1024);
    assert.equal(expectedModeBytes(['tone', 'screen']), 6 * 1024);
    assert.equal(expectedModeBytes(['contour', 'tone', 'screen']), 7 * 1024);
  });

  test('反模式基线：每线程 7 KiB，两线程 14 KiB，三线程 21 KiB', () => {
    assert.equal(eagerBaselineBytes(2), 14 * 1024);
    assert.equal(eagerBaselineBytes(3), 21 * 1024);
  });

  test('Resource Timing 汇总只统计 modes 目录脚本', () => {
    const summary = summarizeResources([
      { name: 'http://localhost/src/modes/contour.mjs?cold=a', decodedBodySize: 1024 },
      { name: 'http://localhost/src/modes/screen.mjs?cold=b', decodedBodySize: 4096 },
      { name: 'http://localhost/src/core/scenario.mjs', decodedBodySize: 999 },
    ]);
    assert.deepEqual(loadedModeKeys(summary).sort(), ['contour', 'screen']);
    assert.equal(summary['tone.mjs'].length, 0);
  });
});

describe('源码结构断言（代码分割）', () => {
  test('lazy-worker 顶层不静态导入任何 modes 脚本，仅动态 import()', () => {
    const src = readFileSync(join(root, 'src', 'workers', 'lazy-worker.mjs'), 'utf8');
    assert.doesNotMatch(src, /import\s+.*from\s+['"]\.\.\/modes\//);
    assert.match(src, /await import\(/);
  });

  test('eager-worker 顶层静态导入全部三套 modes 脚本', () => {
    const src = readFileSync(join(root, 'src', 'workers', 'eager-worker.mjs'), 'utf8');
    for (const key of ALL_MODE_KEYS) {
      assert.match(src, new RegExp(`import .*from '\\.\\./modes/${MODES[key].script}'`));
    }
  });

  test('controller 为每个打开模式创建一个全新 Worker，且懒路径指向 lazy-worker', () => {
    const src = readFileSync(join(root, 'src', 'core', 'controller.mjs'), 'utf8');
    assert.match(src, /modes\.map\(\(\) => spawnWorker/);
    assert.match(src, /LAZY_WORKER_URL = '\.\.\/workers\/lazy-worker\.mjs'/);
  });
});
