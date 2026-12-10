// 纯状态机测试：真实断言，覆盖边界与慢网络乱序。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  createDesk,
  blockIndexAt,
  blocksIntersecting,
  RESOLUTIONS,
  BUDGETS,
} from '../src/core.js';
import { makeManualLoader, synthBlock } from '../src/synth.js';

const COARSE = RESOLUTIONS.coarse;
const FINE = RESOLUTIONS.fine;

function deskWith(loader, viewports, startFrame = 4096) {
  return createDesk({ loader, viewports, startFrame });
}

test('左闭右开：块末端的游标归入新块', () => {
  assert.equal(blockIndexAt(0, COARSE.blockFrames), 0);
  assert.equal(blockIndexAt(4095, COARSE.blockFrames), 0);
  assert.equal(blockIndexAt(4096, COARSE.blockFrames), 1);
  assert.equal(blockIndexAt(8191, COARSE.blockFrames), 1);
  assert.equal(blockIndexAt(8192, COARSE.blockFrames), 2);

  assert.equal(blockIndexAt(3071, FINE.blockFrames), 2);
  assert.equal(blockIndexAt(3072, FINE.blockFrames), 3);
  assert.equal(blockIndexAt(4095, FINE.blockFrames), 3);
  assert.equal(blockIndexAt(4096, FINE.blockFrames), 4);
  assert.equal(blockIndexAt(5119, FINE.blockFrames), 4);
  assert.equal(blockIndexAt(5120, FINE.blockFrames), 5);
});

test('块区间与区间相交计算', () => {
  assert.deepEqual([0, 4096], [0 * COARSE.blockFrames, 1 * COARSE.blockFrames]);
  assert.deepEqual(blocksIntersecting(3072, 5120, COARSE.blockFrames), [0, 1]);
  // 端点恰在 5120：右开，不算 coarse#1 的下一块
  assert.deepEqual(blocksIntersecting(4096, 5120, COARSE.blockFrames), [1]);
  assert.deepEqual(blocksIntersecting(3072, 5120, FINE.blockFrames), [3, 4]);
  assert.deepEqual(blocksIntersecting(4096, 6144, FINE.blockFrames), [4, 5]);
  assert.deepEqual(blocksIntersecting(3072, 6144, FINE.blockFrames), [3, 4, 5]);
  assert.deepEqual(blocksIntersecting(5000, 5000, FINE.blockFrames), []);
});

test('首次仅展示概览：两个粗略块的正文至多 1024 字节', async () => {
  const manual = makeManualLoader();
  const desk = deskWith(manual.loader, [
    { id: 'A', resolution: 'coarse', interval: [3072, 5120] },
    { id: 'B', resolution: 'coarse', interval: [4096, 6144] },
  ]);
  await manual.flushAll();
  await desk.whenSettled();
  const state = desk.getState();
  assert.deepEqual(state.stats.requestKeys.sort(), ['coarse#0', 'coarse#1']);
  assert.equal(state.stats.bodyBytes, 1024);
  assert.ok(state.stats.bodyBytes <= BUDGETS.overviewBodyBytes);
  // 重叠块只请求一次
  assert.equal(state.stats.requestCount, 2);
  assert.ok(state.stats.duplicateSuppressed >= 1);
});

test('冷会话：两个粗块 + 三个精细块共 7168 字节', async () => {
  const manual = makeManualLoader();
  const desk = deskWith(manual.loader, [
    { id: 'A', resolution: 'coarse', interval: [3072, 5120] },
    { id: 'B', resolution: 'fine', interval: [4096, 6144] },
  ]);
  await manual.flushAll();
  await desk.whenSettled();
  assert.deepEqual(desk.getState().stats.requestKeys.sort(), ['coarse#0', 'coarse#1', 'fine#4', 'fine#5']);
  const afterFirstFine = desk.getState().stats.bodyBytes;
  assert.equal(afterFirstFine, 512 * 2 + 2048 * 2);

  // 精细窗换到另一个可能位置，只新增一块精细图
  desk.configureViewport('B', { interval: [3072, 5120] });
  await manual.flushAll();
  await desk.whenSettled();
  const state = desk.getState();
  assert.deepEqual(
    [...new Set(state.stats.requestKeys)].sort(),
    ['coarse#0', 'coarse#1', 'fine#3', 'fine#4', 'fine#5'],
  );
  assert.equal(state.stats.bodyBytes, BUDGETS.sessionBodyBytes);
  assert.ok(state.stats.bodyBytes <= BUDGETS.sessionBodyBytes);
});

test('迟到的概览响应不会覆盖已经可读的精细图', async () => {
  const manual = makeManualLoader();
  const desk = deskWith(manual.loader, [
    { id: 'A', resolution: 'coarse', interval: [3072, 5120] },
    { id: 'B', resolution: 'fine', interval: [4096, 6144] },
  ]);

  // 先让精细结果到达，视口 B 可读；A 的概览仍在路上。
  await manual.resolveKey('fine#4');
  await manual.resolveKey('fine#5');
  await desk.whenViewportSettled('B');
  let state = desk.getState();
  const vpB = state.viewports.find((v) => v.id === 'B');
  assert.equal(vpB.status, 'settled');
  assert.equal(vpB.resolution, 'fine');
  assert.equal(vpB.currentKey, 'fine#4');
  assert.equal(state.viewports.find((v) => v.id === 'A').status, 'loading');

  // 随后迟到的概览块到达：只应影响 A，绝不能盖回 B。
  await manual.resolveKey('coarse#0');
  await manual.resolveKey('coarse#1');
  await desk.whenSettled();
  state = desk.getState();
  const vpB2 = state.viewports.find((v) => v.id === 'B');
  assert.equal(vpB2.resolution, 'fine');
  assert.equal(vpB2.currentKey, 'fine#4');
  assert.equal(vpB2.blockInterval[0], 4096);
  assert.equal(vpB2.blockInterval[1], 5120);
  assert.ok(vpB2.left > 0);
  assert.notEqual(vpB2.left, vpB2.right, '左右读数必须各自独立');
  // 概览视口本身完好
  const vpA = state.viewports.find((v) => v.id === 'A');
  assert.equal(vpA.resolution, 'coarse');
  assert.equal(vpA.currentKey, 'coarse#1');
 });

test('旧分辨率的响应在缩放后迟到：丢弃且不改变当前画面', async () => {
  const manual = makeManualLoader();
  const desk = deskWith(manual.loader, [
    { id: 'A', resolution: 'coarse', interval: [3072, 5120] },
    { id: 'B', resolution: 'coarse', interval: [3072, 5120] },
  ]);
  // B 立即缩放到精细，粗略请求仍在路上。
  desk.setResolution('B', 'fine');
  await manual.flushAll();
  await desk.whenSettled();
  const state = desk.getState();
  const vpB = state.viewports.find((v) => v.id === 'B');
  assert.equal(vpB.resolution, 'fine');
  assert.deepEqual(vpB.loadedKeys.sort(), ['fine#3', 'fine#4']);
  assert.equal(vpB.currentKey, 'fine#4');
});

test('游标恰在块末端 4096 时两个视口都归入新块', async () => {
  const manual = makeManualLoader();
  const desk = deskWith(manual.loader, [
    { id: 'A', resolution: 'coarse', interval: [3072, 5120] },
    { id: 'B', resolution: 'fine', interval: [3072, 5120] },
  ]);
  await manual.flushAll();
  await desk.whenSettled();
  let state = desk.getState();
  assert.equal(state.viewports.find((v) => v.id === 'A').currentKey, 'coarse#1');
  assert.equal(state.viewports.find((v) => v.id === 'B').currentKey, 'fine#4');
  assert.deepEqual(state.viewports.find((v) => v.id === 'B').blockInterval, [4096, 5120]);

  desk.setFrame(4095);
  await manual.flushAll();
  await desk.whenSettled();
  state = desk.getState();
  assert.equal(state.viewports.find((v) => v.id === 'A').currentKey, 'coarse#0');
  assert.equal(state.viewports.find((v) => v.id === 'B').currentKey, 'fine#3');
  assert.deepEqual(state.viewports.find((v) => v.id === 'B').blockInterval, [3072, 4096]);

  desk.setFrame(4096);
  await manual.flushAll();
  await desk.whenSettled();
  state = desk.getState();
  assert.equal(state.viewports.find((v) => v.id === 'A').currentKey, 'coarse#1');
  assert.equal(state.viewports.find((v) => v.id === 'B').currentKey, 'fine#4');
});

test('每个块在瀑布里只出现一次，正文每块只统计一次', async () => {
  const manual = makeManualLoader();
  const desk = deskWith(manual.loader, [
    { id: 'A', resolution: 'fine', interval: [4096, 6144] },
    { id: 'B', resolution: 'fine', interval: [4096, 6144] },
  ]);
  await manual.flushAll();
  await desk.whenSettled();
  const state = desk.getState();
  const keys = state.stats.requestKeys;
  assert.deepEqual([...new Set(keys)].sort(), keys.sort(), '请求键不得重复');
  assert.deepEqual(keys.sort(), ['fine#4', 'fine#5']);
  assert.equal(state.stats.bodyBytes, 4096);
  assert.ok(state.stats.duplicateSuppressed >= 2);
});

test('方向相反的拖动：两个视口各自保持分辨率、区间与读数', async () => {
  const manual = makeManualLoader();
  const desk = deskWith(manual.loader, [
    { id: 'A', resolution: 'coarse', interval: [3072, 5120] },
    { id: 'B', resolution: 'fine', interval: [4096, 6144] },
  ]);
  await manual.flushAll();
  await desk.whenSettled();

  desk.pan('A', -1024); // A 向左
  desk.pan('B', 1024); // B 向右
  await manual.flushAll();
  await desk.whenSettled();

  let state = desk.getState();
  let [A, B] = state.viewports;
  assert.equal(A.resolution, 'coarse');
  assert.deepEqual(A.interval, [2048, 4096]);
  assert.equal(B.resolution, 'fine');
  assert.deepEqual(B.interval, [5120, 7168]);

  // 反向再拖回来
  desk.pan('A', 1024);
  desk.pan('B', -1024);
  await manual.flushAll();
  await desk.whenSettled();
  state = desk.getState();
  [A, B] = state.viewports;
  assert.deepEqual(A.interval, [3072, 5120]);
  assert.deepEqual(B.interval, [4096, 6144]);
  assert.equal(A.currentKey, 'coarse#1');
  assert.equal(B.currentKey, 'fine#4');
  assert.equal(A.left, synthBlock('coarse', 1).left);
  assert.equal(B.left, synthBlock('fine', 4).left);
  assert.notEqual(B.left, B.right);
});

test('三个精细块左右读数各不相同', () => {
  for (const index of [3, 4, 5]) {
    const block = synthBlock('fine', index);
    assert.equal(block.bytes, 2048);
    assert.equal(block.body.length, 2048);
    assert.notEqual(block.left, block.right, `精细块 ${index} 左右读数不能相同`);
  }
  const lefts = [3, 4, 5].map((i) => `${synthBlock('fine', i).left}/${synthBlock('fine', i).right}`);
  assert.equal(new Set(lefts).size, 3, '三个精细块的读数组合应各不相同');
});

test('概览块正文 512 字节，精细块正文 2048 字节', () => {
  for (const [resolution, spec] of Object.entries(RESOLUTIONS)) {
    const block = synthBlock(resolution, 4);
    assert.equal(block.bytes, spec.bodyBytes);
    assert.equal(block.body.length, spec.bodyBytes);
    assert.equal(spec.channelBytes * 2, spec.bodyBytes);
  }
  assert.equal(COARSE.blockFrames, 4096);
  assert.equal(FINE.blockFrames, 1024);
  assert.equal(COARSE.bodyBytes, 512);
  assert.equal(FINE.bodyBytes, 2048);
});

test('非法输入被拒绝：区间必须左闭右开且非空', () => {
  assert.deepEqual(blocksIntersecting(10, 10, 1024), [], '空区间的块列表为空');
  const desk = deskWith(makeManualLoader().loader, [
    { id: 'A', resolution: 'coarse', interval: [3072, 5120] },
    { id: 'B', resolution: 'fine', interval: [4096, 6144] },
  ]);
  assert.throws(() => desk.setInterval('A', 5120, 5120), /start < end/);
  assert.throws(() => desk.setInterval('A', 5120, 4096), /start < end/);
  assert.throws(() => desk.setFrame(-1), /非负/);
  assert.throws(() => desk.setFrame(1.5), /整数/);
});
