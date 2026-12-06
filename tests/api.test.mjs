import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import * as api from '../src/index.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

test('公开 API 导出完整且为预期类型', () => {
  for (const name of [
    'lit', 'litBits', 'boolLit', 'inputNode', 'op', 'arith', 'ite', 'logic', 'seq', 'convertNode', 'errorNode',
    'validateTree', 'optimize', 'execute', 'evaluate', 'compareTrees', 'differentialSweep', 'verifyOptimization',
    'ExprError', 'TreeError', 'ErrorCode',
    'bitsFromInt', 'valueToBits', 'coerceBits',
  ]) {
    assert.ok(name in api, `缺少导出 ${name}`);
  }
  assert.equal(typeof api.optimize, 'function');
  assert.equal(typeof api.execute, 'function');
  assert.equal(typeof api.compareTrees, 'function');
});

test('README 记录公开 API、运行方法与验证范围', () => {
  const readme = readFileSync(join(root, 'README.md'), 'utf8');
  for (const fragment of [
    '公开 API',
    'node --test tests/*.test.mjs',
    '读取次序',
    '第一次可观察错误',
    '位串',
    '8/16/32',
    'signed',
    'overflow',
  ]) {
    assert.ok(readme.includes(fragment), `README 缺少关键内容：${fragment}`);
  }
});

test('package.json 声明 ESM 测试脚本且无第三方依赖', () => {
  const pkg = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'));
  assert.equal(pkg.type, 'module');
  assert.match(pkg.scripts.test, /node --test tests\/\*\.test\.mjs/);
  assert.equal(pkg.dependencies, undefined, '不应声明运行时依赖');
  assert.equal(pkg.devDependencies, undefined, '不应声明开发依赖');
});
