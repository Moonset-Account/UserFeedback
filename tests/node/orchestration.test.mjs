// 端到端编排测试：直接用 node:worker_threads 模拟浏览器 controller 的
// “每模式一个全新线程 + 汇总输出”流程，覆盖两次题面冷访问场景与标识互斥。
import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { Worker } from 'node:worker_threads';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

import { MODES, buildInputs, expectedModeBytes, eagerBaselineBytes } from '../../src/core/scenario.mjs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');

function spawn(file) {
  return new Worker(join(root, 'src', 'workers', file));
}

function ask(worker, message) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      worker.terminate();
      reject(new Error('worker 超时'));
    }, 5000);
    worker.once('message', (reply) => {
      clearTimeout(timer);
      if (reply.type === 'error') reject(new Error(reply.message));
      else resolve(reply);
    });
    worker.once('error', reject);
    worker.postMessage(message);
  });
}

async function orchestrate(workerFile, modeKeys, inputCount) {
  const runId = `e2e-${Math.random().toString(36).slice(2, 8)}`;
  const workers = modeKeys.map(() => spawn(workerFile));
  try {
    const replies = await Promise.all(
      workers.map((worker, i) =>
        ask(worker, { type: 'run', runId, mode: modeKeys[i], inputs: buildInputs(inputCount) }),
      ),
    );
    return replies;
  } finally {
    await Promise.all(workers.map((w) => w.terminate()));
  }
}

describe('题面冷访问场景端到端（懒线程编排）', () => {
  test('只开轮廓+网版：两个全新线程各自只返回本模式标识，输出数量等于输入数', async () => {
    const replies = await orchestrate('lazy-worker.mjs', ['contour', 'screen'], 24);
    assert.equal(replies.length, 2);
    const [contour, screen] = replies;
    assert.equal(contour.mode, 'contour');
    assert.equal(screen.mode, 'screen');
    assert.equal(contour.outputs.length, 24);
    assert.equal(screen.outputs.length, 24);
    assert.ok(contour.outputs.every((o) => o.marker.startsWith('CONTOUR#')));
    assert.ok(screen.outputs.every((o) => o.marker.startsWith('SCREEN#')));
    assert.ok(!contour.outputs.some((o) => o.mode !== 'contour'));
    assert.ok(!screen.outputs.some((o) => o.mode !== 'screen'));
    // 预算核算（浏览器侧由 Resource Timing 实测，这里核算规则值）。
    assert.equal(expectedModeBytes(['contour', 'screen']), 5 * 1024);
    assert.equal(eagerBaselineBytes(2), 14 * 1024);
  });

  test('只开色阶+网版、37 输入：标识与边界数量正确，预算 6 KiB', async () => {
    const replies = await orchestrate('lazy-worker.mjs', ['tone', 'screen'], 37);
    const [tone, screen] = replies;
    assert.equal(tone.outputs.length, 37);
    assert.equal(screen.outputs.length, 37);
    assert.equal(tone.outputs[36].marker, 'TONE#37');
    assert.equal(screen.outputs[36].marker, 'SCREEN#37');
    assert.equal(expectedModeBytes(['tone', 'screen']), 6 * 1024);
  });

  test('三模式全开：三个线程标识两两互斥，全套正文 7 KiB 小于反模式 21 KiB', async () => {
    const replies = await orchestrate('lazy-worker.mjs', ['contour', 'tone', 'screen'], 30);
    const markers = new Set();
    for (const reply of replies) {
      for (const output of reply.outputs) {
        markers.add(output.handledBy);
        assert.equal(output.mode, reply.mode);
      }
    }
    assert.deepEqual([...markers].sort(), ['CONTOUR', 'SCREEN', 'TONE']);
    assert.equal(expectedModeBytes(['contour', 'tone', 'screen']), 7 * 1024);
    assert.ok(7 * 1024 < eagerBaselineBytes(3));
  });
});

describe('反模式端到端（急线程编排）', () => {
  test('两线程请求轮廓+网版时，急线程输出功能正确但基线为 14 KiB', async () => {
    const replies = await orchestrate('eager-worker.mjs', ['contour', 'screen'], 24);
    assert.equal(replies[0].outputs[0].marker, 'CONTOUR#1');
    assert.equal(replies[1].outputs[23].marker, 'SCREEN#24');
    assert.equal(eagerBaselineBytes(2), 14 * 1024);
    assert.ok(eagerBaselineBytes(2) > expectedModeBytes(['contour', 'screen']));
  });
});
