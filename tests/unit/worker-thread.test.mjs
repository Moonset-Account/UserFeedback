// Worker 离主线程路径验证：Node worker_threads 中复用同一套纯逻辑，
// 证明 8192 词建表 + 2048 条匹配可在独立线程完成，主线程事件循环不被阻塞
// （浏览器侧由 module Worker 执行同一份 proof-core.mjs，见 src/proof-worker.mjs）。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Worker } from 'node:worker_threads';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ROUND_SIZE } from '../../src/proof-core.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const THREAD_FILE = join(HERE, 'proof-thread.helper.mjs');

function runWorker(roundOffset, form) {
  return new Promise((resolve, reject) => {
    const w = new Worker(THREAD_FILE, { workerData: { roundOffset, form } });
    w.on('message', resolve);
    w.on('error', reject);
    w.on('exit', (code) => code !== 0 && reject(new Error('worker 异常退出 ' + code)));
  });
}

test('worker 线程：冷词库构建+2048条匹配在独立线程完成，主线程心跳不被阻塞', async () => {
  // 主线程心跳：worker 工作期间以 10ms 间隔打点，若被阻塞会出现明显空档
  const beats = [];
  const timer = setInterval(() => beats.push(performance.now()), 10);

  const [a, b] = await Promise.all([
    runWorker(0, 'nfc'),
    runWorker(337, 'nfd')
  ]);
  clearInterval(timer);

  assert.equal(a.hits.length, ROUND_SIZE);
  assert.equal(b.hits.length, ROUND_SIZE);
  // 组合字符修订与预组字幕轮命中同一组编号（不同偏移各自与公式吻合）
  const expectA = Array.from({ length: ROUND_SIZE }, (_, j) => (7937 + j * 17 + 0) % 8192);
  const expectB = Array.from({ length: ROUND_SIZE }, (_, j) => (7937 + j * 17 + 337) % 8192);
  assert.deepEqual(a.hits, expectA);
  assert.deepEqual(b.hits, expectB);
  assert.ok(a.buildMs >= 0 && a.matchMs >= 0);

  // 两个 worker 并行期间主线程至少应持续打点，且无单帧 >50ms 的阻塞空档
  assert.ok(beats.length >= 2, 'worker 期间主线程定时器应持续触发');
  for (let i = 1; i < beats.length; i++) {
    assert.ok(beats[i] - beats[i - 1] < 50, '主线程出现 ≥50ms 阻塞空档');
  }
});
