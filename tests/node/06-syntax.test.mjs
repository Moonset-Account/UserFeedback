import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, writeFile, mkdtemp, rm } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { tmpdir } from 'node:os';
import { execFileSync } from 'node:child_process';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');

test('浏览器页面内联模块通过 node --check 语法校验', async () => {
  const targets = [
    join(root, 'index.html'),
    join(root, 'tests', 'browser', 'runner.html'),
  ];
  const dir = await mkdtemp(join(tmpdir(), 'paper-check-'));
  let checked = 0;
  try {
    for (const file of targets) {
      const html = await readFile(file, 'utf8');
      const re = /<script\b[^>]*>([\s\S]*?)<\/script>/g;
      let m;
      while ((m = re.exec(html)) !== null) {
        const tmp = join(dir, `snippet-${checked++}.mjs`);
        await writeFile(tmp, m[1]);
        // 语法错误时 execFileSync 抛异常，测试即失败
        execFileSync(process.execPath, ['--check', tmp], { stdio: 'pipe' });
      }
    }
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
  assert.ok(checked >= 2, `应至少检查 2 个内联模块，实际 ${checked}`);
});

test('所有 JS 源文件通过 node --check', () => {
  const files = [
    join(root, 'src', 'engine.js'),
    join(root, 'tools', 'build.mjs'),
    join(root, 'tools', 'serve.mjs'),
    join(root, 'tools', 'check-browser-scripts.mjs'),
  ];
  for (const f of files) {
    assert.doesNotThrow(
      () => execFileSync(process.execPath, ['--check', f], { stdio: 'pipe' }),
      `语法检查失败: ${f}`,
    );
  }
});
