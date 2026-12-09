import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { transform, scanForInternalReferences } from '../../src/engine.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const sourcePath = join(root, 'source', 'manuscript.html');
const distDir = join(root, 'dist');
const distPath = join(distDir, 'paper-public-excerpt.html');

let built;
test('构建: 从合成源稿生成 dist/paper-public-excerpt.html', async () => {
  const source = await readFile(sourcePath, 'utf8');
  built = transform(source);
  assert.equal(built.report.violations.length, 0, '转换违例应为空');
  await mkdir(distDir, { recursive: true });
  await writeFile(distPath, built.html, 'utf8');
  const onDisk = await readFile(distPath, 'utf8');
  assert.equal(onDisk, built.html, '磁盘产物必须与引擎输出逐字节一致');
});

test('构建产物: 标题、语言与独立文档结构', () => {
  assert.match(built.html, /^<!doctype html>/i);
  assert.match(built.html, /<html lang="zh-CN">/);
  assert.match(built.html, /<title>纸的博物志（排印源稿） · 公开节选<\/title>/);
  assert.match(built.html, /<meta charset="utf-8">/);
});

test('构建产物: 仅含 3 条公开底色规则，值与源稿底色逐一相等', () => {
  const rules = built.html.match(/\.surface-\d\s*\{\s*background-color:\s*#[0-9a-f]{6};\s*\}/g);
  assert.equal(rules.length, 3);
  assert.ok(built.html.includes('.surface-1 { background-color: #f4ead5; }'));
  assert.ok(built.html.includes('.surface-2 { background-color: #ead9bd; }'));
  assert.ok(built.html.includes('.surface-3 { background-color: #dfe7e2; }'));
  assert.equal(built.report.matchedPaperRuleCount, 3);
});

test('构建产物: 数据最小化静态终检全部零命中', () => {
  const html = built.html;
  assert.deepEqual(scanForInternalReferences(html), []);
  assert.ok(!/url\s*\(/i.test(html), '无 url()');
  assert.ok(!/background-image/i.test(html), '无 background-image');
  assert.ok(!html.includes('<!--'), '无 HTML 注释');
  assert.ok(!/<script/i.test(html), '无脚本');
  assert.ok(!/https?:\/\//i.test(html), '无任何外部绝对 URL');
  for (const token of ['internal', 'intra.sample', 'texture', 'figure-proof', 'var(']) {
    assert.ok(!html.toLowerCase().includes(token.toLowerCase()), `令牌零残留: ${token}`);
  }
  // proof-* 类名不得出现在元素属性上（正文“证明”等正常中文词汇不受影响）
  assert.ok(!/class="[^"]*proof/.test(html), '无 proof-* 类残留');
});

test('构建产物: 37 段文字与源稿逐段一致且顺序不变', async () => {
  const source = await readFile(sourcePath, 'utf8');
  const paras = (html) => {
    const out = [];
    const re = /<p[^>]*>([\s\S]*?)<\/p>/g;
    let m;
    while ((m = re.exec(html)) !== null) {
      out.push(m[1].replace(/<[^>]+>/g, '').trim());
    }
    return out;
  };
  const srcParas = paras(source);
  const outParas = paras(built.html);
  assert.equal(srcParas.length, 37);
  assert.equal(outParas.length, 37);
  assert.deepEqual(outParas, srcParas);
});

test('构建产物: 第 24–37 段 surface 类按 1/2/3 循环交错', () => {
  const classes = [...built.html.matchAll(/<p class="(surface-\d)">/g)].map((m) => m[1]);
  // 带 surface 类的段落为 19–37（19/23 亦有公开色），取最后 14 个即 24–37
  const last14 = classes.slice(-14);
  const expected = Array.from({ length: 14 }, (_, i) => `surface-${(i % 3) + 1}`);
  assert.deepEqual(last14, expected);
});
