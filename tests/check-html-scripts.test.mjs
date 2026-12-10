// 提取 HTML 内联 <script type="module"> 做语法检查，防止浏览器测试页/入口页脚本出现语法错误。
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const here = join(fileURLToPath(new URL('.', import.meta.url)));
const files = [
  join(here, '..', 'index.html'),
  join(here, 'browser-tests.html'),
];

test('两个 HTML 入口的内联 module 脚本语法合法', () => {
  const dir = mkdtempSync(join(tmpdir(), 'html-check-'));
  try {
    let extracted = 0;
    for (const file of files) {
      const html = readFileSync(file, 'utf8');
      const re = /<script\b([^>]*)>([\s\S]*?)<\/script>/g;
      let m;
      let inlineModules = 0;
      while ((m = re.exec(html))) {
        if (!/type=["']module["']/.test(m[1])) continue;
        if (!m[2].trim()) continue; // 外链 module（src）无内联体，跳过
        const target = join(dir, `extracted-${extracted}.mjs`);
        writeFileSync(target, m[2]);
        execFileSync(process.execPath, ['--check', target], { stdio: 'pipe' });
        extracted += 1;
        inlineModules += 1;
      }
      if (file.endsWith('browser-tests.html')) {
        assert.ok(inlineModules >= 1, 'browser-tests.html 应包含内联 module 脚本');
      }
    }
    assert.ok(extracted >= 1, '至少应提取到 1 个内联 module 脚本');
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
