// Node 端功能测试：用 node:worker_threads 以 module 模式驱动与浏览器完全相同的
// lazy-worker.mjs / eager-worker.mjs，验证 24–37 输入边界与模式标识。
import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { Worker } from 'node:worker_threads';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

import { MODES, INPUT_MIN, INPUT_MAX, buildInputs } from '../../src/core/scenario.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');

function runWorker(workerFile, message) {
  return new Promise((resolve, reject) => {
    const worker = new Worker(join(root, 'src', 'workers', workerFile));
    const timer = setTimeout(() => {
      worker.terminate();
      reject(new Error('worker 超时'));
    }, 5000);
    worker.once('message', (reply) => {
      clearTimeout(timer);
      worker.terminate();
      if (reply.type === 'error') reject(new Error(reply.message));
      else resolve(reply);
    });
    worker.once('error', (err) => {
      clearTimeout(timer);
      reject(err);
    });
    worker.postMessage(message);
  });
}

const runId = () => `node-${Math.random().toString(36).slice(2, 8)}`;

describe('lazy-worker 真实线程功能', () => {
  for (const key of ['contour', 'tone', 'screen']) {
    test(`懒线程 ${key}：下边界 24 输入全部返回本模式标识`, async () => {
      const reply = await runWorker('lazy-worker.mjs', {
        type: 'run',
        runId: runId(),
        mode: key,
        inputs: buildInputs(INPUT_MIN),
      });
      assert.equal(reply.type, 'result');
      assert.equal(reply.outputs.length, 24);
      assert.equal(reply.metrics.inputCount, 24);
      for (const output of reply.outputs) {
        assert.equal(output.mode, key);
        assert.equal(output.handledBy, MODES[key].marker);
        assert.match(output.marker, new RegExp(`^${MODES[key].marker}#\\d+$`));
      }
      assert.equal(reply.outputs[0].marker, `${MODES[key].marker}#1`);
      assert.equal(reply.outputs[23].marker, `${MODES[key].marker}#24`);
    });
  }

  test('懒线程：上边界 37 输入可处理，超界 38 被拒绝', async () => {
    const ok = await runWorker('lazy-worker.mjs', {
      type: 'run',
      runId: runId(),
      mode: 'screen',
      inputs: buildInputs(37),
    });
    assert.equal(ok.outputs.length, 37);

    await assert.rejects(
      runWorker('lazy-worker.mjs', {
        type: 'run',
        runId: runId(),
        mode: 'screen',
        inputs: buildInputs(37).concat({ id: 38, value: 'x' }),
      }),
      /输入数量超出 24–37 范围/,
    );
  });

  test('懒线程：23 输入（低于下边界）被拒绝', async () => {
    await assert.rejects(
      runWorker('lazy-worker.mjs', {
        type: 'run',
        runId: runId(),
        mode: 'contour',
        inputs: buildInputs(24).slice(0, 23),
      }),
      /输入数量超出 24–37 范围/,
    );
  });

  test('懒线程：同一线程连续两个任务复用已加载模块，标识保持一致', async () => {
    const worker = new Worker(join(root, 'src', 'workers', 'lazy-worker.mjs'));
    const ask = (message) =>
      new Promise((resolve, reject) => {
        worker.once('message', (reply) => (reply.type === 'error' ? reject(new Error(reply.message)) : resolve(reply)));
        worker.postMessage(message);
      });
    const first = await ask({ type: 'run', runId: runId(), mode: 'tone', inputs: buildInputs(24) });
    const second = await ask({ type: 'run', runId: runId(), mode: 'tone', inputs: buildInputs(30) });
    assert.equal(first.outputs[0].marker, 'TONE#1');
    assert.equal(second.outputs[29].marker, 'TONE#30');
    await worker.terminate();
  });
});

describe('eager-worker 真实线程反模式', () => {
  test('急线程即使只请求轮廓，也已具备全部三套模块的处理能力', async () => {
    const reply = await runWorker('eager-worker.mjs', {
      type: 'run',
      runId: runId(),
      mode: 'contour',
      inputs: buildInputs(INPUT_MIN),
    });
    assert.equal(reply.outputs.length, 24);
    assert.equal(reply.outputs[0].marker, 'CONTOUR#1');
  });

  test('急线程边界拒绝与懒线程一致', async () => {
    await assert.rejects(
      runWorker('eager-worker.mjs', {
        type: 'run',
        runId: runId(),
        mode: 'tone',
        inputs: buildInputs(24).slice(0, 10),
      }),
      /输入数量超出 24–37 范围/,
    );
  });
});
