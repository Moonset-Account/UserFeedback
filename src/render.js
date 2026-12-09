/**
 * render.js — 纯 DOM 呈现层（浏览器）。
 *
 * 只负责把几何与写入 sink 落到真实 DOM：
 *  - createStageView 构建 32 个高度不同的目标条、缝隙、主标记与“旧实现”对照幽灵标记；
 *  - writeMarker / writeGhost 是真正给 style.transform 赋值的“位置写入”边界，
 *    内部计数 domMainWrites / domGhostWrites，供浏览器测试核对；
 *  - 呈现层不做任何经过判定，也不做写入合并（合并在 CoalescedDragTracker 内）。
 */

/**
 * 在 container 内挂载轨道舞台。
 * @param {HTMLElement} container
 * @param {ReturnType<import('./drag-core.js').createTrackGeometry>} geometry
 */
export function createStageView(container, geometry) {
  container.classList.add('stage-view');
  container.innerHTML = `
    <div class="track-viewport" data-testid="track-viewport" aria-label="32 个高度不同的目标轨道，可拖动标记">
      <div class="track-content" data-testid="track-content"
           style="height:${geometry.contentHeight}px">
        ${geometry.targets
          .map(
            (t) => `
          <div class="target" data-testid="target-${t.id}" data-target-id="${t.id}"
               style="top:${t.y}px;height:${t.h}px"
               title="${t.id} 高度 ${t.h}px（合成坐标）">
            <span class="target-index">${String(t.index + 1).padStart(2, '0')}</span>
            <span class="target-id">${t.id}</span>
            <span class="target-pass" data-role="pass-count" aria-label="经过次数"></span>
            <span class="target-height">高 ${t.h}px</span>
          </div>`,
          )
          .join('')}
        <div class="landing-pins" data-testid="landing-pins"></div>
        <div class="marker marker-main" data-testid="marker-main"
             style="transform: translate3d(0, 0px, 0)" aria-hidden="true">
          <span class="marker-line"></span>
          <span class="marker-chip">标记</span>
        </div>
        <div class="marker marker-ghost" data-testid="marker-ghost"
             style="transform: translate3d(0, 0px, 0)" aria-hidden="true">
          <span class="marker-line ghost-line"></span>
          <span class="marker-chip ghost-chip">旧·直写</span>
        </div>
      </div>
    </div>
    <p class="stage-hint">轨道可上下滚动；每条目标的像素高度按合成几何渲染（20–82px，两两不同），
      相邻目标之间的空白即“缝隙”，指针落在缝隙中命中结果为无命中。</p>
  `;

  const viewport = container.querySelector('[data-testid="track-viewport"]');
  const content = container.querySelector('[data-testid="track-content"]');
  const marker = container.querySelector('[data-testid="marker-main"]');
  const ghost = container.querySelector('[data-testid="marker-ghost"]');
  const pinsLayer = container.querySelector('[data-testid="landing-pins"]');
  const targetEls = new Map();
  for (const t of geometry.targets) {
    targetEls.set(t.id, container.querySelector(`[data-target-id="${t.id}"]`));
  }

  let domMainWrites = 0;
  let domGhostWrites = 0;

  function applyTransform(el, y) {
    // 只写 transform（合成层属性），不触发 layout。
    el.style.transform = `translate3d(0, ${Number(y).toFixed(2)}px, 0)`;
  }

  /** 合并后生产管线的位置写入（每刷新窗口至多一次）。 */
  function writeMarker(position) {
    domMainWrites += 1;
    applyTransform(marker, position.y);
    return domMainWrites;
  }

  /** 旧实现对照管线的位置写入（每条记录一次）。 */
  function writeGhost(position) {
    domGhostWrites += 1;
    applyTransform(ghost, position.y);
    return domGhostWrites;
  }

  /** 不计数的初始摆放 / 重置摆放。 */
  function placeMarkerAt(y = 0) {
    applyTransform(marker, y);
    applyTransform(ghost, y);
  }

  function addLandingPin(position, label) {
    const pin = document.createElement('div');
    pin.className = 'landing-pin';
    pin.dataset.testid = 'landing-pin';
    pin.style.top = `${position.y}px`;
    pin.innerHTML = `<span class="landing-dot"></span><span class="landing-label">${label}</span>`;
    pinsLayer.appendChild(pin);
    return pin;
  }

  function clearPins() {
    pinsLayer.querySelectorAll('.landing-pin').forEach((el) => el.remove());
  }

  function setActiveTarget(targetId) {
    for (const [id, el] of targetEls) {
      el.classList.toggle('is-active', id === targetId);
    }
  }

  function markTargetPassed(targetId, seq) {
    const el = targetEls.get(targetId);
    if (!el) return;
    el.classList.add('is-passed');
    el.dataset.passSeq = String(seq);
    const count = Number(el.dataset.passCount ?? '0') + 1;
    el.dataset.passCount = String(count);
    const badge = el.querySelector('[data-role="pass-count"]');
    if (badge) badge.textContent = count > 1 ? `×${count}` : '✓';
  }

  function clearPassMarks() {
    for (const el of targetEls.values()) {
      el.classList.remove('is-active', 'is-passed');
      delete el.dataset.passSeq;
      delete el.dataset.passCount;
      const badge = el.querySelector('[data-role="pass-count"]');
      if (badge) badge.textContent = '';
    }
  }

  function scrollToFollow(y) {
    // 脚本回放时让当前落点保持在视口中部附近（滚动本身不计入标记位置写入）。
    const target = y - viewport.clientHeight / 2 + 24;
    viewport.scrollTop = Math.max(0, target);
  }

  function resetVisuals() {
    clearPins();
    clearPassMarks();
    domMainWrites = 0;
    domGhostWrites = 0;
    placeMarkerAt(0);
    viewport.scrollTop = 0;
  }

  return {
    container,
    viewport,
    content,
    marker,
    ghost,
    pinsLayer,
    targetEls,
    geometry,
    writeMarker,
    writeGhost,
    placeMarkerAt,
    addLandingPin,
    clearPins,
    setActiveTarget,
    markTargetPassed,
    clearPassMarks,
    scrollToFollow,
    resetVisuals,
    get domMainWrites() {
      return domMainWrites;
    },
    get domGhostWrites() {
      return domGhostWrites;
    },
  };
}

/**
 * 把指针事件的 clientY 换算为轨道内容坐标 y。
 * 使用 content 的实时包围盒（已包含滚动偏移），因此滚动后依然正确。
 * @param {HTMLElement} contentEl
 * @param {number} clientY
 * @returns {number}
 */
export function clientYToContentY(contentEl, clientY) {
  const rect = contentEl.getBoundingClientRect();
  return clientY - rect.top;
}
