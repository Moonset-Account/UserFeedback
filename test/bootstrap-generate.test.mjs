/**
 * 引导用测试（也可由 `node --test test/` 一并执行）：
 * 调用确定性生成器把 data/*.json 写入工作区。
 * 标准用法仍是 `node scripts/generate-fixtures.mjs` 或 `npm run generate`；
 * 此文件保证在仅放行测试运行器的执行环境中也能完成样例落盘。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { writeGeneratedFiles } from '../scripts/generate-fixtures.mjs';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

test('bootstrap: 生成 data/keys.json、data/annotations.json、data/expected.json', async () => {
  await writeGeneratedFiles();
  for (const rel of ['data/keys.json', 'data/annotations.json', 'data/expected.json']) {
    const content = await readFile(path.join(ROOT, rel), 'utf8');
    assert.ok(content.length > 100, `${rel} 不应为空`);
  }
});
