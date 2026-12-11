// 抽取 HTML 内联 <script type="module">，用 node --check 做语法验证（不执行 DOM）。
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { readFile, writeFile, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { execFile } from 'node:child_process';

const execFileAsync = promisify(execFile);
const root = dirname(dirname(fileURLToPath(import.meta.url)));

describe('HTML 内联模块语法检查', () => {
  it('三个页面的内联 ESM 均通过 node --check', async () => {
    const dir = await mkdtemp(join(tmpdir(), 'inline-check-'));
    try {
      for (const htmlFile of ['index.html', 'public.html', 'browser-tests.html']) {
        const html = await readFile(join(root, htmlFile), 'utf8');
        const matches = [...html.matchAll(/<script type="module">([\s\S]*?)<\/script>/g)];
        assert.ok(matches.length >= 1, `${htmlFile} 应包含内联模块`);
        for (let i = 0; i < matches.length; i += 1) {
          const target = join(dir, `${htmlFile}.${i}.mjs`);
          await writeFile(target, matches[i][1]);
          await execFileAsync(process.execPath, ['--check', target]);
        }
      }
    } finally {
      await rm(dir, { recursive: true, force: true });
    }
  });
});
