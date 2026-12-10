// 旋钮 DOM 控制器。
//
// 关键不变量：
// 1. 37 个刻线都是独立可聚焦元素（<button>），身份不随转动改变；
//    转动只修改父盘 .dial-disc 的 transform，刻线自身从不写入几何样式，
//    因此同帧内所有刻线角度必然一致，不存在“半盘不同角度”的中间帧。
// 2. 每个动画帧最多一次 transform 写入；同一帧内的连续 rotate() 请求
//    会被合并（中间目标不产生任何写入，也不会出现在屏幕上）。

import {
  TICK_COUNT,
  TICK_SPACING,
  norm360,
  readAt,
  tickPoint,
} from './geometry.js';

export const TICK_SIZE = 22; // px，固定尺寸，便于用 margin 居中而不写 transform

/**
 * @param {HTMLElement} stage 挂载容器
 * @param {object} [opts]
 */
export function createDial(stage, opts = {}) {
  const radius = opts.radius ?? 80;
  const margin = opts.margin ?? 28;
  const size = (radius + margin) * 2;
  const center = { x: size / 2, y: size / 2 };
  const onTickClick = opts.onTickClick ?? (() => {});
  const onBackgroundPick = opts.onBackgroundPick ?? (() => {});

  const root = document.createElement('div');
  root.className = 'dial-root';
  root.style.width = `${size}px`;
  root.style.height = `${size}px`;

  const disc = document.createElement('div');
  disc.className = 'dial-disc';
  disc.style.width = `${size}px`;
  disc.style.height = `${size}px`;
  root.appendChild(disc);

  const ticks = [];
  for (let i = 0; i < TICK_COUNT; i++) {
    // 初始盘面 rotation=0：i 号刻线位于其静止方位 i * 刻线角距处
    const p = tickPoint(center, radius, i, 0);
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'dial-tick';
    btn.dataset.index = String(i);
    btn.setAttribute('aria-label', `刻线 ${i}`);
    btn.textContent = String(i);
    btn.style.left = `${p.x}px`;
    btn.style.top = `${p.y}px`;
    btn.style.marginLeft = `${-TICK_SIZE / 2}px`;
    btn.style.marginTop = `${-TICK_SIZE / 2}px`;
    btn.addEventListener('click', (event) => {
      onTickClick(i, event);
    });
    disc.appendChild(btn);
    ticks.push(btn);
  }

  // 点击盘面空白处时，按真实视口坐标点选读数（可能为 null）
  root.addEventListener('click', (event) => {
    if (event.target.closest('.dial-tick')) return;
    onBackgroundPick(
      readAtScreen(event.clientX, event.clientY),
      { x: event.clientX, y: event.clientY },
      event,
    );
  });

  stage.appendChild(root);

  let rotation = 0;                 // 已生效的盘面角（度，顺时针为正）
  let pendingTarget = null;         // 本帧合并后的待写入目标角
  let frameHandle = 0;
  let waiters = [];
  let writeCount = 0;               // 几何样式写入总次数
  let skippedCoalesced = 0;         // 被同帧合并、未产生写入的请求数
  let skippedNoop = 0;              // 目标角未变化、未产生写入的请求数

  function flush() {
    frameHandle = 0;
    const target = pendingTarget;
    pendingTarget = null;
    const currentWaiters = waiters;
    waiters = [];
    // 全仪器唯一的几何样式写入点
    disc.style.transform = `rotate(${target}deg)`;
    rotation = target;
    writeCount += 1;
    currentWaiters.forEach((resolve) => resolve(target));
  }

  /**
   * 请求把盘面转到绝对角度 targetDeg（顺时针为正，可超过 360，
   * 保留整圈数以便支持顺时针一圈后再反向回拨的连续序列）。
   * 返回在写入实际发生后 resolve 的 Promise。
   */
  function rotateTo(targetDeg) {
    const target = targetDeg;
    if (target === rotation && pendingTarget === null) {
      skippedNoop += 1;
      return Promise.resolve(rotation);
    }
    if (pendingTarget !== null && pendingTarget !== target) {
      // 同一帧内此前的目标被新目标取代，不会获得任何样式写入
      skippedCoalesced += 1;
    }
    pendingTarget = target;
    if (!frameHandle) {
      frameHandle = requestAnimationFrame(flush);
    }
    return new Promise((resolve) => {
      waiters.push(resolve);
    });
  }

  /** 相对当前已生效角度转动 deltaDeg 度（正=顺时针）。 */
  function rotateBy(deltaDeg) {
    const base = pendingTarget ?? rotation;
    return rotateTo(base + deltaDeg);
  }

  /** 等待所有已排队的转动写入完成。 */
  function settled() {
    if (!frameHandle) return Promise.resolve(rotation);
    return new Promise((resolve) => waiters.push(resolve));
  }

  function getRotation() {
    return rotation;
  }

  function getTickElement(index) {
    return ticks[((index % TICK_COUNT) + TICK_COUNT) % TICK_COUNT];
  }

  function getFocusedTickIndex() {
    const el = document.activeElement;
    if (!el || !el.classList || !el.classList.contains('dial-tick')) return null;
    return Number(el.dataset.index);
  }

  function writeStats() {
    return { writeCount, skippedCoalesced, skippedNoop };
  }

  /**
   * 按视口屏幕坐标点选刻线。使用真实布局矩形计算中心与缩放，
   * 读数返回原刻号 0..36，未命中返回 null。
   */
  function readAtScreen(clientX, clientY, options) {
    const rect = root.getBoundingClientRect();
    const scale = rect.width / size;
    const viewportCenter = {
      x: rect.left + rect.width / 2,
      y: rect.top + rect.height / 2,
    };
    return readAt(
      viewportCenter,
      radius * scale,
      clientX,
      clientY,
      rotation,
      options,
    );
  }

  /** 某刻号当前在视口中的实际中心坐标（随盘面旋转更新）。 */
  function tickViewportPoint(index) {
    const p = getTickElement(index).getBoundingClientRect();
    return { x: p.left + p.width / 2, y: p.top + p.height / 2 };
  }

  function destroy() {
    if (frameHandle) cancelAnimationFrame(frameHandle);
    frameHandle = 0;
    pendingTarget = null;
    const currentWaiters = waiters;
    waiters = [];
    // 销毁后不再有写入，等待者以当前已生效角度结算，避免悬挂 Promise
    currentWaiters.forEach((resolve) => resolve(rotation));
    root.remove();
  }

  return {
    TICK_COUNT,
    TICK_SPACING,
    radius,
    size,
    root,
    disc,
    ticks,
    rotateTo,
    rotateBy,
    settled,
    getRotation,
    getTickElement,
    getFocusedTickIndex,
    readAtScreen,
    tickViewportPoint,
    writeStats,
    destroy,
  };
}
