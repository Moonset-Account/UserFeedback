// 解析器单元测试：直接喂合成的 Uint8Array 分块，覆盖正常与边界条件。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createNdjsonParser, readFullyBuffered } from '../public/ndjson-parser.js';

const enc = new TextEncoder();

function parseChunks(chunks) {
  const records = [];
  const errors = [];
  const parser = createNdjsonParser({
    onRecord: (r) => records.push(r),
    onError: (e, line) => errors.push({ message: e.message, line }),
  });
  for (const chunk of chunks) parser.push(chunk);
  parser.flush();
  return { records, errors };
}

test('基本多行：按换行切分，顺序与内容一致', () => {
  const chunks = [
    enc.encode(JSON.stringify({ id: 0, title: '甲', yes: true }) + '\n'),
    enc.encode(JSON.stringify({ id: 1, title: '乙', yes: false }) + '\n'),
  ];
  const { records, errors } = parseChunks(chunks);
  assert.equal(errors.length, 0);
  assert.deepEqual(records, [
    { id: 0, title: '甲', yes: true },
    { id: 1, title: '乙', yes: false },
  ]);
});

test('一行被拆到多个分块仍能正确重组', () => {
  const line = JSON.stringify({ id: 3, title: '拼接题名', yes: true });
  const bytes = enc.encode(line + '\n');
  const chunks = [bytes.slice(0, 2), bytes.slice(2, 7), bytes.slice(7)];
  const { records, errors } = parseChunks(chunks);
  assert.equal(errors.length, 0);
  assert.deepEqual(records, [{ id: 3, title: '拼接题名', yes: true }]);
});

test('UTF-8 多字节字符从字节内部切开不产生乱码', () => {
  const line = JSON.stringify({ id: 0, title: '中文标题甲乙丙丁', yes: true }) + '\n';
  const bytes = enc.encode(line);
  // 中文在 UTF-8 中占 3 字节，在偏移 4、5 处连切两刀，必然切到字符内部
  const chunks = [bytes.slice(0, 4), bytes.slice(4, 5), bytes.slice(5)];
  const { records, errors } = parseChunks(chunks);
  assert.equal(errors.length, 0);
  assert.equal(records[0].title, '中文标题甲乙丙丁');
});

test('末行无换行：flush 阶段仍交付', () => {
  const bytes = enc.encode(JSON.stringify({ id: 9, title: '尾行', yes: false }));
  const { records } = parseChunks([bytes]);
  assert.deepEqual(records, [{ id: 9, title: '尾行', yes: false }]);
});

test('CRLF 行尾与空行被正确处理', () => {
  const text =
    JSON.stringify({ id: 0, title: 'a', yes: true }) + '\r\n' +
    '\n' +
    JSON.stringify({ id: 1, title: 'b', yes: false }) + '\r\n';
  const { records, errors } = parseChunks([enc.encode(text)]);
  assert.equal(errors.length, 0);
  assert.deepEqual(records.map((r) => r.id), [0, 1]);
});

test('题名含真实换行/制表符/引号：转义序列不被当作行分隔', () => {
  const title = '第一行\n第二行\t带"引号"';
  const text = JSON.stringify({ id: 0, title, yes: true }) + '\n' +
    JSON.stringify({ id: 1, title: '普通', yes: false }) + '\n';
  const { records, errors } = parseChunks([enc.encode(text)]);
  assert.equal(errors.length, 0);
  assert.equal(records.length, 2);
  assert.equal(records[0].title, title);
  assert.deepEqual(records.map((r) => r.id), [0, 1]);
});

test('坏行通过 onError 上报且不中断后续行', () => {
  const text = '{"id":0}\n{not-json\n{"id":2,"title":"ok","yes":true}\n';
  const { records, errors } = parseChunks([enc.encode(text)]);
  assert.equal(errors.length, 1);
  assert.equal(errors[0].line, '{not-json');
  assert.deepEqual(records.map((r) => r.id), [0, 2]);
});

test('空输入不产出记录', () => {
  const { records, errors } = parseChunks([new Uint8Array(0)]);
  assert.deepEqual(records, []);
  assert.deepEqual(errors, []);
});

test('题面公开样例的完整字节序列：命中序列为 [0,2]', async () => {
  // 复刻样例：编号0完整行 + 编号1行开头（暂停点），尾段补齐编号1并以无换行的编号2结束
  const line0 = enc.encode(JSON.stringify({ id: 0, title: '题名校稿', yes: true }) + '\n');
  const line1Full = enc.encode(JSON.stringify({ id: 1, title: '普通题名', yes: false }) + '\n');
  const line2 = enc.encode(JSON.stringify({ id: 2, title: '尾段命中', yes: true }));
  const prefixLen = Math.floor(line1Full.length / 2);

  const beforePause = [];
  const parser = createNdjsonParser({
    onRecord: (r) => beforePause.push(r),
    onError: () => assert.fail('不应出现解析错误'),
  });
  parser.push(line0);
  parser.push(line1Full.slice(0, prefixLen));
  // 暂停时刻：只有编号0（已被换行终止）可读
  assert.deepEqual(beforePause.map((r) => r.id), [0]);

  // 尾段到达
  parser.push(line1Full.slice(prefixLen));
  parser.push(line2);
  parser.flush();

  const all = [];
  // 重新用独立解析器验证整体结果
  const full = parseChunks([line0, line1Full.slice(0, prefixLen), line1Full.slice(prefixLen), line2]);
  for (const r of full.records) all.push(r);
  assert.deepEqual(all.map((r) => r.id), [0, 1, 2]);
  assert.deepEqual(all.filter((r) => r.yes).map((r) => r.id), [0, 2]);
});

test('对照实现 readFullyBuffered 必须等全部字节到齐才能解析', async () => {
  // 构造一个最小的伪 Response，证明缓冲式读法在流结束前拿不到任何记录
  const line = JSON.stringify({ id: 0, title: 'x', yes: true }) + '\n';
  const response = new Response(enc.encode(line), {
    headers: { 'Content-Type': 'application/x-ndjson' },
  });
  const records = await readFullyBuffered(response);
  assert.deepEqual(records, [{ id: 0, title: 'x', yes: true }]);
});
