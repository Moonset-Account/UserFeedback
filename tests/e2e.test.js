// 端到端测试：启动项目自带的本地 HTTP 服务，通过真实 fetch 流验证行为。
// 全部请求指向 localhost，数据均为服务端本地合成。
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { server } from '../server/server.js';
import { createNdjsonParser } from '../public/ndjson-parser.js';

let baseUrl;

before(async () => {
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  baseUrl = `http://127.0.0.1:${address.port}`;
});

after(async () => {
  await new Promise((resolve) => server.close(resolve));
});

// 流式消费：每收到一条记录触发一次 onRecord，返回命中序列等结果
async function consumeStream(pathname, { onRecord, onError } = {}) {
  const response = await fetch(baseUrl + pathname);
  assert.equal(response.ok, true);
  const token = response.headers.get('X-Resume-Token');
  const parser = createNdjsonParser({ onRecord, onError });
  const reader = response.body.getReader();
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    if (value) parser.push(value);
  }
  parser.flush();
  return { token, response };
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const deepEqual = (a, b) => JSON.stringify(a) === JSON.stringify(b);

test('sample：暂停期间仅 id=0 可见，恢复后命中 [0,2]，尾行无换行也交付', async () => {
  // 独立控制 reader，以便在连接暂停阶段观察中间状态
  const response = await fetch(`${baseUrl}/api/stream?scenario=sample`);
  assert.equal(response.ok, true);
  const token = response.headers.get('X-Resume-Token');
  assert.ok(token, '暂停场景必须下发 X-Resume-Token');

  const seen = [];
  const parser = createNdjsonParser({ onRecord: (r) => seen.push(r) });
  const reader = response.body.getReader();

  // 单读取循环：绝不并发调用 reader.read()，否则违反 ReadableStream 规则会丢分块
  let streamDone = false;
  async function pump() {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      if (value) parser.push(value);
    }
    parser.flush();
    streamDone = true;
  }
  const pumpPromise = pump();

  // 暂停态：id=0 已被换行终止并解析，id=1 只有半行留在解析器缓冲里
  await waitUntil(() => seen.length >= 1);
  await sleep(150); // 宽限观察：服务端暂停期间不应出现新记录
  assert.equal(streamDone, false, '暂停期间连接不应结束');
  assert.deepEqual(seen.map((r) => r.id), [0]);
  assert.deepEqual(seen[0], { id: 0, title: '题名校稿', yes: true });

  // 恢复服务端尾段
  const resumeResp = await fetch(`${baseUrl}/api/resume?token=${encodeURIComponent(token)}`);
  assert.equal(resumeResp.status, 200);
  assert.deepEqual(await resumeResp.json(), { ok: true });

  await pumpPromise;
  assert.equal(streamDone, true);
  assert.deepEqual(seen.map((r) => r.id), [0, 1, 2]);
  assert.deepEqual(seen.filter((r) => r.yes).map((r) => r.id), [0, 2]);
});

test('错误/过期 token 的 resume 返回 404', async () => {
  const r = await fetch(`${baseUrl}/api/resume?token=does-not-exist`);
  assert.equal(r.status, 404);
  assert.deepEqual(await r.json(), { ok: false, error: 'unknown or expired token' });
});

test('multibyte：跨块多字节中文完整解析', async () => {
  const records = [];
  await consumeStream('/api/stream?scenario=multibyte', { onRecord: (r) => records.push(r) });
  assert.equal(records.length, 1);
  assert.equal(records[0].title, '中文标题甲乙丙丁');
  assert.equal(records[0].yes, true);
});

test('escapes：转义换行还原、CRLF 与空行不产生多余记录', async () => {
  const records = [];
  const errors = [];
  await consumeStream('/api/stream?scenario=escapes', {
    onRecord: (r) => records.push(r),
    onError: (e, line) => errors.push({ e, line }),
  });
  assert.equal(errors.length, 0);
  assert.ok(deepEqual(records, [
    { id: 0, title: '第一行\n第二行\t带"引号"', yes: true },
    { id: 1, title: '普通', yes: false },
  ]));
});

test('unterminated：无换行尾行在连接结束时交付', async () => {
  const records = [];
  await consumeStream('/api/stream?scenario=unterminated', { onRecord: (r) => records.push(r) });
  assert.deepEqual(records, [{ id: 7, title: '无换行结尾', yes: true }]);
});

test('empty：空响应体零记录零错误', async () => {
  const records = [];
  const errors = [];
  await consumeStream('/api/stream?scenario=empty', {
    onRecord: (r) => records.push(r),
    onError: (e) => errors.push(e),
  });
  assert.deepEqual(records, []);
  assert.deepEqual(errors, []);
});

test('multi：5 条延迟记录顺序一致，命中 [1,3]', async () => {
  const records = [];
  await consumeStream('/api/stream?scenario=multi', { onRecord: (r) => records.push(r) });
  assert.equal(records.length, 5);
  assert.deepEqual(records.map((r) => r.id), [0, 1, 2, 3, 4]);
  assert.deepEqual(records.filter((r) => r.yes).map((r) => r.id), [1, 3]);
});

test('未知场景返回 404', async () => {
  const r = await fetch(`${baseUrl}/api/stream?scenario=nope`);
  assert.equal(r.status, 404);
});

test('静态入口与解析器模块可通过 HTTP 获取', async () => {
  const page = await fetch(`${baseUrl}/`);
  assert.equal(page.status, 200);
  assert.match(page.headers.get('content-type'), /text\/html/);
  const body = await page.text();
  assert.match(body, /NDJSON 流式渲染验证/);
  assert.match(body, /app\.js/);

  const mod = await fetch(`${baseUrl}/ndjson-parser.js`);
  assert.equal(mod.status, 200);
  assert.match(mod.headers.get('content-type'), /javascript/);
  assert.match(await mod.text(), /createNdjsonParser/);

  const css = await fetch(`${baseUrl}/styles.css`);
  assert.equal(css.status, 200);

  const list = await fetch(`${baseUrl}/api/scenarios`);
  assert.equal(list.status, 200);
  assert.deepEqual(await list.json(), ['sample', 'multibyte', 'escapes', 'unterminated', 'empty', 'multi']);
});

test('目录穿越访问被拒绝', async () => {
  // 编码后的 ../ 必须在路径规范化检查处被拦截（403），而不是落到 404
  const r = await fetch(`${baseUrl}/..%2f..%2fpackage.json`);
  assert.equal(r.status, 403);
  // 再验证正常静态资源仍然可访问，证明检查没有误伤
  const ok = await fetch(`${baseUrl}/index.html`);
  assert.equal(ok.status, 200);
});

test('行为对照：缓冲式读取在暂停期间拿不到数据，流式读取已可见 id=0', async () => {
  // —— 流式连接：暂停期间 id=0 立即可见 ——
  const streamRes = await fetch(`${baseUrl}/api/stream?scenario=sample`);
  const streamToken = streamRes.headers.get('X-Resume-Token');
  const streamed = [];
  const parser = createNdjsonParser({ onRecord: (r) => streamed.push(r) });
  const reader = streamRes.body.getReader();
  const first = await reader.read();
  parser.push(first.value);
  await waitUntil(() => streamed.length >= 1);
  assert.deepEqual(streamed.map((r) => r.id), [0]);

  // —— 缓冲式连接：text() 在连接结束前不 resolve ——
  const bufferedRes = await fetch(`${baseUrl}/api/stream?scenario=sample`);
  const bufferedToken = bufferedRes.headers.get('X-Resume-Token');
  const textPromise = bufferedRes.text();
  let bufferedSettled = false;
  textPromise.then(() => { bufferedSettled = true; });
  await sleep(300);
  assert.equal(bufferedSettled, false, '缓冲式读取在暂停期间不应完成');

  // 恢复两个连接并各自收尾
  await fetch(`${baseUrl}/api/resume?token=${encodeURIComponent(streamToken)}`);
  await fetch(`${baseUrl}/api/resume?token=${encodeURIComponent(bufferedToken)}`);

  let chunk = await reader.read();
  while (!chunk.done) {
    if (chunk.value) parser.push(chunk.value);
    chunk = await reader.read();
  }
  parser.flush();
  assert.deepEqual(streamed.map((r) => r.id), [0, 1, 2]);

  const text = await textPromise;
  const bufferedRecords = text.split('\n').filter(Boolean).map(JSON.parse);
  assert.deepEqual(bufferedRecords.map((r) => r.id), [0, 1, 2]);
});

function waitUntil(check, { timeout = 5000, interval = 20 } = {}) {
  return new Promise((resolve, reject) => {
    const deadline = Date.now() + timeout;
    (function tick() {
      let ok = false;
      try { ok = Boolean(check()); } catch { /* 再试 */ }
      if (ok) return resolve();
      if (Date.now() > deadline) return reject(new Error('waitUntil 超时'));
      setTimeout(tick, interval);
    })();
  });
}
