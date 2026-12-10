// 校对 Worker：8192 词冷词库构建与每轮 2048 条匹配全部在 worker 线程完成，
// 主线程只接收命中编号数组，不承担重活。
import { buildLookup, matchRound } from './proof-core.mjs';

let lookup = null;
let buildMs = 0;

self.onmessage = (event) => {
  const { type, revision } = event.data || {};
  if (type !== 'revision' || !revision) return;

  const t0 = performance.now();
  if (lookup === null) {
    const b0 = performance.now();
    lookup = buildLookup();
    buildMs = performance.now() - b0;
  }
  const hits = matchRound(revision.words, lookup);
  const matchMs = performance.now() - t0;

  self.postMessage({
    type: 'result',
    seq: revision.seq,
    roundOffset: revision.roundOffset,
    form: revision.form,
    hits,
    buildMs,
    matchMs,
    totalMs: performance.now() - t0
  });
};
