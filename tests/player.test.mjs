// player.test.mjs — SubtitlePlayer 集成测试。
// 动效包通过真实动态 import 加载（file:// URL），帧时钟由手动 rAF 驱动。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SubtitlePlayer } from '../src/subtitle-player.mjs';
import { createFakeElement, createMatchMedia, createManualRaf, installManualGlobals } from './helpers/dom-shim.mjs';

const S = (id) => ({ id, text: `句子-${id}` });
const settle = () => new Promise((r) => setTimeout(r, 0));

function makePlayer({ reduced = false } = {}) {
  const timers = createManualRaf();
  installManualGlobals(timers);
  const el = createFakeElement();
  const reader = createFakeElement();
  const matchMedia = createMatchMedia(reduced);
  const logs = [];
  const player = new SubtitlePlayer({
    element: el,
    readerElement: reader,
    matchMedia,
    duration: 200,
    onLog: (m) => logs.push(m),
  });
  return { timers, el, reader, matchMedia, player, logs };
}

test('普通模式：首次播放触发一次懒加载，淡变结束后确认回执', async () => {
  const { timers, player, reader } = makePlayer();
  assert.equal(player.engineLoaded, false);
  const handle = player.select(S('A'));
  assert.equal(player.engineLoading, true); // 已发起加载，但模块尚未求值
  await settle(); // 动态 import 完成，引擎创建并排队第一帧
  assert.equal(player.engineLoaded, true);

  timers.runFor(200); // 驱动淡变到 1
  await settle(); // fadeTo 完成后的 then 链执行确认
  assert.equal(handle.isCurrent(), true);
  assert.equal(reader.textContent, S('A').text);
  assert.equal(player.committed.value.id, 'A');
  assert.ok(Math.abs(player.currentOpacity - 1) < 1e-12);
});

test('连选三句且旧句回执最后到：阅读区始终是最后选中句', async () => {
  const { timers, player, reader, el } = makePlayer();
  const a = player.select(S('A'));
  const b = player.select(S('B'));
  const c = player.select(S('C'));
  await settle();

  // 模拟真实乱序：在自动回执发生前，手动让回执以 C → B → A 逆序到达
  assert.equal(c.confirm(), true);
  assert.equal(b.confirm(), false);
  assert.equal(a.confirm(), false);
  assert.equal(reader.textContent, S('C').text);
  assert.equal(el.textContent, S('C').text); // 主字幕也始终是最新句

  timers.runFor(200);
  await settle();
  // A、B 的渐变链路结束时因 token 过期不会再确认；提交不增加
  assert.equal(player.committed.value.id, 'C');
  assert.equal(player.committed.token, c.token);
});

test('快速连选不产生额外确认：只有最新句的渐变完成时回执', async () => {
  const { timers, player, reader } = makePlayer();
  player.select(S('A'));
  timers.tick(40);
  player.select(S('B'));
  timers.tick(40);
  player.select(S('C'));
  await settle();
  timers.runFor(200);
  await settle();
  assert.equal(reader.textContent, S('C').text);
  assert.equal(player.committed.value.id, 'C');
});

test('减少动态效果：即时显示目标状态，零动效包加载', async () => {
  const { player, reader, el, logs } = makePlayer({ reduced: true });
  const handle = player.select(S('A'));
  assert.equal(player.engineLoaded, false);
  assert.equal(player.engineLoading, false, '减少动态效果下不得发起动效包请求');
  assert.equal(el.style.opacity, '1');
  assert.equal(reader.textContent, S('A').text);
  assert.equal(handle.isCurrent(), true);
  const v0 = await player.hide();
  assert.equal(v0, 0);
  const v1 = await player.show();
  assert.equal(v1, 1);
  assert.equal(player.engineLoaded, false);
  assert.ok(logs.every((m) => !m.includes('动效包已加载')));
});

test('模式中途切换：减少动态效果期间不加载，恢复后首次播放才加载且仅一次', async () => {
  const { timers, player, matchMedia } = makePlayer({ reduced: true });
  player.select(S('A'));
  assert.equal(player.engineLoaded, false);

  matchMedia.setMatches(false); // 用户/系统切回普通模式
  const handle = player.select(S('B'));
  await settle();
  assert.equal(player.engineLoaded, true);
  timers.runFor(200);
  await settle();
  assert.equal(player.committed.value.id, 'B');

  matchMedia.setMatches(true); // 再次开启减少动态效果
  player.select(S('C'));
  assert.equal(player.committed.value.id, 'C'); // 即时确认
  assert.ok(handle.token < player.committed.token);
});

test('渐变中反向：hide 与 show 互相中断，透明度从实际值衔接', async () => {
  const { timers, player, el } = makePlayer();
  player.select(S('A'));
  await settle();
  timers.runFor(200);
  await settle();

  const hideP = player.hide(200);
  await settle(); // 确保 hide 的引擎调用与首帧已排队
  timers.tick(100); // 淡出到 50%
  const mid = player.currentOpacity;
  assert.ok(Math.abs(mid - 0.5) < 1e-12);
  const before = player.currentOpacity;
  const showP = player.show(200); // 中途反向
  assert.equal(Math.abs(player.currentOpacity - before), 0, '反向瞬间零跳变');
  timers.runFor(200);
  await Promise.all([hideP, showP]);
  assert.ok(Math.abs(Number(el.style.opacity) - 1) < 1e-12);
});
