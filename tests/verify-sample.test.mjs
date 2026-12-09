// 独立核验测试：不复用 fragment.js 的构建函数，而是以“第二套实现”直接解析
// 落盘的样例文件（tests/sample-public-excerpt.html），等价于
// verify_fragment.py 的核验口径，保证构建器与解析器不是同一份自证逻辑。
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const OPEN_TAG = '<textarea readonly>';
const CLOSE_TAG = '</textarea>';
const MAX_BYTES = 1274;
const BOX_COUNT = 24;
const INTERNAL_MARKERS = [
  '【内部底稿·禁止公开】',
  '机密待定稿',
  'SECRET-',
  '请勿随公开片段流出',
];
const BANNED_TOKENS = [
  '<script', 'javascript:', 'http://', 'https://',
  '<iframe', '<img', '<a ', '<button',
];

// 独立解析：手写扫描 + 两条浏览器规则（吞首个 LF、实体解码）。
function independentlyParse(fragment) {
  const boxes = [];
  let cursor = 0;
  for (;;) {
    const start = fragment.indexOf(OPEN_TAG, cursor);
    if (start === -1) break;
    const contentStart = start + OPEN_TAG.length;
    const end = fragment.indexOf(CLOSE_TAG, contentStart);
    assert.notEqual(end, -1);
    let raw = fragment.slice(contentStart, end);
    if (raw.charCodeAt(0) === 10) raw = raw.slice(1);
    raw = raw.replace(/&lt;/g, '<').replace(/&amp;/g, '&');
    boxes.push(raw);
    cursor = end + CLOSE_TAG.length;
  }
  return boxes;
}

const fragmentBytes = readFileSync(join(here, 'sample-public-excerpt.html'));
const proofBytes = readFileSync(join(here, 'sample-proof.txt'));
const fragment = fragmentBytes.toString('utf8');
const proof = proofBytes.toString('utf8');

test('样例为合法 UTF-8 且体积不超过 1274 字节', () => {
  assert.equal(Buffer.byteLength(fragmentBytes), fragmentBytes.length);
  assert.ok(fragmentBytes.length <= MAX_BYTES,
    `实际 ${fragmentBytes.length} 字节`);
});

test('样例恰好包含 24 个开闭配对的只读框', () => {
  assert.equal(fragment.split(OPEN_TAG).length - 1, BOX_COUNT);
  assert.equal(fragment.split(CLOSE_TAG).length - 1, BOX_COUNT);
});

test('样例源码零内部底稿标记', () => {
  for (const marker of INTERNAL_MARKERS) {
    assert.ok(!fragment.includes(marker), `残留：${marker}`);
  }
});

test('样例源码零可执行标签、零外部 URL scheme', () => {
  const lowered = fragment.toLowerCase();
  for (const token of BANNED_TOKENS) {
    assert.ok(!lowered.includes(token), `包含禁止内容：${token}`);
  }
});

test('字面 & 仅以实体存在，未出现未转义的 "& " 文本', () => {
  assert.ok(fragment.includes('&amp;'));
  assert.ok(!fragment.includes('& <'));
});

test('独立解析后 24 框逐字等于校样（含首/末空行、空格、emoji、&、<）', () => {
  const boxes = independentlyParse(fragment);
  assert.equal(boxes.length, BOX_COUNT);
  for (const [i, value] of boxes.entries()) {
    assert.equal(value, proof, `第 ${i + 1} 框不一致`);
  }
  assert.equal(proof.charCodeAt(0), 10);
  assert.equal(proof.charCodeAt(proof.length - 1), 10);
  assert.ok(proof.includes('<  😀'));
});
