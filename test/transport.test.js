import test from 'node:test';
import assert from 'node:assert/strict';
import { ProofServer, ReaderWindow } from '../src/transport.js';
import { BODY_BYTES, buildBody } from '../src/proof.js';

function versions(log) {
  return log.map((e) => `${e.lang}${e.version}`);
}
function statuses(log) {
  return log.map((e) => e.status);
}

test('样例：中、日、中、中（前升 v2）、日', () => {
  const server = new ProofServer();
  const win = new ReaderWindow(server);

  const r1 = win.read('zh');
  const r2 = win.read('ja');
  const r3 = win.read('zh');
  server.bump('zh');
  const r4 = win.read('zh');
  const r5 = win.read('ja');

  // 正文版本序列
  assert.deepEqual(versions(win.log), ['zh1', 'ja1', 'zh1', 'zh2', 'ja1']);
  // 第三次中文未变回 304，其余各回 200
  assert.deepEqual(statuses(win.log), [200, 200, 304, 200, 304]);
  // 中文在第四次前升版，第四次要拿到 v2 新正文
  assert.equal(r4.version, 2);
  assert.equal(r4.body, buildBody('zh', 2));
  assert.equal(r4.notModified, false);
  // 日文始终 v1，第五次重验未变
  assert.equal(r5.version, 1);
  assert.equal(r5.notModified, true);
  assert.equal(r5.body, buildBody('ja', 1));
  // 冷窗口共传三份正文，整段正文 768 字节
  assert.equal(win.transmissions.length, 3);
  assert.equal(win.bodyBytes, 3 * BODY_BYTES);
  assert.equal(win.bodyBytes, 768);
});

test('只有一种语言时只传它实际出现过的版本', () => {
  const server = new ProofServer();
  const win = new ReaderWindow(server);
  win.read('ja');
  win.read('ja');
  win.read('ja');
  // 从未出现中文，因此中文版本一版也不传
  assert.deepEqual(
    win.transmissions.map((t) => t.lang),
    ['ja'],
  );
  assert.equal(win.transmissions.length, 1);
  assert.equal(win.bodyBytes, BODY_BYTES);
  assert.ok(win.transmissions.every((t) => t.version === 1));
});

test('服务端确认未变的回合不再传正文', () => {
  const server = new ProofServer();
  const win = new ReaderWindow(server);
  const first = win.read('zh');
  const second = win.read('zh');
  assert.equal(first.status, 200);
  assert.equal(second.status, 304);
  assert.equal(second.bodyBytes, 0);
  assert.equal(second.body, first.body); // 复用缓存中的完整正文
  assert.equal(win.transmissions.length, 1);
  assert.equal(win.bodyBytes, 256);
});

test('每次响应都要求重验：Cache-Control 为 no-cache, must-revalidate', () => {
  const server = new ProofServer();
  const win = new ReaderWindow(server);
  win.read('zh');
  win.read('zh');
  // 直接看响应头
  const res1 = server.respond('zh', undefined);
  assert.equal(res1.headers['Cache-Control'], 'no-cache, must-revalidate');
  const res2 = server.respond('ja', res1.headers.ETag);
  assert.equal(res2.headers['Cache-Control'], 'no-cache, must-revalidate');
});

test('中文和日文先后读过后只有中文换版', () => {
  const server = new ProofServer();
  const win = new ReaderWindow(server);
  win.read('zh'); // v1
  win.read('ja'); // v1
  server.bump('zh'); // 只改中文
  const c2 = win.read('zh');
  const j2 = win.read('ja');
  assert.equal(c2.version, 2);
  assert.equal(c2.status, 200);
  assert.equal(j2.version, 1);
  assert.equal(j2.status, 304);
});

test('交错重开：按语言分槽缓存，总拿到当次语言的最新完整正文', () => {
  const server = new ProofServer();
  const win = new ReaderWindow(server);

  const a = win.read('zh');
  const b = win.read('ja');
  const c = win.read('zh'); // 304，复用完整正文
  assert.equal(c.status, 304);
  assert.equal(c.body, a.body);
  assert.equal(c.body.length, a.body.length);

  server.bump('zh');
  const d = win.read('zh'); // 新正文 v2
  const e = win.read('ja'); // 仍为日 v1 的完整正文
  assert.equal(d.body, buildBody('zh', 2));
  assert.equal(e.body, buildBody('ja', 1));
  // 每次交出的正文都是 256 字节完整正文
  for (const entry of win.log) {
    assert.equal(entry.body.length > 0, true);
  }
});

test('窗口预算：起始空缓存一个窗口最多三份正文，超限抛错', () => {
  const server = new ProofServer();
  const win = new ReaderWindow(server);
  win.read('zh');
  win.read('ja');
  server.bump('zh');
  win.read('zh');
  assert.equal(win.transmissions.length, 3);
  assert.equal(win.remainingBudget, 0);

  // 第四次需要下发新正文 -> 超预算
  server.bump('ja');
  assert.throws(() => win.read('ja'), /预算超限/);
  // 超限请求不得污染缓存或计数
  assert.equal(win.transmissions.length, 3);
  assert.equal(win.bodyBytes, 768);
});

test('重开窗口等同于新的空缓存窗口，预算与分槽重新起算', () => {
  const server = new ProofServer();
  const first = new ReaderWindow(server);
  first.read('zh');
  first.read('ja');
  server.bump('zh');
  first.read('zh');
  assert.equal(first.remainingBudget, 0);

  const second = new ReaderWindow(server);
  assert.equal(second.empty, true);
  assert.equal(second.transmissions.length, 0);
  // 窗口冷启动必然重新取正文（服务端要求每次重验，且无本地缓存）
  const r = second.read('zh');
  assert.equal(r.status, 200);
  assert.equal(r.version, 2);
});

test('304 不计入正文预算，可无限次重验', () => {
  const server = new ProofServer();
  const win = new ReaderWindow(server);
  win.read('zh');
  for (let i = 0; i < 50; i += 1) {
    const r = win.read('zh');
    assert.equal(r.status, 304);
  }
  assert.equal(win.transmissions.length, 1);
  assert.equal(win.bodyBytes, 256);
});

test('无缓存却收到 304 属协议错误', () => {
  class BadServer extends ProofServer {
    respond() {
      return {
        status: 304,
        etag: '"wrong"',
        headers: {},
        body: null,
        bodyBytes: 0,
        notModified: true,
      };
    }
  }
  const win = new ReaderWindow(new BadServer());
  assert.throws(() => win.read('zh'), /没有该语言的缓存/);
});

test('服务端持续要求重验：每次读取都带 If-None-Match（有缓存时）', () => {
  const server = new ProofServer();
  const win = new ReaderWindow(server);
  win.read('zh');
  win.read('zh');
  win.read('ja'); // 本窗口首次日文，尚无日文校验器
  const seen = server.responded;
  assert.equal(seen[0].ifNoneMatch, null); // 冷窗口首访中文无校验器
  assert.equal(typeof seen[1].ifNoneMatch, 'string'); // 中文有缓存必重验
  assert.equal(seen[2].ifNoneMatch, null); // 日文槽首访无校验器
});

test('交错重开窗口：每次空缓存重开都拿到当次语言的最新完整正文', () => {
  const server = new ProofServer();
  // 第一次重开读中文
  let w1 = new ReaderWindow(server);
  const zh1 = w1.read('zh');
  assert.equal(zh1.version, 1);
  assert.equal(zh1.body, buildBody('zh', 1));

  // 中文升版后再重开（日文不动）
  server.bump('zh');
  const w2 = new ReaderWindow(server);
  const ja = w2.read('ja');
  assert.equal(ja.version, 1);
  assert.equal(ja.body, buildBody('ja', 1));

  // 再重开读中文，必须是最新 v2 完整正文
  const w3 = new ReaderWindow(server);
  const zh2 = w3.read('zh');
  assert.equal(zh2.version, 2);
  assert.equal(zh2.body, buildBody('zh', 2));

  // 每次空缓存窗口都在预算内只传一份
  for (const w of [w1, w2, w3]) {
    assert.equal(w.transmissions.length, 1);
    assert.equal(w.bodyBytes, BODY_BYTES);
  }
});

test('交错：同语言连续读时即便另一语言在中间换版也不串版', () => {
  const server = new ProofServer();
  const win = new ReaderWindow(server);
  win.read('zh'); // zh1
  win.read('zh'); // 304
  server.bump('ja');
  win.read('ja'); // ja2
  const zhAgain = win.read('zh'); // 仍 zh1，304
  assert.equal(zhAgain.version, 1);
  assert.equal(zhAgain.status, 304);
});
