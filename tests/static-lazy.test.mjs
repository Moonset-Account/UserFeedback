// static-lazy.test.mjs — 核验动效包体积与“入口不静态引用”约束。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const src = path.join(root, 'src');
const packPath = path.join(src, 'anim-pack.mjs');
const BUDGET = 3 * 1024; // 题面：3KiB 动效包

test('动效包体积 ≤ 3KiB', async () => {
  const buf = await readFile(packPath);
  assert.ok(
    buf.byteLength <= BUDGET,
    `anim-pack.mjs 为 ${buf.byteLength} 字节，超出 3KiB（${BUDGET}）预算`,
  );
});

test('入口页面不静态引用动效包（首屏不传输）', async () => {
  const html = await readFile(path.join(root, 'index.html'), 'utf8');
  assert.ok(!html.includes('anim-pack'), 'index.html 不得出现 anim-pack 引用');
  assert.ok(!/<script[^>]+src=/i.test(html), '入口不得通过 <script src> 拉入模块');
});

test('除播放器外的模块均不引用动效包；播放器只使用动态 import', async () => {
  const files = (await readdir(src)).filter((f) => f.endsWith('.mjs'));
  for (const f of files) {
    const content = await readFile(path.join(src, f), 'utf8');
    const mentions = content.includes('anim-pack');
    if (f === 'subtitle-player.mjs') {
      assert.ok(mentions, '播放器应动态加载 anim-pack');
      assert.ok(/import\s*\(/.test(content), '必须使用动态 import()');
      assert.ok(!/from\s+['"][^'"]*anim-pack/.test(content), '不得静态 import anim-pack');
    } else if (f !== 'anim-pack.mjs') {
      assert.ok(!mentions, `${f} 不应引用动效包`);
    }
  }
});
