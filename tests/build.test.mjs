import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { buildSite } from '../tools/build-blocks.mjs';
import { BLOCK_BYTES, REVISION_ORDER } from '../lib/blocks.mjs';

test('构建产物：两代入口 + 四个 4096 字节块 + 清单', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'press-build-'));
  try {
    const manifest = buildSite({ publicDir: dir, releaseDir: path.join(dir, 'releases') });

    assert.deepEqual(
      manifest.generations.map((g) => g.rev),
      REVISION_ORDER,
    );
    for (const rev of REVISION_ORDER) {
      const html = fs.readFileSync(path.join(dir, 'entry', rev, 'index.html'), 'utf8');
      assert.ok(html.includes(`本页入口 ${rev}`), `${rev} 入口未烘焙修订号`);
      assert.ok(!html.includes('__REV__'), `${rev} 入口残留模板占位符`);
      assert.ok(!html.includes('__ENTRY_JSON__'), `${rev} 入口残留入口数据占位符`);
      const data = html.match(/<script type="application\/json" id="entry-data">(.*?)<\/script>/s);
      assert.ok(data, `${rev} 入口缺少入口数据`);
      const entry = JSON.parse(data[1]);
      assert.equal(entry.rev, rev);
      assert.equal(entry.blockBytes, BLOCK_BYTES);

      assert.equal(fs.statSync(path.join(dir, 'releases', `${rev}.layout.bin`)).size, BLOCK_BYTES);
      assert.equal(fs.statSync(path.join(dir, 'releases', `${rev}.verify.bin`)).size, BLOCK_BYTES);
    }
    assert.ok(fs.existsSync(path.join(dir, 'core.mjs')), '共享校验核心应被复制');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('构建产物：两代入口互不引用对方修订号', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'press-build-'));
  try {
    buildSite({ publicDir: dir, releaseDir: path.join(dir, 'releases') });
    const r1 = fs.readFileSync(path.join(dir, 'entry', 'R1', 'index.html'), 'utf8');
    const r2 = fs.readFileSync(path.join(dir, 'entry', 'R2', 'index.html'), 'utf8');
    assert.ok(!r1.includes('R2.'), 'R1 入口不应出现 R2 块路径');
    assert.ok(!r2.includes('R1.'), 'R2 入口不应出现 R1 块路径');
    assert.ok(!r1.includes('"rev":"R2"'));
    assert.ok(!r2.includes('"rev":"R1"'));
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('构建幂等：连续两次构建产生完全相同的清单与摘要', () => {
  const first = buildSite();
  const second = buildSite();
  assert.deepEqual(first, second);
  assert.equal(first.generations.length, 2);
});

test('仓库内 public/ 已提交产物与一次全新构建逐字节一致', () => {
  const repoPublic = path.join(process.cwd(), 'public');
  const fresh = fs.mkdtempSync(path.join(os.tmpdir(), 'press-fresh-'));
  try {
    buildSite({ publicDir: fresh, releaseDir: path.join(fresh, 'releases') });

    const files = [
      'core.mjs',
      'entry/R1/index.html',
      'entry/R2/index.html',
      'releases/manifest.json',
      'releases/R1.layout.bin',
      'releases/R1.verify.bin',
      'releases/R2.layout.bin',
      'releases/R2.verify.bin',
    ];
    for (const relative of files) {
      const committedPath = path.join(repoPublic, relative);
      assert.ok(fs.existsSync(committedPath), `public/${relative} 未提交，静态服务将 404`);
      const committed = fs.readFileSync(committedPath);
      const expected = fs.readFileSync(path.join(fresh, relative));
      assert.ok(committed.equals(expected), `public/${relative} 与全新构建不一致`);
    }
  } finally {
    fs.rmSync(fresh, { recursive: true, force: true });
  }
});
