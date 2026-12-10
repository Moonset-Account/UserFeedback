// 本地冒烟测试（node:test 规范）：直接驱动静态服务器请求处理器，
// 不监听端口、不派生进程；并对核心纯逻辑做全量复核。
// 浏览器级长任务/真实 DOM 渲染断言见 tests/browser/run-browser-tests.mjs。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Readable, Writable } from 'node:stream';
import { handleRequest } from '../../server.mjs';
import {
  DICT_SIZE, ROUND_SIZE, buildLookup, buildRound, makeRevision,
  roundIndex, matchRound, initialRevisionState, applyRevision, completeRevision
} from '../../src/proof-core.mjs';

function request(path) {
  const req = new Readable({ read() {} });
  req.headers = { host: '127.0.0.1' };
  req.url = path;
  const chunks = [];
  const res = new Writable({
    write(chunk, _enc, cb) { chunks.push(Buffer.from(chunk)); cb(); }
  });
  res.statusCode = 200;
  res.headers = {};
  res.writeHead = (code, headers = {}) => {
    res.statusCode = code;
    Object.assign(res.headers, headers);
  };
  req.push(null);
  return new Promise((resolve, reject) => {
    res.on('finish', () => resolve({
      status: res.statusCode,
      headers: res.headers,
      body: Buffer.concat(chunks)
    }));
    res.on('error', reject);
    handleRequest(req, res);
  });
}

test('静态服务：MIME、no-store、identity、字节数与 404/穿越防护', async () => {
  const player = await request('/src/player.mjs');
  assert.equal(player.status, 200);
  assert.ok(String(player.headers['Content-Type']).includes('javascript'));
  assert.equal(player.headers['Cache-Control'], 'no-store');
  assert.equal(player.headers['Content-Encoding'], 'identity');
  assert.ok(player.body.length <= 4096, `player=${player.body.length}B`);
  assert.equal(Number(player.headers['Content-Length']), player.body.length);

  let total = player.body.length;
  for (const name of ['proof-core.mjs', 'proof-panel.mjs', 'proof-worker.mjs']) {
    const r = await request('/src/' + name);
    assert.equal(r.status, 200);
    total += r.body.length;
  }
  assert.ok(total <= 65536, `脚本合计 ${total}B`);

  const index = await request('/');
  const html = index.body.toString('utf8');
  assert.ok(html.includes('src/player.mjs'));
  assert.ok(!/proof-(panel|worker)/.test(html));

  const track = JSON.parse((await request('/track.json')).body.toString('utf8'));
  assert.ok(track.cues[0].text.includes('词7937é'));
  assert.equal((await request('/missing')).status, 404);
  assert.notEqual((await request('/..%2f..%2fetc%2fpasswd')).status, 200);
});

test('全量复核：四个偏移下预组/组合字符命中一致且与公式逐条吻合', () => {
  const lookup = buildLookup();
  assert.equal(lookup.size, DICT_SIZE);
  for (const offset of [0, 337, 237, 8191]) {
    const nfc = matchRound(buildRound(offset), lookup);
    const nfd = matchRound(makeRevision(1, offset, 'nfd').words, lookup);
    assert.deepEqual(nfd, nfc);
    assert.equal(nfc.length, ROUND_SIZE);
    assert.ok(nfc.every((x) => x >= 0 && x < DICT_SIZE));
    const expect = Array.from({ length: ROUND_SIZE }, (_, j) => roundIndex(j, offset));
    assert.deepEqual(nfc, expect);
  }
  const boundary = matchRound(buildRound(237), lookup);
  assert.equal(boundary[1], 8191);
  assert.equal(boundary[2], 16);
});

test('修订状态机：连续三版只渲染最新，旧版结果不进面板', () => {
  let s = { ...initialRevisionState };
  s = applyRevision(s, { seq: 1 });
  s = applyRevision(s, { seq: 2 });
  s = applyRevision(s, { seq: 3 });
  assert.equal(s.dropped, 1);
  assert.equal(s.pending.seq, 3);
  const o1 = completeRevision(s, 1);
  assert.equal(o1.superseded, true);
  assert.equal(o1.next.seq, 3);
  const o3 = completeRevision(o1.state, 3);
  assert.equal(o3.render, 3);
  assert.equal(o3.state.busy, false);
});
