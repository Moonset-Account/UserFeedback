/**
 * tools/check-browser-scripts.mjs — 静态语法检查
 * 提取 index.html 与 tests/browser/runner.html 中的 <script type="module"> 内容，
 * 写入临时 .mjs 后用 node --check 验证语法（不执行、不联网）。
 */
import { readFile, writeFile, mkdtemp, rm } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { tmpdir } from 'node:os';
import { execFileSync } from 'node:child_process';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const targets = [
  join(root, 'index.html'),
  join(root, 'tests', 'browser', 'runner.html'),
];
const dir = await mkdtemp(join(tmpdir(), 'paper-check-'));
let index = 0;
try {
  for (const file of targets) {
    const html = await readFile(file, 'utf8');
    const re = /<script\b[^>]*>([\s\S]*?)<\/script>/g;
    let m;
    while ((m = re.exec(html)) !== null) {
      const tmp = join(dir, `snippet-${index++}.mjs`);
      await writeFile(tmp, m[1]);
      execFileSync(process.execPath, ['--check', tmp], { stdio: 'pipe' });
      console.log('语法 OK:', file);
    }
  }
} finally {
  await rm(dir, { recursive: true, force: true });
}
