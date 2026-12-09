'use strict';

const test = require('node:test');
const assert = require('node:assert');
const { boot, shutdown } = require('./harness.js');

test.after(shutdown);

let shared = null;
async function api() {
  if (!shared) shared = await boot();
  return shared;
}

test('键盘定位：一次按键 = 一次落点 = 一条历史，读数与地址栏一致', async () => {
  const { page, baseUrl } = await api();
  await page.goto(baseUrl + '?pos=50');
  // 聚焦轨道（真实鼠标点击会落在轨道坐标上，所以这里直接 focus 再用键盘）。
  await page.evaluate('document.getElementById("track").focus()');
  const s0 = await page.snapshot();
  assert.strictEqual(s0.readout, 50);

  const right1 = await page.key('ArrowRight');
  assert.strictEqual(right1.readout, 51, '右方向键 +1');
  assert.strictEqual(Number(right1.posParam), 51, '地址栏同步 +1');
  assert.strictEqual(right1.historyLength, s0.historyLength + 1, '每次按键新增 1 项历史');

  const right2 = await page.key('ArrowRight');
  assert.strictEqual(right2.readout, 52);
  assert.strictEqual(right2.historyLength, s0.historyLength + 2);

  const left1 = await page.key('ArrowLeft');
  assert.strictEqual(left1.readout, 51);
  assert.strictEqual(left1.historyLength, s0.historyLength + 3);

  const end = await page.key('End');
  assert.strictEqual(end.readout, 100, 'End 到上界 100');
  const back = await page.back();
  assert.strictEqual(back.readout, 51, '后退回上一落点（51 ← 52 ← 51 ← 100）');
  assert.strictEqual(Number(back.posParam), 51);
  const fwd = await page.forward();
  assert.strictEqual(fwd.readout, 100);

  // 下界夹取：从 0 继续按左键不变，也不应产生新历史。
  await page.goto(baseUrl + '?pos=0');
  await page.evaluate('document.getElementById("track").focus()');
  const z0 = await page.snapshot();
  const z1 = await page.key('ArrowLeft');
  assert.strictEqual(z1.readout, 0, '已在 0，不应变负');
  assert.strictEqual(z1.historyLength, z0.historyLength, '无变化不新增历史');
});

test('深链：带 ?pos= 打开时读数与地址栏一致，且不额外生成历史', async () => {
  const { page, baseUrl } = await api();
  await page.goto(baseUrl + '?pos=73');
  const s = await page.snapshot();
  assert.strictEqual(s.readout, 73);
  assert.strictEqual(Number(s.posParam), 73);

  // 非法/越界参数被夹取到边界，且地址栏被规范化写入同一项（不新增历史）。
  await page.goto(baseUrl + '?pos=999');
  const hi = await page.snapshot();
  assert.strictEqual(hi.readout, 100, '越界上界夹取为 100');
  assert.strictEqual(hi.search, '?pos=100', '地址栏被规范化为 100');

  await page.goto(baseUrl + '?pos=-50');
  const lo = await page.snapshot();
  assert.strictEqual(lo.readout, 0, '越界下界夹取为 0');
  assert.strictEqual(lo.search, '?pos=0');

  await page.goto(baseUrl + '?pos=abc');
  const bad = await page.snapshot();
  assert.strictEqual(bad.readout, 0, '非数字回落为 0');

  // 无参数 → 0
  await page.goto(baseUrl);
  const none = await page.snapshot();
  assert.strictEqual(none.readout, 0);
  assert.strictEqual(none.search, '?pos=0');
});
