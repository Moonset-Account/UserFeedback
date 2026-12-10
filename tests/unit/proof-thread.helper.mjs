// Node worker_threads 辅助脚本：与浏览器 src/proof-worker.mjs 调用同一份纯逻辑。
import { workerData, parentPort } from 'node:worker_threads';
import { buildLookup, buildRound, makeRevision, matchRound } from '../../src/proof-core.mjs';

const t0 = performance.now();
const lookup = buildLookup();
const buildMs = performance.now() - t0;

const words = workerData.form === 'nfd'
  ? makeRevision(1, workerData.roundOffset, 'nfd').words
  : buildRound(workerData.roundOffset);

const m0 = performance.now();
const hits = matchRound(words, lookup);
const matchMs = performance.now() - m0;

parentPort.postMessage({ hits, buildMs, matchMs, totalMs: performance.now() - t0 });
