import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

import {
  DICT_SIZE,
  ROUND_SIZE,
  PRECOMPOSED_E_ACUTE,
  COMBINING_E_ACUTE,
  makeWord,
  makeSubtitleWord,
  buildDictionary,
  roundIndex,
  buildRound,
  normalizeWord,
  buildLookup,
  matchRound,
  makeRevision,
  initialRevisionState,
  applyRevision,
  completeRevision
} from '../../src/proof-core.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const SRC = join(HERE, '..', '..', 'src');

test('词条形态：词 + 十进制 i + 重音；预组与组合两种形态', () => {
  assert.equal(makeWord(0, 'nfc'), '词0' + PRECOMPOSED_E_ACUTE);
  assert.equal(makeWord(12, 'nfd'), '词12' + COMBINING_E_ACUTE);
  assert.equal(makeSubtitleWord(7937), '词7937' + PRECOMPOSED_E_ACUTE);
  // 组合形态为两个码位，预组形态为一个码位，但 NFC 归一化后相等
  assert.equal(makeWord(5, 'nfc').length, 3);
  assert.equal(makeWord(5, 'nfd').length, 4);
  assert.notEqual(makeWord(5, 'nfc'), makeWord(5, 'nfd'));
  assert.equal(normalizeWord(makeWord(5, 'nfd')), normalizeWord(makeWord(5, 'nfc')));
});

test('索引公式：(7937 + j×17 + 偏移) mod 8192 的已知值', () => {
  assert.equal(roundIndex(0, 0), 7937);
  assert.equal(roundIndex(1, 0), (7937 + 17) % DICT_SIZE);
  assert.equal(roundIndex(15, 0), (7937 + 15 * 17) % DICT_SIZE);
});

test('边界条件：偏移 237 时一轮中恰好触达最大索引 8191', () => {
  const hitJ = roundIndex(1, 237);
  assert.equal(hitJ, DICT_SIZE - 1);
  const wrap = roundIndex(2, 237);
  assert.equal(wrap, 16); // (8191 + 17) mod 8192
  // 所有索引始终落在合法区间
  const round = buildRound(237);
  assert.equal(round.length, ROUND_SIZE);
  for (const word of round) {
    const m = /词(\d+)é/u.exec(word);
    assert.ok(m);
    const id = Number(m[1]);
    assert.ok(id >= 0 && id < DICT_SIZE);
  }
});

test('一轮 2048 个索引互不重复（17 与 8192 互质）', () => {
  const ids = new Set();
  for (let j = 0; j < ROUND_SIZE; j++) ids.add(roundIndex(j, 0));
  assert.equal(ids.size, ROUND_SIZE);
});

test('轮次偏移不同 => 同位置索引整体平移', () => {
  assert.equal(roundIndex(100, 41), (roundIndex(100, 0) + 41) % DICT_SIZE);
  assert.notEqual(roundIndex(0, 0), roundIndex(0, 337));
});

test('冷词库 8192 词：NFC/NFD 双形态归一化后命中同一编号', () => {
  const entries = buildDictionary();
  assert.equal(entries.length, DICT_SIZE * 2);
  const lookup = buildLookup(entries);
  // 两种形态键集合大小恰好 8192（等价键归一合并）
  assert.equal(lookup.size, DICT_SIZE);
  for (const i of [0, 1, 42, 7937, DICT_SIZE - 1]) {
    assert.equal(lookup.get(normalizeWord(makeWord(i, 'nfc'))), i);
    assert.equal(lookup.get(normalizeWord(makeWord(i, 'nfd'))), i);
  }
});

test('全量匹配：预组字幕轮与组合字符修订轮命中编号完全一致', () => {
  const lookup = buildLookup();
  const precomposed = buildRound(0);
  const combining = makeRevision(1, 0, 'nfd').words;
  const hitsA = matchRound(precomposed, lookup);
  const hitsB = matchRound(combining, lookup);
  assert.equal(hitsA.length, ROUND_SIZE);
  assert.deepEqual(hitsB, hitsA);
  for (let j = 0; j < ROUND_SIZE; j++) {
    assert.equal(hitsA[j], roundIndex(j, 0));
    assert.ok(hitsA[j] >= 0 && hitsA[j] < DICT_SIZE);
  }
});

test('未命中词返回 -1 且位置不塌陷', () => {
  const lookup = buildLookup();
  const hits = matchRound(['词7é', '不存在的词x', '词8é'], lookup);
  assert.deepEqual(hits, [7, -1, 8]);
});

test('冷负载构建+全量匹配耗时（Node 侧参考基线，浏览器主负载在 worker）', () => {
  const t0 = performance.now();
  const lookup = buildLookup();
  const t1 = performance.now();
  const round = buildRound(237);
  const hits = matchRound(round, lookup);
  const t2 = performance.now();
  assert.equal(hits.length, ROUND_SIZE);
  assert.ok(t1 - t0 < 200, `lookup build ${t1 - t0}ms 异常`);
  assert.ok(t2 - t1 < 100, `match ${t2 - t1}ms 异常`);
});

test('修订状态机：忙碌时两次新修订只保留最新，旧版不渲染', () => {
  let s = { ...initialRevisionState };
  s = applyRevision(s, { seq: 1 });
  assert.deepEqual(s, { busy: true, currentSeq: 1, pending: null, renderedSeq: 0, dropped: 0 });

  s = applyRevision(s, { seq: 2 });
  assert.equal(s.busy, true);
  assert.deepEqual(s.pending, { seq: 2 });

  s = applyRevision(s, { seq: 3 }); // 覆盖排队槽，seq2 被丢弃
  assert.equal(s.dropped, 1);
  assert.deepEqual(s.pending, { seq: 3 });

  // seq1 完成时 seq3 已排队：seq1 不渲染，直接续跑 seq3
  const out1 = completeRevision(s, 1);
  assert.equal(out1.superseded, true);
  assert.equal(out1.render, null);
  assert.deepEqual(out1.next, { seq: 3 });
  s = out1.state;
  assert.equal(s.renderedSeq, 1);

  const out3 = completeRevision(s, 3);
  assert.equal(out3.superseded, false);
  assert.equal(out3.render, 3);
  assert.equal(out3.next, null);
  assert.equal(out3.state.busy, false);
  assert.equal(out3.state.renderedSeq, 3);
});

test('修订状态机：过期结果与过期修订被忽略', () => {
  let s = { ...initialRevisionState, renderedSeq: 5 };
  const stale = completeRevision(s, 5);
  assert.equal(stale.superseded, true);
  assert.equal(stale.render, null);
  assert.equal(stale.next, null);
  assert.equal(stale.state.busy, false);
  const unchanged = applyRevision(s, { seq: 5 });
  assert.equal(unchanged, s);
});

test('修订状态机：过期结果到达时若有排队修订则续跑并刷新工作序号', () => {
  let s = { ...initialRevisionState, busy: true, currentSeq: 2, renderedSeq: 2, pending: { seq: 4 } };
  const out = completeRevision(s, 2);
  assert.equal(out.superseded, true);
  assert.equal(out.render, null);
  assert.deepEqual(out.next, { seq: 4 });
  assert.equal(out.state.busy, true);
  assert.equal(out.state.currentSeq, 4);
  assert.equal(out.state.pending, null);
});

test('连续无背压修订均正常渲染', () => {
  let s = { ...initialRevisionState };
  s = applyRevision(s, { seq: 1 });
  const r1 = completeRevision(s, 1);
  assert.equal(r1.render, 1);
  s = r1.state;
  s = applyRevision(s, { seq: 2 });
  const r2 = completeRevision(s, 2);
  assert.equal(r2.render, 2);
  assert.equal(r2.state.dropped, 0);
});

test('字节预算：播放器 ≤4 KiB；全部脚本合计 ≤64 KiB（68 KiB 硬上限留余量）', async () => {
  const player = await readFile(join(SRC, 'player.mjs'));
  assert.ok(player.length <= 4096, `player.mjs=${player.length}B 超过 4096B`);

  let total = 0;
  const names = ['player.mjs', 'proof-core.mjs', 'proof-panel.mjs', 'proof-worker.mjs'];
  for (const name of names) {
    const buf = await readFile(join(SRC, name));
    total += buf.length;
  }
  assert.ok(total <= 65536, `脚本合计 ${total}B 超过 64 KiB`);
  assert.ok(total <= 69632, `脚本合计 ${total}B 超过 68 KiB 硬上限`);
});
