/* 校准台 · 透明指示层
 *
 * 设计要点（与题目故障一一对应）：
 *  1. 盖片是绝对定位覆盖层，模式切换只改 pointer-events / 边框样式，
 *     不参与布局流，因此开关盖片不会把载尺挤开 24px。
 *  2. 翻页在同一任务内同步切换两层按钮的 display，没有过渡/动画，
 *     旧按钮不可能残留一帧。
 *  3. 命中判定用“几何模型”完成，再与浏览器 elementFromPoint 逐点比对，
 *     连点结果按屏幕最上层可操作目标记录；不一致会计入命中一致性。
 *  4. 载尺（ruler）位于 track 坐标系内，滚动只改变视口滚动量，
 *     载尺左缘相对滚动内容的漂移理论值为 0（阈值 1 CSS px）。
 */
(() => {
  'use strict';

  const EPS = 1;
  const COLS = 16;
  const ROWS = 4;
  const CELL_W = 24;
  const CELL_H = 30;
  const RULER_H = 18;
  const COVER_COLS = 2; // 覆盖前两格
  const COVER_ROWS = 2; // 覆盖两排

  const $ = (id) => document.getElementById(id);

  const el = {
    viewport: $('viewport'),
    track: $('track'),
    cells: $('cells'),
    cover: $('cover'),
    coverSurface: $('cover-surface'),
    handle: $('cover-handle'),
    range: $('scroll-range'),
    scrollOut: $('scroll-out'),
    modeReadout: $('mode-readout'),
    statCover: $('stat-cover'),
    statCell: $('stat-cell'),
    statHandle: $('stat-handle'),
    statLast: $('stat-last'),
    statDrift: $('stat-drift'),
    statAudit: $('stat-audit'),
    statScroll: $('stat-scroll'),
    statStale: $('stat-stale'),
    log: $('log'),
    clearLog: $('clear-log'),
    modeButtons: Array.from(document.querySelectorAll('[data-mode].seg')),
    pageButtons: Array.from(document.querySelectorAll('.page-btn')),
  };

  const state = {
    mode: 'block',
    page: 1,
    clicks: 0,
    coverHits: 0,
    cellHits: 0,
    handleHits: 0,
    auditPass: 0,
    auditFail: 0,
    maxDrift: 0,
    staleFrames: 0,
    lastHit: '—',
  };

  const layers = new Map(); // page -> layer element

  // ---------- 构建按钮层（两页同时存在于 DOM，同步切换显示） ----------
  function buildLayers() {
    for (let page = 1; page <= 2; page++) {
      const layer = document.createElement('div');
      layer.className = 'cell-layer';
      layer.dataset.page = String(page);
      layer.setAttribute('role', 'rowgroup');
      layer.setAttribute('aria-label', `第 ${page} 页按钮`);
      for (let r = 0; r < ROWS; r++) {
        for (let c = 0; c < COLS; c++) {
          const b = document.createElement('button');
          b.type = 'button';
          b.className = 'cell';
          b.dataset.page = String(page);
          b.dataset.hit = `p${page}-c${c + 1}-r${r + 1}`;
          b.dataset.col = String(c);
          b.dataset.row = String(r);
          b.style.left = `${c * CELL_W}px`;
          b.style.top = `${r * CELL_H}px`;
          b.textContent = String(c + 1);
          b.title = `第 ${page} 页 · 第 ${r + 1} 排 · 第 ${c + 1} 格`;
          layer.appendChild(b);
        }
      }
      el.cells.appendChild(layer);
      layers.set(page, layer);
    }
  }

  // ---------- 载尺 ----------
  function buildRuler() {
    const ruler = document.createElement('div');
    ruler.className = 'ruler';
    ruler.id = 'ruler';
    ruler.setAttribute('aria-hidden', 'true');
    for (let c = 0; c < COLS; c++) {
      const t = document.createElement('span');
      t.className = 'ruler-tick';
      t.style.left = `${c * CELL_W}px`;
      t.textContent = String(c + 1);
      ruler.appendChild(t);
    }
    el.track.prepend(ruler);
  }

  // ---------- 页面 / 模式（同步生效，绝不延迟到下一帧） ----------
  function applyPage(page, { silent = false } = {}) {
    state.page = page;
    for (const [p, layer] of layers) {
      layer.style.display = p === page ? '' : 'none';
    }
    el.track.dataset.page = String(page);
    el.cells.dataset.page = String(page);
    for (const b of el.pageButtons) {
      const on = Number(b.dataset.page) === page;
      b.classList.toggle('is-active', on);
      b.setAttribute('aria-pressed', String(on));
    }
    if (!silent) pushLog(`翻页 → 第 ${page} 页`, 'k');
  }

  function applyMode(mode, { silent = false } = {}) {
    state.mode = mode;
    el.cover.dataset.mode = mode;
    el.modeReadout.dataset.mode = mode;
    el.modeReadout.textContent = mode === 'block' ? '模式：拦截' : '模式：穿透';
    // 只对非交互的表面加 aria-hidden；把手始终可点，不能被隐藏语义包住。
    el.coverSurface.setAttribute('aria-hidden', mode === 'pass' ? 'true' : 'false');
    for (const b of el.modeButtons) {
      const on = b.dataset.mode === mode;
      b.classList.toggle('is-active', on);
      b.setAttribute('aria-pressed', String(on));
    }
    if (!silent) pushLog(`模式 → ${mode === 'block' ? '拦截' : '穿透'}`, 'k');
  }

  // ---------- 几何模型（不依赖 elementFromPoint） ----------
  function metrics() {
    const trackRect = el.track.getBoundingClientRect();
    const vr = el.viewport.getBoundingClientRect();
    return {
      trackRect,
      viewRect: vr,
      scrollLeft: el.viewport.scrollLeft,
      // 载尺左缘相对滚动内容的偏移：两者都在同一坐标系，差值应恒为 0。
      rulerDrift: rulerLeft() - trackRect.left,
    };
  }

  function rulerLeft() {
    const r = document.getElementById('ruler');
    return r ? r.getBoundingClientRect().left : NaN;
  }

  /**
   * 模型预测 (x, y) 处最上层可操作目标。
   * 返回 { kind: 'cover'|'handle'|'cell'|'none', id? }
   */
  function modelHit(x, y) {
    const { trackRect, viewRect } = metrics();
    if (x < viewRect.left || x > viewRect.right || y < viewRect.top || y > viewRect.bottom) {
      return { kind: 'none', id: 'outside' };
    }

    // 视口内容原点是 track 左上角（滚动由 viewport 承担）。
    const ox = trackRect.left;
    const oy = trackRect.top;

    // 把手：两种模式下都在。
    const hr = el.handle.getBoundingClientRect();
    if (x >= hr.left && x < hr.right && y >= hr.top && y < hr.bottom) {
      return { kind: 'handle', id: 'handle' };
    }

    // 盖片可被把手拖动，几何以实际 rect 为准。
    const cr = el.cover.getBoundingClientRect();
    const inCover = x >= cr.left && x < cr.right && y >= cr.top && y < cr.bottom;

    if (state.mode === 'block' && inCover) {
      return { kind: 'cover', id: 'cover' };
    }
    if (state.mode === 'pass' && inCover) {
      // 穿透：落到覆盖范围下的格点。
    }

    const lx = x - ox;
    const ly = y - oy - RULER_H;
    if (lx < 0 || lx >= CELL_W * COLS || ly < 0 || ly >= CELL_H * ROWS) {
      return { kind: 'none', id: 'track' };
    }
    const c = Math.floor(lx / CELL_W);
    const r = Math.floor(ly / CELL_H);
    return { kind: 'cell', id: `p${state.page}-c${c + 1}-r${r + 1}`, col: c, row: r };
  }

  function actualHit(x, y) {
    const node = document.elementFromPoint(x, y);
    if (!node) return { kind: 'none', id: 'null' };
    if (node.closest('#cover-handle')) return { kind: 'handle', id: 'handle' };
    if (node.closest('#cover-surface')) return { kind: 'cover', id: 'cover' };
    const cell = node.closest('.cell');
    if (cell) return { kind: 'cell', id: cell.dataset.hit };
    return { kind: 'none', id: node.id || node.className || node.tagName.toLowerCase() };
  }

  // ---------- 记录与统计 ----------
  function pushLog(text, cls) {
    const li = document.createElement('li');
    const span = document.createElement('span');
    span.className = cls || '';
    span.textContent = text;
    li.appendChild(span);
    el.log.prepend(li);
    while (el.log.children.length > 200) el.log.lastChild.remove();
  }

  function refreshStats() {
    el.statCover.textContent = String(state.coverHits);
    el.statCell.textContent = String(state.cellHits);
    el.statHandle.textContent = String(state.handleHits);
    el.statLast.textContent = state.lastHit;
    el.statScroll.textContent = `${Math.round(el.viewport.scrollLeft)} px`;
    const drift = Math.abs(state.maxDrift);
    el.statDrift.textContent = `${drift.toFixed(2)}px`;
    el.statDrift.classList.toggle('bad', drift > EPS);
    el.statDrift.classList.toggle('good', drift <= EPS);
    const total = state.auditPass + state.auditFail;
    el.statAudit.textContent = `${state.auditFail === 0 ? '✓' : '✗'} ${state.auditPass}/${total}`;
    el.statAudit.classList.toggle('bad', state.auditFail > 0);
    el.statAudit.classList.toggle('good', state.auditFail === 0 && total > 0);
    el.statStale.textContent = String(state.staleFrames);
    el.statStale.classList.toggle('bad', state.staleFrames > 0);
  }

  function recordHit(hit, xxx, yyy) {
    state.clicks++;
    state.lastHit = hit.kind === 'cell' ? hit.id : hit.kind;
    if (hit.kind === 'cover') {
      state.coverHits++;
      pushLog(`盖片命中 @(${xxx|0},${yyy|0}) → 拦截`, 'v');
    } else if (hit.kind === 'handle') {
      state.handleHits++;
      pushLog(`把手命中 @(${xxx|0},${yyy|0})`, 'h');
    } else if (hit.kind === 'cell') {
      state.cellHits++;
      pushLog(`格点命中 @(${xxx|0},${yyy|0}) → ${hit.id}`, 'c');
    } else {
      pushLog(`空白命中 @(${xxx|0},${yyy|0}) → ${hit.id}`, '');
    }
    refreshStats();
    return hit;
  }

  // ---------- 逐点审计：模型 vs 浏览器实际最上层 ----------
  function auditPoint(x, y) {
    const expected = modelHit(x, y);
    const actual = actualHit(x, y);
    // 'none' 只比较“没有可操作目标”这一事实：不同背景节点（panel/track/…）
    // 都不参与交互，不应计为不一致。
    const sameKind = expected.kind === actual.kind;
    const sameId = expected.kind === 'none' ? true : expected.id === actual.id;
    const ok = sameKind && sameId;
    if (ok) state.auditPass++;
    else {
      state.auditFail++;
      pushLog(`不一致 @(${Math.round(x)},${Math.round(y)}) 期望 ${expected.kind}:${expected.id} 实际 ${actual.kind}:${actual.id}`, 'v');
    }
    return { ok, expected, actual };
  }

  function auditSweep(step = 2) {
    const vr = el.viewport.getBoundingClientRect();
    const out = { total: 0, bad: [] };
    for (let y = vr.top + 1; y < vr.bottom - 1; y += step) {
      for (let x = vr.left + 1; x < vr.right - 1; x += step) {
        const r = auditPoint(x, y);
        out.total++;
        if (!r.ok && out.bad.length < 10) out.bad.push({ x, y, ...r });
      }
    }
    refreshStats();
    return out;
  }

  // ---------- 交互 ----------
  el.viewport.addEventListener('pointerdown', (ev) => {
    const x = ev.clientX;
    const y = ev.clientY;
    const vr = el.viewport.getBoundingClientRect();
    if (x < vr.left || x > vr.right || y < vr.top || y > vr.bottom) return;
    // 先审计再记录：审计使用同一几何模型，记录使用真实事件目标。
    const audit = auditPoint(x, y);
    const target = ev.target;
    let kind = 'none';
    let id = target && target.id ? target.id : 'track';
    if (target && target.closest && target.closest('#cover-handle')) { kind = 'handle'; id = 'handle'; }
    else if (target && target.closest && target.closest('#cover-surface')) { kind = 'cover'; id = 'cover'; }
    else if (target && target.closest && target.closest('.cell')) {
      kind = 'cell';
      id = target.closest('.cell').dataset.hit;
    }
    const hit = { kind, id };
    // 浏览器实际命中的目标必须与模型一致，否则计入不一致（auditSweep 之外的双保险）。
    if (!audit.ok) refreshStats();
    recordHit(hit, x, y);
  });

  // 点击反馈（键盘触发也能走这里）
  el.cells.addEventListener('click', (ev) => {
    const cell = ev.target.closest && ev.target.closest('.cell');
    if (!cell) return;
    cell.classList.add('flash');
    setTimeout(() => cell.classList.remove('flash'), 120);
  });

  el.coverSurface.addEventListener('click', () => {
    pushLog('盖片表面点击（拦截中）', 'v');
  });

  el.handle.addEventListener('click', () => {
    pushLog('把手点击（两种模式均保留）', 'h');
  });

  // 把手拖动：让“把手始终可点”具备真实交互，且拖动不改动 track 布局。
  let drag = null;
  el.handle.addEventListener('pointerdown', (ev) => {
    ev.preventDefault();
    drag = {
      pointerId: ev.pointerId,
      startX: ev.clientX,
      startY: ev.clientY,
      // 相对载尺下沿的偏移：offsetTop 含 RULER_H，需要先扣掉。
      baseLeft: el.cover.offsetLeft,
      baseTop: el.cover.offsetTop - RULER_H,
      maxLeft: CELL_W * (COLS - COVER_COLS),
      maxTop: CELL_H * (ROWS - COVER_ROWS),
      moved: false,
    };
    el.handle.setPointerCapture(ev.pointerId);
  });

  el.handle.addEventListener('pointermove', (ev) => {
    if (!drag || ev.pointerId !== drag.pointerId) return;
    const dx = ev.clientX - drag.startX;
    const dy = ev.clientY - drag.startY;
    if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 3) return;
    drag.moved = true;
    const nx = Math.max(0, Math.min(drag.maxLeft, drag.baseLeft + dx));
    const ny = Math.max(0, Math.min(drag.maxTop, drag.baseTop + dy));
    el.cover.style.left = `${nx}px`;
    el.cover.style.top = `${RULER_H + ny}px`;
    measureDrift('拖动把手');
  });

  const endDrag = (ev) => {
    if (!drag || ev.pointerId !== drag.pointerId) return;
    const moved = drag.moved;
    drag = null;
    if (moved) pushLog('拖动把手：盖片移动（layout 稳定）', 'h');
  };
  el.handle.addEventListener('pointerup', endDrag);
  el.handle.addEventListener('pointercancel', endDrag);

  for (const b of el.modeButtons) {
    b.addEventListener('click', () => {
      const was = state.mode;
      applyMode(b.dataset.mode);
      measureDrift(`模式 ${was}→${b.dataset.mode}`);
    });
  }

  for (const b of el.pageButtons) {
    b.addEventListener('click', () => {
      applyPage(Number(b.dataset.page));
      measureDrift(`翻页→${b.dataset.page}`);
    });
  }

  el.clearLog.addEventListener('click', () => {
    el.log.replaceChildren();
  });

  // 滚动同步
  function syncRange() {
    const max = Math.max(0, el.viewport.scrollWidth - el.viewport.clientWidth);
    el.range.max = String(max);
    el.range.value = String(Math.round(el.viewport.scrollLeft));
    el.scrollOut.textContent = `${Math.round(el.viewport.scrollLeft)} / ${max} px`;
    el.statScroll.textContent = `${Math.round(el.viewport.scrollLeft)} px`;
  }

  el.viewport.addEventListener('scroll', () => {
    syncRange();
    measureDrift('滚动');
  }, { passive: true });

  el.range.addEventListener('input', () => {
    el.viewport.scrollLeft = Number(el.range.value);
    measureDrift('滑块');
  });

  el.viewport.addEventListener('wheel', (ev) => {
    const max = el.viewport.scrollWidth - el.viewport.clientWidth;
    if (max <= 0) return;
    const d = Math.abs(ev.deltaY) > Math.abs(ev.deltaX) ? ev.deltaY : ev.deltaX;
    if (!d) return;
    const before = el.viewport.scrollLeft;
    el.viewport.scrollLeft = Math.max(0, Math.min(max, before + d));
    if (el.viewport.scrollLeft !== before) {
      ev.preventDefault();
      measureDrift('滚轮');
    }
  }, { passive: false });

  el.viewport.addEventListener('keydown', (ev) => {
    const step = ev.shiftKey ? CELL_W * 4 : CELL_W;
    if (ev.key === 'ArrowRight' || ev.key === 'ArrowLeft') {
      const max = el.viewport.scrollWidth - el.viewport.clientWidth;
      const d = ev.key === 'ArrowRight' ? step : -step;
      el.viewport.scrollLeft = Math.max(0, Math.min(max, el.viewport.scrollLeft + d));
      ev.preventDefault();
      measureDrift('方向键');
    }
  });

  function measureDrift(context) {
    const m = metrics();
    const drift = Math.abs(m.rulerDrift);
    if (drift > state.maxDrift) {
      state.maxDrift = drift;
      if (drift > EPS) pushLog(`载尺漂移 ${drift.toFixed(2)}px（${context}）`, 'v');
    }
    // 载尺左缘相对滚动内容左缘：两者都随 scrollLeft 同步移动，差值恒 0。
    refreshStats();
    return m;
  }

  // 陈旧帧监测：任何一帧出现非当前页按钮可见，即计为陈旧帧。
  function watchStaleFrames() {
    const check = () => {
      let stale = false;
      for (const [p, layer] of layers) {
        const visible = layer.offsetParent !== null || getComputedStyle(layer).display !== 'none';
        if (p !== state.page && visible) stale = true;
      }
      if (stale) {
        state.staleFrames++;
        pushLog(`陈旧帧：第 ${state.page} 页时检测到旧按钮可见`, 'v');
        refreshStats();
      }
      requestAnimationFrame(check);
    };
    requestAnimationFrame(check);
  }

  // ---------- 对外自检接口 ----------
  window.__calib = {
    get state() { return { ...state }; },
    metrics,
    modelHit,
    actualHit,
    auditSweep,
    applyMode,
    applyPage,
    setScroll(v) {
      el.viewport.scrollLeft = v;
      syncRange();
      return el.viewport.scrollLeft;
    },
    syncRange,
    refreshStats,
    /** 盖片/载尺几何快照，用于验证 24px 挤压与 1px 漂移。 */
    snapshot() {
      const trackRect = el.track.getBoundingClientRect();
      const coverRect = el.cover.getBoundingClientRect();
      const vr = el.viewport.getBoundingClientRect();
      const handleRect = el.handle.getBoundingClientRect();
      return {
        trackWidth: trackRect.width,
        trackLeft: trackRect.left,
        trackTop: trackRect.top,
        coverWidth: coverRect.width,
        coverHeight: coverRect.height,
        coverLeft: coverRect.left,
        coverTop: coverRect.top,
        handleLeft: handleRect.left,
        handleTop: handleRect.top,
        rulerLeft: rulerLeft(),
        rulerDrift: rulerLeft() - trackRect.left,
        viewLeft: vr.left,
        viewTop: vr.top,
        viewWidth: vr.width,
        scrollLeft: el.viewport.scrollLeft,
        scrollWidth: el.viewport.scrollWidth,
        clientWidth: el.viewport.clientWidth,
        mode: state.mode,
        page: state.page,
        currentPageVisibleCells: el.cells.querySelectorAll(`.cell-layer[data-page="${state.page}"] .cell`).length,
      };
    },
    /** 把盖片放回初始位置（拖动测试后复位）。 */
    resetCover() {
      el.cover.style.left = '0px';
      el.cover.style.top = `${RULER_H}px`;
      refreshStats();
    },
  };

  // ---------- 启动 ----------
  buildRuler();
  buildLayers();
  applyMode('block', { silent: true });
  applyPage(1, { silent: true });
  syncRange();
  refreshStats();
  watchStaleFrames();
  window.addEventListener('resize', () => { syncRange(); measureDrift('窗口缩放'); });
})();
