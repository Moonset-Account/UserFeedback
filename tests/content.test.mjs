/* 断言：三份封面与正文在字节层面都各自不同，且每个 2048 字节。
 * 用于防止合成内容退化成“同名同内容”，让肉眼与网络面板都失去区分度。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SITE = path.resolve(HERE, '..', 'site');
const demo = JSON.parse(fs.readFileSync(path.join(SITE, 'data/demo.json'), 'utf8'));

test('三份封面 2048 B 且两两不同；三份正文 2048 B、首行修订各不相同', () => {
  const covers = [];
  const bodies = [];
  for (const rev of demo.revisions) {
    const dir = path.join(SITE, 'content', rev.addr);
    const idx = JSON.parse(fs.readFileSync(path.join(dir, 'index.json'), 'utf8'));
    const cover = fs.readFileSync(path.join(dir, idx.cover));
    const body = fs.readFileSync(path.join(dir, idx.body));
    assert.equal(cover.length, 2048, rev.rev + ' 封面');
    assert.equal(body.length, 2048, rev.rev + ' 正文');
    assert.match(body.toString('utf8'), new RegExp('^修订 ' + rev.rev + ' '));
    assert.match(cover.toString('utf8'), new RegExp('<title>' + rev.rev + ' · '));
    covers.push(cover.toString('base64'));
    bodies.push(body.toString('base64'));
  }
  assert.equal(new Set(covers).size, 3, '三份封面必须互不相同');
  assert.equal(new Set(bodies).size, 3, '三份正文必须互不相同');
});

test('内容与清单声明一致：每个印位的地址都能落到指定修订', () => {
  for (const rev of demo.revisions) {
    const dir = path.join(SITE, 'content', rev.addr);
    const idx = JSON.parse(fs.readFileSync(path.join(dir, 'index.json'), 'utf8'));
    assert.equal(idx.rev, rev.rev);
    assert.equal(idx.label, rev.label);
    assert.equal(idx.bytes.cover, 2048);
    assert.equal(idx.bytes.body, 2048);
  }
});

test('demo 清单的印位数量与命名分布符合题面场景', () => {
  assert.equal(demo.slots.length, 37);
  const addrs = new Set(demo.slots.map((s) => s.addr));
  assert.equal(addrs.size, 3);
  // 每个地址都被多个印位引用
  for (const addr of addrs) {
    const n = demo.slots.filter((s) => s.addr === addr).length;
    assert.ok(n >= 2, addr + ' 只被 ' + n + ' 个印位引用');
  }
  // 同名不同修订
  const revOf = (addr) => demo.revisions.find((r) => r.addr === addr).rev;
  const byName = new Map();
  for (const s of demo.slots) {
    if (!byName.has(s.name)) byName.set(s.name, new Set());
    byName.get(s.name).add(revOf(s.addr));
  }
  const collisions = [...byName.entries()].filter(([, revs]) => revs.size > 1);
  assert.ok(collisions.length >= 1, '应存在同名不同修订');
  // 同修订不同显示名
  const byRev = new Map();
  for (const s of demo.slots) {
    const rev = revOf(s.addr);
    if (!byRev.has(rev)) byRev.set(rev, new Set());
    byRev.get(rev).add(s.name);
  }
  assert.ok([...byRev.values()].every((names) => names.size > 1), '每个修订都应被多个不同显示名使用');
});
