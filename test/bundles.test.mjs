import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const readBundle = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

const BUNDLES = [
  { rel: 'web/workers/thumb-a.bundle.js', file: 'thumb-a.bundle.js', fp: 'fp-A-7c4a91e0a2', kind: 'worker' },
  { rel: 'web/workers/thumb-b.bundle.js', file: 'thumb-b.bundle.js', fp: 'fp-B-2b8d55f7c1', kind: 'worker' },
  { rel: 'web/mains/main-a.bundle.js', file: 'main-a.bundle.js', fp: 'fp-A-7c4a91e0a2', kind: 'main' },
  { rel: 'web/mains/main-b.bundle.js', file: 'main-b.bundle.js', fp: 'fp-B-2b8d55f7c1', kind: 'main' },
];

test('四个生成包的第 42 行都是真实 throw（题面锚点）', () => {
  for (const b of BUNDLES) {
    const lines = readBundle(b.rel).split('\n');
    assert.ok(lines.length >= 42, `${b.file} 至少 42 行`);
    assert.match(lines[41], /throw new Error/, `${b.file}:42 应为抛错语句，实际：${lines[41]}`);
    assert.match(lines[41], /generated-line-42/);
    assert.ok(readBundle(b.rel).includes(b.fp), `${b.file} 含自身指纹 ${b.fp}`);
  }
});

function runWorkerInVm(bundle, { delayed = false } = {}) {
  const code = readBundle(bundle.rel);
  const messages = [];
  let delayedError = null;
  const sandbox = {
    console,
    setTimeout: (fn, ms) => globalThis.setTimeout(() => {
      try { fn(); } catch (err) { delayedError = err; }
    }, ms),
    clearTimeout: globalThis.clearTimeout,
  };
  sandbox.self = sandbox;
  sandbox.postMessage = (msg, transfer) => messages.push({ msg, transfer });
  vm.runInNewContext(code, sandbox, { filename: bundle.file });
  return { sandbox, messages, getDelayedError: () => delayedError };
}

test('Worker A/B：同步故障任务在 vm 中抛出，堆栈定位到 bundle 第 42 行', () => {
  for (const b of BUNDLES.filter((x) => x.kind === 'worker')) {
    const env = runWorkerInVm(b);
    assert.equal(typeof env.sandbox.onmessage, 'function');
    const faultJob = { jobId: `${b.file}-fault`, seed: 9, width: 64, height: 48, target: 16, injectFault: 'renderThumbnail', delayMs: 0 };
    assert.throws(
      () => env.sandbox.onmessage({ data: { type: 'start', jobs: [faultJob] } }),
      (err) => {
        assert.match(err.stack, new RegExp(`${b.file}:42`), `堆栈应指向 ${b.file}:42，实际：\n${err.stack}`);
        assert.ok(err.message.includes(b.fp));
        return true;
      },
    );
    // ready 消息在作业前发出。
    assert.ok(env.messages.some((m) => m.msg.type === 'ready' && m.msg.buildFp === b.fp));
  }
});

test('Worker A：延迟故障（setTimeout 回调内）抛出位置仍是第 42 行（旧线程晚到模型）', async () => {
  const a = BUNDLES[0];
  const env = runWorkerInVm(a);
  env.sandbox.onmessage({
    data: { type: 'start', jobs: [{ jobId: 'late', seed: 1, width: 32, height: 32, target: 8, injectFault: 'renderThumbnail', delayMs: 12 }] },
  });
  await new Promise((r) => globalThis.setTimeout(r, 60));
  const err = env.getDelayedError();
  assert.ok(err, '延迟回调应捕获到抛出的错误');
  assert.match(err.stack, /thumb-a\.bundle\.js:42/);
  assert.ok(err.message.includes('fp-A-7c4a91e0a2'));
});

test('Worker 正常任务真实产出 RGBA 缩略图消息（像素字节数自洽）', () => {
  const b = BUNDLES[1];
  const env = runWorkerInVm(b);
  env.sandbox.onmessage({
    data: { type: 'start', jobs: [{ jobId: 'ok', seed: 5, width: 40, height: 20, target: 10, delayMs: 0 }] },
  });
  const thumb = env.messages.find((m) => m.msg.type === 'thumb');
  assert.ok(thumb, '应收到 thumb 消息');
  assert.equal(thumb.msg.width, 10);
  assert.equal(thumb.msg.height, 5); // 20 * 10 / 40
  assert.equal(thumb.msg.bytes, 10 * 5 * 4);
  // 像素缓冲由 vm 上下文创建，跨 realm 不能用 instanceof；用 toString/byteLength 判定。
  assert.equal(Object.prototype.toString.call(thumb.msg.pixels), '[object ArrayBuffer]');
  assert.equal(thumb.msg.pixels.byteLength, 200);
});

test('主线程 A/B 包：window.__thumbMain__ 注册；故障调用堆栈指向 main bundle:42；正常调用返回校验和', () => {
  for (const b of BUNDLES.filter((x) => x.kind === 'main')) {
    const code = readBundle(b.rel);
    const windowObj = {};
    const sandbox = { window: windowObj, console, Math, Uint8ClampedArray };
    vm.runInNewContext(code, sandbox, { filename: b.file });
    const action = windowObj.__thumbMain__;
    assert.ok(action, `${b.file} 应注册 window.__thumbMain__`);
    assert.equal(action.fp, b.fp);
    assert.equal(action.entry, 'main/renderThumbnail');
    assert.throws(
      () => action.runRenderFault(),
      (err) => {
        assert.match(err.stack, new RegExp(`${b.file}:42`), `主线程堆栈应指向 ${b.file}:42：\n${err.stack}`);
        return true;
      },
    );
    const ok = action.runNormal();
    assert.equal(ok.entry, 'main/renderThumbnail');
    assert.equal(ok.fp, b.fp);
    assert.ok(Number.isInteger(ok.checksum));
  }
});
