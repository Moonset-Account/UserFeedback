// 纯逻辑测试：node --test（Node 内置测试运行器，无第三方依赖、不联网）。
// 运行：node --test tests/
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  escapeTextareaContent,
  normalizeNewlines,
  buildReadOnlyBox,
  buildPublicFragment,
  utf8ByteLength,
} from '../js/fragment.js';
import {
  BOX_COUNT,
  INTERNAL_MARKERS,
  APPROVED_PROOF,
  APPROVED_TEXTS,
} from '../js/proof-data.js';

// 模拟浏览器 HTML 解析器对 textarea 的两条规则：
//   1) 起始标签后的第一个 LF 被丢弃；
//   2) 内容按实体规则解码（&amp; &lt;）。
// 生成片段中所有 </textarea 都已被转义，因此按闭合标签切分是安全的。
function parseReadOnlyBoxes(fragment) {
  const OPEN = '<textarea readonly>';
  const CLOSE = '</textarea>';
  const decoded = [];
  let cursor = 0;
  while (true) {
    const start = fragment.indexOf(OPEN, cursor);
    if (start === -1) break;
    const contentStart = start + OPEN.length;
    const end = fragment.indexOf(CLOSE, contentStart);
    assert.notEqual(end, -1, '每个只读框必须正确闭合');
    let raw = fragment.slice(contentStart, end);
    if (raw.charCodeAt(0) === 10) raw = raw.slice(1); // 规则 2
    raw = raw.replace(/&lt;/g, '<').replace(/&amp;/g, '&'); // 规则：实体解码
    decoded.push(raw);
    cursor = end + CLOSE.length;
  }
  return decoded;
}

test('换行规范化：CRLF 与孤立 CR 统一为 LF，LF 保持不变', () => {
  assert.equal(normalizeNewlines('a\r\nb\rc\nd'), 'a\nb\nc\nd');
  assert.equal(normalizeNewlines('\r\n\r\n'), '\n\n');
  assert.equal(normalizeNewlines('无换行'), '无换行');
});

test('转义顺序正确：先 & 后 <，> 保持字面量', () => {
  assert.equal(escapeTextareaContent('& < >'), '&amp; &lt; >');
  assert.equal(escapeTextareaContent('&amp;'), '&amp;amp;');
  assert.equal(escapeTextareaContent('</textarea>'), '&lt;/textarea>');
});

test('首行空行：源码补一个前导 LF，解析器吞掉后恰好还原', () => {
  const box = buildReadOnlyBox('\n首行本来是空行');
  assert.equal(box, '<textarea readonly>\n\n首行本来是空行</textarea>');
  assert.deepEqual(parseReadOnlyBoxes(box), ['\n首行本来是空行']);
});

test('非空行开头：不补前导 LF', () => {
  const box = buildReadOnlyBox('直接开始');
  assert.equal(box, '<textarea readonly>直接开始</textarea>');
  assert.deepEqual(parseReadOnlyBoxes(box), ['直接开始']);
});

test('24 框同校样完整往返：空行/连续空格/emoji/&/< 逐字保留', () => {
  const fragment = buildPublicFragment(APPROVED_TEXTS);
  const parsed = parseReadOnlyBoxes(fragment);
  assert.equal(parsed.length, BOX_COUNT);
  for (const value of parsed) {
    assert.equal(value, APPROVED_PROOF);
    assert.equal(value.charCodeAt(0), 10, '首字符必须是 LF（首行为空行）');
    assert.equal(value.charCodeAt(value.length - 1), 10, '末字符必须是 LF');
    assert.ok(value.includes('<  '), '连续空格必须保留');
    assert.ok(value.includes('😀'), 'emoji 必须保留');
    assert.ok(value.includes('& <'), '字面 & 与 < 必须保留');
  }
});

test('字面 & 的实体往返：源码只见实体，取值仍是字面 &', () => {
  const box = buildReadOnlyBox('a & b');
  assert.ok(box.includes('a &amp; b'));
  assert.ok(!box.includes('a & b'));
  assert.deepEqual(parseReadOnlyBoxes(box), ['a & b']);
});

test('结构破坏与脚本注入在源码层面被转义为惰性文本', () => {
  const hostile = '</textarea><img src=x onerror=alert(1)>';
  const box = buildReadOnlyBox(hostile);
  // 尖括号必须全部实体化，因此注入物无法形成任何真实标签或事件属性；
  // "onerror" 作为文本内容保留恰恰证明逐字保真，不能作为禁止项。
  assert.ok(!box.includes('<img'), '片段源码不得出现注入标签');
  // 设计上只转义必需的 & 与 <（> 按 HTML 规范保留字面量）；所有左尖括号
  // 被实体化后，注入物无法开启任何真实标签。
  assert.ok(box.includes('&lt;/textarea'),
    '注入的闭合标签左尖括号必须实体化');
  assert.ok(box.includes('&lt;img'), '注入标签左尖括号必须实体化');
  // 框内只允许出现一个真实闭合标签（构建器自己加的结尾）。
  assert.equal(box.match(/<\/textarea>/g).length, 1);
  assert.deepEqual(parseReadOnlyBoxes(box), [hostile]);
});

test('框间分隔换行不属于任何框的值', () => {
  const fragment = buildPublicFragment(['第一框', '第二框']);
  assert.deepEqual(parseReadOnlyBoxes(fragment), ['第一框', '第二框']);
});

test('末尾连续空格与空文本边界逐字保留', () => {
  const cases = ['x  \n', '   ', '', '\n', '\n\n'];
  const fragment = buildPublicFragment(cases);
  assert.deepEqual(parseReadOnlyBoxes(fragment), cases);
});

test('完整公开片段 UTF-8 体积不超过 1274 字节（24 框同校样）', () => {
  const fragment = buildPublicFragment(APPROVED_TEXTS);
  const bytes = utf8ByteLength(fragment);
  assert.ok(
    bytes <= 1274,
    `片段体积 ${bytes} 字节超过 1274 字节上限`
  );
  // 输出实测值，便于人工核验；按当前合成校样为 1237 字节。
  console.log(`公开片段 UTF-8 实测体积：${bytes} 字节（上限 1274）`);
});

test('结构完整：声明、字符集与 24 个 readonly 框齐备', () => {
  const fragment = buildPublicFragment(APPROVED_TEXTS);
  assert.ok(fragment.startsWith('<!doctype html>'));
  assert.ok(fragment.includes('<meta charset="utf-8">'));
  assert.equal(fragment.match(/<textarea readonly>/g).length, BOX_COUNT);
  assert.equal(fragment.match(/<\/textarea>/g).length, BOX_COUNT);
});

test('数据最小化：源码零底稿标记、零脚本/事件/外部引用', () => {
  const fragment = buildPublicFragment(APPROVED_TEXTS);
  for (const marker of INTERNAL_MARKERS) {
    assert.ok(!fragment.includes(marker), `不得残留底稿标记：${marker}`);
  }
  // 禁止的是可被解析执行的真实标签/属性/外部方案；片段里唯一的标签就是
  // textarea 本身，其余尖括号均已实体化，因此按标签名与 URL scheme 检查。
  for (const banned of ['<script', 'javascript:', 'http://', 'https://',
    '<iframe', '<img', '<a ', '<button']) {
    assert.ok(!fragment.toLowerCase().includes(banned),
      `公开片段不得包含：${banned}`);
  }
});

test('CRLF 校样进入片段后与 LF 校样生成完全相同的源码', () => {
  const crlfProof = APPROVED_PROOF.replace(/\n/g, '\r\n');
  const fromCrlf = buildPublicFragment(Array(BOX_COUNT).fill(crlfProof));
  const fromLf = buildPublicFragment(APPROVED_TEXTS);
  assert.equal(fromCrlf, fromLf);
});

test('性能：构建 24 框远低于交互阈值，千框仍为线性耗时', () => {
  const t24Start = performance.now();
  buildPublicFragment(APPROVED_TEXTS);
  assert.ok(performance.now() - t24Start < 100);

  const thousand = Array.from({ length: 1000 }, () => APPROVED_PROOF);
  const t1000Start = performance.now();
  const big = buildPublicFragment(thousand);
  const elapsed = performance.now() - t1000Start;
  assert.ok(elapsed < 500, `千框构建耗时 ${elapsed}ms 超过 500ms`);
  assert.equal(parseReadOnlyBoxes(big).length, 1000);
});
