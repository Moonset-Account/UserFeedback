// js/app.js
// 标距层浏览器应用：挂载完整 UI 与 SVG 图纸，驱动分块渲染。
// index.html 与 tests/browser.test.html 共用同一个 mountGaugeApp，
// 因此浏览器测试针对的就是真实入口代码与真实 DOM。

import {
  DEFAULT_VIEW,
  PATH_UNITS,
  SAMPLE_ITERATIONS,
  planMarks,
  sampleMarkGeometry,
  createMarkSampler,
} from './geometry.js';
import { processSynchronously, createYield, defaultNow } from './scheduler.js';
import { LongTaskMonitor } from './longtask-monitor.js';

const SVG_NS = 'http://www.w3.org/2000/svg';
const BOARD_W = 700;
const BOARD_H = 520;
const BUDGET_MS = 6;       // 每个主线程任务块的连续工作时间预算（远低于 50ms 阈值）
const SAMPLE_BATCH = 500;  // 单个标记采样循环的同步批次迭代数（小颗粒，预算检查更密）

const TEMPLATE = `
<div class="ga-app">
  <header class="ga-header">
    <h1>标距层 · L 形图纸等距标记</h1>
    <p class="ga-sub">图线从原点向右 32 单位，再向下 32 单位；横、纵放大倍率独立。
      标记沿<strong>屏幕路径弧长</strong>真正等距（含两端），拐角两侧按各自放大后的距离计算，位置误差 ≤ 0.1 CSS px。</p>
  </header>
  <div class="ga-layout">
    <aside class="ga-side">
      <section class="ga-card">
        <h2>视图参数</h2>
        <label class="ga-field" for="ga-scale-x">
          <span class="ga-field-label">横向倍率 scaleX <b id="ga-scale-x-value">6.0</b> px / 模型单位</span>
          <input id="ga-scale-x" class="ga-range" type="range" min="2" max="12" step="0.5" value="6">
          <span class="ga-field-hint">水平段屏幕长度 = 32 × scaleX</span>
        </label>
        <label class="ga-field" for="ga-scale-y">
          <span class="ga-field-label">纵向倍率 scaleY <b id="ga-scale-y-value">5.0</b> px / 模型单位</span>
          <input id="ga-scale-y" class="ga-range" type="range" min="2" max="12" step="0.5" value="5">
          <span class="ga-field-hint">竖直段屏幕长度 = 32 × scaleY（与横向独立）</span>
        </label>
        <label class="ga-field" for="ga-count">
          <span class="ga-field-label">标记数量（含两端） <b id="ga-count-value">24</b> 个</span>
          <input id="ga-count" class="ga-range" type="range" min="2" max="64" step="1" value="24">
        </label>
      </section>

      <section class="ga-card">
        <h2>标距层操作</h2>
        <div class="ga-buttons">
          <button id="ga-btn-open" class="ga-btn ga-btn-primary" type="button">打开标距层（24）</button>
          <button id="ga-btn-expand" class="ga-btn ga-btn-primary" type="button">首次展开 24 → 37</button>
          <button id="ga-btn-redraw" class="ga-btn" type="button">按滑块数量重绘（分块）</button>
          <button id="ga-btn-acceptance" class="ga-btn ga-btn-accent" type="button">运行验收场景并检测长任务</button>
          <button id="ga-btn-legacy" class="ga-btn ga-btn-warn" type="button">诊断对照：旧版同步绘制</button>
        </div>
        <p class="ga-hint">修复实现：每个标记保留约 4ms 的既有几何采样，但按 ~12ms 预算分块、
          块间让出主线程，使单个任务远低于 50ms。旧版按钮把全部采样压进同一个任务，仅用于复现与阳性对照。</p>
      </section>

      <section class="ga-card ga-status-card">
        <h2>运行状态</h2>
        <div id="ga-phase" class="ga-phase">就绪：标距层尚未打开</div>
        <div class="ga-progress" aria-hidden="true"><div id="ga-progress-bar" class="ga-progress-bar" style="width:0%"></div></div>
        <div id="ga-progress-text" class="ga-progress-text">—</div>
        <dl class="ga-stats">
          <dt>已绘制标记</dt><dd id="ga-stat-drawn">0 / 0</dd>
          <dt>采样+挂载合计</dt><dd id="ga-stat-work">—</dd>
          <dt>分块数 / 最大块耗时</dt><dd id="ga-stat-chunks">—</dd>
          <dt>浏览器记录 ≥50ms 长任务</dt><dd id="ga-stat-long" class="ga-long-ok">0</dd>
          <dt>观测到的最长任务</dt><dd id="ga-stat-long-max">—</dd>
        </dl>
        <div id="ga-acceptance" class="ga-acceptance" hidden></div>
      </section>

      <section class="ga-card">
        <h2>事件日志</h2>
        <ul id="ga-log" class="ga-log" aria-live="polite"></ul>
      </section>
    </aside>

    <section class="ga-board-card">
      <div class="ga-board-toolbar">
        <span id="ga-layer-badge" class="ga-layer-badge">标距层：未打开</span>
        <span class="ga-legend"><i class="ga-legend-dot"></i>端点 / 标记　<i class="ga-legend-diamond"></i>拐角</span>
      </div>
      <div class="ga-board-scroll">
        <svg id="ga-board" class="ga-board" width="${BOARD_W}" height="${BOARD_H}"
             viewBox="0 0 ${BOARD_W} ${BOARD_H}" role="img"
             aria-label="从原点向右 32 单位再向下 32 单位的 L 形图纸与等距标距标记"></svg>
      </div>
      <p id="ga-board-meta" class="ga-board-meta"></p>
    </section>
  </div>
</div>`;

function clampCount(n) {
  const v = Math.round(Number(n));
  if (!Number.isFinite(v) || v < 2) throw new RangeError('标记数量必须是不小于 2 的整数');
  return Math.min(v, 200);
}

function svgEl(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined) continue;
    el.setAttribute(k, String(v));
  }
  return el;
}

export function mountGaugeApp(container, options = {}) {
  const root = typeof container === 'string' ? document.querySelector(container) : container;
  if (!root) throw new Error('mountGaugeApp: 容器不存在');
  root.innerHTML = TEMPLATE;

  // 每个标记既有几何采样的迭代数（成本模型常数）。默认取 geometry 的标定值；
  // 测试/诊断可注入更小的值以匹配目标机器上“约 4ms/标记”的基线。
  const sampleIterations = Number(options.sampleIterations) > 0
    ? Math.floor(Number(options.sampleIterations))
    : SAMPLE_ITERATIONS;

  const $ = (id) => root.querySelector(`#${id}`);
  const els = {
    scaleX: $('ga-scale-x'),
    scaleY: $('ga-scale-y'),
    count: $('ga-count'),
    scaleXValue: $('ga-scale-x-value'),
    scaleYValue: $('ga-scale-y-value'),
    countValue: $('ga-count-value'),
    btnOpen: $('ga-btn-open'),
    btnExpand: $('ga-btn-expand'),
    btnRedraw: $('ga-btn-redraw'),
    btnAcceptance: $('ga-btn-acceptance'),
    btnLegacy: $('ga-btn-legacy'),
    phase: $('ga-phase'),
    progressBar: $('ga-progress-bar'),
    progressText: $('ga-progress-text'),
    statDrawn: $('ga-stat-drawn'),
    statWork: $('ga-stat-work'),
    statChunks: $('ga-stat-chunks'),
    statLong: $('ga-stat-long'),
    statLongMax: $('ga-stat-long-max'),
    acceptance: $('ga-acceptance'),
    log: $('ga-log'),
    layerBadge: $('ga-layer-badge'),
    boardMeta: $('ga-board-meta'),
    board: $('ga-board'),
    markLayer: null,
  };

  const state = {
    count: 24,
    scaleX: Number(els.scaleX.value),
    scaleY: Number(els.scaleY.value),
    originX: DEFAULT_VIEW.originX,
    originY: DEFAULT_VIEW.originY,
    layerOpen: false,
  };

  let runToken = 0;
  let lastPlans = null;
  let lastResult = null;
  let debounceTimer = null;

  const monitor = new LongTaskMonitor(window);
  monitor.onEntries = () => updateLongBadge();
  monitor.start();

  // ---------- 日志与状态 ----------
  function log(message) {
    const li = document.createElement('li');
    const time = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    li.textContent = `[${time}] ${message}`;
    els.log.prepend(li);
    while (els.log.children.length > 60) els.log.removeChild(els.log.lastChild);
  }

  function setPhase(text, kind = '') {
    els.phase.textContent = text;
    els.phase.className = `ga-phase${kind ? ` ga-phase-${kind}` : ''}`;
  }

  function setProgress(done, total) {
    const pct = total > 0 ? Math.min(100, (done / total) * 100) : 0;
    els.progressBar.style.width = `${pct.toFixed(1)}%`;
    els.progressText.textContent = `正在绘制 ${done} / ${total}`;
  }

  function updateLongBadge() {
    const longTasks = monitor.longTasksAtLeast(50);
    els.statLong.textContent = String(longTasks.length);
    els.statLong.className = longTasks.length > 0 ? 'ga-long-bad' : 'ga-long-ok';
    els.statLongMax.textContent = monitor.entries.length
      ? `${monitor.maxDurationMs.toFixed(1)} ms（共记录 ${monitor.entries.length} 个长任务）`
      : '暂无';
  }

  // ---------- SVG 静态骨架 ----------
  function buildBoard() {
    const svg = els.board;
    const defs = svgEl('defs');
    const pattern = svgEl('pattern', {
      id: 'ga-grid-pattern', width: 40, height: 40, patternUnits: 'userSpaceOnUse',
    });
    pattern.appendChild(svgEl('path', {
      d: 'M 40 0 L 0 0 0 40', fill: 'none', class: 'ga-grid-line',
    }));
    defs.appendChild(pattern);
    svg.appendChild(defs);

    svg.appendChild(svgEl('rect', { x: 0, y: 0, width: BOARD_W, height: BOARD_H, rx: 12, class: 'ga-paper' }));
    svg.appendChild(svgEl('rect', {
      x: 0, y: 0, width: BOARD_W, height: BOARD_H, rx: 12, fill: 'url(#ga-grid-pattern)', class: 'ga-grid-fill',
    }));

    const dimLayer = svgEl('g', { id: 'ga-dim-layer', class: 'ga-dim-layer' });
    svg.appendChild(dimLayer);

    const pathGroup = svgEl('g', { id: 'ga-path-group' });
    const pathLine = svgEl('path', { id: 'ga-path-line', class: 'ga-path-line', d: '' });
    pathGroup.appendChild(pathLine);
    const originVertex = svgEl('circle', { id: 'ga-origin-vertex', r: 4.5, class: 'ga-vertex' });
    const cornerVertex = svgEl('rect', { id: 'ga-corner-vertex', width: 9, height: 9, class: 'ga-vertex-corner' });
    const endVertex = svgEl('circle', { id: 'ga-end-vertex', r: 4.5, class: 'ga-vertex' });
    pathGroup.appendChild(originVertex);
    pathGroup.appendChild(cornerVertex);
    pathGroup.appendChild(endVertex);

    const labelOrigin = svgEl('text', { id: 'ga-label-origin', class: 'ga-node-label', 'text-anchor': 'end' });
    labelOrigin.textContent = '原点 O (0, 0)';
    const labelCorner = svgEl('text', { id: 'ga-label-corner', class: 'ga-node-label', 'text-anchor': 'start' });
    labelCorner.textContent = '拐角 C (32, 0)';
    const labelEnd = svgEl('text', { id: 'ga-label-end', class: 'ga-node-label', 'text-anchor': 'middle' });
    labelEnd.textContent = '终点 E (32, 32)';
    pathGroup.appendChild(labelOrigin);
    pathGroup.appendChild(labelCorner);
    pathGroup.appendChild(labelEnd);
    svg.appendChild(pathGroup);

    const markLayer = svgEl('g', { id: 'ga-mark-layer', class: 'ga-mark-layer' });
    svg.appendChild(markLayer);
    els.markLayer = markLayer;

    return { dimLayer, pathLine, originVertex, cornerVertex, endVertex, labelOrigin, labelCorner, labelEnd };
  }

  const board = buildBoard();

  // 尺寸标注元素（每次 updateBoardGeometry 复用）
  const dimH = {
    ext1: svgEl('line', { class: 'ga-dim-ext' }),
    ext2: svgEl('line', { class: 'ga-dim-ext' }),
    line: svgEl('line', { class: 'ga-dim-line' }),
    tick1: svgEl('line', { class: 'ga-dim-tick' }),
    tick2: svgEl('line', { class: 'ga-dim-tick' }),
    label: svgEl('text', { class: 'ga-dim-label', 'text-anchor': 'middle' }),
  };
  dimH.label.textContent = '水平 32 单位';
  const dimV = {
    ext1: svgEl('line', { class: 'ga-dim-ext' }),
    ext2: svgEl('line', { class: 'ga-dim-ext' }),
    line: svgEl('line', { class: 'ga-dim-line' }),
    tick1: svgEl('line', { class: 'ga-dim-tick' }),
    tick2: svgEl('line', { class: 'ga-dim-tick' }),
    label: svgEl('text', { class: 'ga-dim-label', 'text-anchor': 'middle', 'dominant-baseline': 'middle' }),
  };
  dimV.label.textContent = '竖直 32 单位';
  [dimH.ext1, dimH.ext2, dimH.line, dimH.tick1, dimH.tick2, dimH.label,
    dimV.ext1, dimV.ext2, dimV.line, dimV.tick1, dimV.tick2, dimV.label]
    .forEach((node) => board.dimLayer.appendChild(node));

  function setLine(line, x1, y1, x2, y2) {
    line.setAttribute('x1', x1.toFixed(3));
    line.setAttribute('y1', y1.toFixed(3));
    line.setAttribute('x2', x2.toFixed(3));
    line.setAttribute('y2', y2.toFixed(3));
  }

  /** 按当前倍率重绘路径、顶点、标注与元信息（不触碰标记层）。 */
  function updateBoardGeometry() {
    const view = { originX: state.originX, originY: state.originY, scaleX: state.scaleX, scaleY: state.scaleY };
    const path = planMarks(state.count, view).path;
    const { originX: ox, originY: oy, horizontalLength: Lh, verticalLength: Lv, totalLength: L } = path;
    const cx = ox + Lh;   // 拐角屏幕 x
    const ey = oy + Lv;   // 终点屏幕 y

    board.pathLine.setAttribute('d', `M ${ox} ${oy} L ${cx} ${oy} L ${cx} ${ey}`);

    board.originVertex.setAttribute('cx', ox);
    board.originVertex.setAttribute('cy', oy);
    board.cornerVertex.setAttribute('x', cx - 4.5);
    board.cornerVertex.setAttribute('y', oy - 4.5);
    board.endVertex.setAttribute('cx', cx);
    board.endVertex.setAttribute('cy', ey);

    board.labelOrigin.setAttribute('x', ox - 12);
    board.labelOrigin.setAttribute('y', oy - 12);
    board.labelCorner.setAttribute('x', cx + 12);
    board.labelCorner.setAttribute('y', oy - 12);
    board.labelEnd.setAttribute('x', cx);
    board.labelEnd.setAttribute('y', ey + 24);

    // 水平尺寸标注（路径上方 30px）
    const yH = oy - 30;
    setLine(dimH.ext1, ox, oy - 8, ox, yH - 4);
    setLine(dimH.ext2, cx, oy - 8, cx, yH - 4);
    setLine(dimH.line, ox, yH, cx, yH);
    setLine(dimH.tick1, ox - 4, yH - 4, ox + 4, yH + 4);
    setLine(dimH.tick2, cx - 4, yH - 4, cx + 4, yH + 4);
    dimH.label.setAttribute('x', (ox + cx) / 2);
    dimH.label.setAttribute('y', yH - 8);
    dimH.label.textContent = `水平 ${PATH_UNITS.horizontal} 单位 · ×${state.scaleX.toFixed(1)} = ${Lh.toFixed(1)}px`;

    // 竖直尺寸标注（路径右侧 34px）
    const xV = cx + 34;
    setLine(dimV.ext1, cx + 8, oy, xV + 4, oy);
    setLine(dimV.ext2, cx + 8, ey, xV + 4, ey);
    setLine(dimV.line, xV, oy, xV, ey);
    setLine(dimV.tick1, xV - 4, oy - 4, xV + 4, oy + 4);
    setLine(dimV.tick2, xV - 4, ey - 4, xV + 4, ey + 4);
    const midY = (oy + ey) / 2;
    dimV.label.setAttribute('transform', `translate(${xV + 18} ${midY}) rotate(-90)`);
    dimV.label.setAttribute('x', 0);
    dimV.label.setAttribute('y', 0);
    dimV.label.textContent = `竖直 ${PATH_UNITS.vertical} 单位 · ×${state.scaleY.toFixed(1)} = ${Lv.toFixed(1)}px`;

    const step = L / (state.count - 1);
    els.boardMeta.textContent =
      `视图：原点 CSS (${ox}, ${oy})；scaleX=${state.scaleX.toFixed(1)}（水平段 ${Lh.toFixed(1)}px），` +
      `scaleY=${state.scaleY.toFixed(1)}（竖直段 ${Lv.toFixed(1)}px）；屏幕路径总长 ${L.toFixed(2)}px；` +
      `N=${state.count} 时相邻标记弧长间距 ${step.toFixed(3)}px。`;
    return path;
  }

  // ---------- 标记节点 ----------
  function createMarkNode(plan, sample) {
    const g = svgEl('g', {
      class: `ga-mark${plan.atStart || plan.atEnd ? ' ga-mark-endpoint' : ''}${plan.atCorner ? ' ga-mark-corner' : ''}`,
      'data-index': plan.index,
      'data-arc': plan.arc.toFixed(6),
      'data-checksum': String(sample.checksum),
      transform: `translate(${plan.x} ${plan.y}) rotate(${plan.tickAngleDeg})`,
    });
    const title = svgEl('title');
    title.textContent = `标记 #${plan.index + 1}/${state.count} · 屏幕弧距 ${plan.arc.toFixed(2)}px · 采样 ${sample.sampleCount} 次`;
    g.appendChild(title);

    g.appendChild(svgEl('line', { class: 'ga-mark-tick', x1: 0, y1: -7, x2: 0, y2: 7 }));
    if (plan.atCorner) {
      g.appendChild(svgEl('rect', {
        class: 'ga-corner-diamond', x: -5.5, y: -5.5, width: 11, height: 11,
        transform: 'rotate(45)',
      }));
    }
    g.appendChild(svgEl('circle', {
      class: 'ga-mark-dot', r: plan.atStart || plan.atEnd ? 5 : 3.6,
    }));
    return g;
  }

  // ---------- 渲染主流程 ----------
  function currentView() {
    return { originX: state.originX, originY: state.originY, scaleX: state.scaleX, scaleY: state.scaleY };
  }

  async function renderMarks(count, mode = 'chunked') {
    const n = clampCount(count);
    state.count = n;
    els.count.value = String(n);
    els.countValue.textContent = String(n);
    state.layerOpen = true;
    els.layerBadge.textContent = `标距层：已打开（${n} 个标记）`;
    els.layerBadge.classList.add('is-on');
    els.markLayer.classList.add('is-visible');

    const token = ++runToken;
    const startedAt = (globalThis.performance?.now ? performance.now() : Date.now());
    setPhase(mode === 'sync' ? '旧版同步绘制中（全部采样在一个任务）…' : `分块绘制中（目标 ${n} 个标记）…`,
      mode === 'sync' ? 'warn' : 'run');
    setProgress(0, n);
    els.markLayer.replaceChildren();

    const { path, marks } = planMarks(n, currentView());
    lastPlans = marks;
    updateBoardGeometry(); // 倍率不变时也刷新 meta 中的间距

    const appendMarkNode = (plan, sample) => {
      els.markLayer.appendChild(createMarkNode(plan, sample));
    };
    const reportProgress = (done) => {
      if (done % 4 === 0 || done === n) setProgress(done, n);
    };

    let chunkStats = [];
    if (mode === 'sync') {
      // 旧版故障路径：所有标记的采样与挂载在同一个主线程任务内一次性完成。
      const appendSync = (i) => {
        const sample = sampleMarkGeometry(marks[i], path, sampleIterations); // 既有 ~4ms/标记 同步采样
        appendMarkNode(marks[i], sample);
        reportProgress(i + 1);
      };
      const r = processSynchronously(n, appendSync);
      chunkStats = [{ index: 0, items: n, durationMs: r.durationMs }];
    } else {
      // 修复路径：两级协作分块。
      //  - 标记内：高密度采样按 SAMPLE_BATCH 切成小批次；
      //  - 任务级：每个主线程任务的连续工作受 BUDGET_MS 约束，
      //    无论在批次边界还是标记边界，超预算即让出主线程（MessageChannel/
      //    scheduler.yield/setTimeout），下一块在新任务中继续。
      const now = defaultNow();
      const yieldTo = createYield();
      let taskStart = now();
      let marksInTask = 0;
      let chunkIndex = 0;

      const recordChunk = (partial) => {
        const end = now();
        const stat = {
          index: (chunkIndex += 1),
          items: marksInTask,
          durationMs: end - taskStart,
          startMs: taskStart,
          endMs: end,
          partial: Boolean(partial),
        };
        chunkStats.push(stat);
        log(`让出主线程：任务块 #${stat.index} 完成 ${marksInTask} 个标记${partial ? '（标记采样分批中）' : ''}，块内连续工作 ${stat.durationMs.toFixed(1)}ms`);
        marksInTask = 0;
      };

      for (let i = 0; i < n; i += 1) {
        if (token !== runToken) {
          log(`旧绘制被新请求接替，中止于 ${i}/${n}`);
          return { cancelled: true, processed: i };
        }
        const plan = marks[i];
        const sampler = createMarkSampler(plan, path, sampleIterations);

        // 第一级：单个标记的采样分批执行
        while (!sampler.done) {
          sampler.runBatch(SAMPLE_BATCH);
          if (token !== runToken) return { cancelled: true, processed: i };
          if (now() - taskStart >= BUDGET_MS && !sampler.done) {
            recordChunk(true);
            await yieldTo();
            taskStart = now();
          }
        }

        // 采样完成后挂载该标记的 SVG 节点（DOM 操作很轻）
        appendMarkNode(plan, sampler.finish());
        marksInTask += 1;
        reportProgress(i + 1);

        // 第二级：标记边界的任务预算检查
        if (now() - taskStart >= BUDGET_MS && i < n - 1) {
          recordChunk(false);
          await yieldTo();
          taskStart = now();
        }
      }

      // 最后一个任务块
      chunkStats.push({
        index: chunkIndex + 1,
        items: marksInTask,
        durationMs: now() - taskStart,
        startMs: taskStart,
        endMs: now(),
        partial: false,
      });
    }

    if (token !== runToken) return { cancelled: true };

    const workMs = chunkStats.reduce((sum, c) => sum + c.durationMs, 0);
    const wallMs = (globalThis.performance?.now ? performance.now() : Date.now()) - startedAt;
    const maxChunkMs = chunkStats.reduce((m, c) => Math.max(m, c.durationMs), 0);
    lastResult = { mode, count: n, workMs, wallMs, chunkStats, maxChunkMs };

    setProgress(n, n);
    els.progressText.textContent = `绘制完成 ${n} / ${n}（${mode === 'sync' ? '旧版同步单任务' : `分 ${chunkStats.length} 个主线程任务块`}）`;
    setPhase(`绘制完成：${n} 个标记（${mode === 'sync' ? '旧版同步单任务' : `协作分块 ${chunkStats.length} 块`}）`, 'ok');
    els.statDrawn.textContent = `${n} / ${n}`;
    els.statWork.textContent = `${workMs.toFixed(1)} ms`;
    els.statChunks.textContent = `${chunkStats.length} 块 / 最大 ${maxChunkMs.toFixed(1)} ms`;
    log(`完成 ${n} 个标记 [${mode}]：采样+挂载合计 ${workMs.toFixed(1)}ms，墙钟 ${wallMs.toFixed(0)}ms，最大任务块 ${maxChunkMs.toFixed(1)}ms`);
    updateLongBadge();
    return lastResult;
  }

  function scheduleRerender() {
    if (!state.layerOpen) return;
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      renderMarks(state.count, 'chunked');
    }, 140);
  }

  // ---------- 验收场景 ----------
  async function runAcceptanceScenario() {
    els.acceptance.hidden = false;
    els.acceptance.className = 'ga-acceptance is-running';
    els.acceptance.textContent = '验收场景进行中：重新采集长任务，执行 打开 24 → 展开 37 …';
    // 静置一个宏任务周期，让此前交互/启动阶段的 LongTask 条目送达，再清空基线，
    // 保证本次计数窗口严格覆盖 24→37 序列。
    await new Promise((resolve) => setTimeout(resolve, 150));
    monitor.clear();
    updateLongBadge();
    log('验收场景开始：清空长任务记录，openLayer(24) → setCount(37)');

    const r24 = await renderMarks(24, 'chunked');
    // 显式宏任务边界：确保 24 阶段末块与 37 阶段首块不会经 Promise 微任务链合并进同一任务，
    // 同时给 LongTaskObserver 留出条目送达时机。
    await new Promise((resolve) => setTimeout(resolve, 40));
    const r37 = await renderMarks(37, 'chunked');
    await monitor.waitForQuiet({ timeoutMs: 2000, quietMs: 250 });

    const longTasks = monitor.longTasksAtLeast(50);
    const ok = longTasks.length === 0 && r24 && r37;
    els.acceptance.className = `ga-acceptance ${ok ? 'is-pass' : 'is-fail'}`;
    els.acceptance.textContent = ok
      ? `✅ 验收通过：首次展开 24 → 37 全过程，浏览器记录的 ≥50ms 长任务为 0 个；` +
        `37 标记分为 ${r37.chunkStats.length} 块，最大块 ${r37.maxChunkMs.toFixed(1)}ms，观测最长任务 ${monitor.maxDurationMs.toFixed(1)}ms。`
      : `❌ 验收失败：记录到 ${longTasks.length} 个 ≥50ms 长任务：` +
        longTasks.map((e) => `${e.duration.toFixed(1)}ms`).join('、');
    log(`验收场景结束：≥50ms 长任务 ${longTasks.length} 个，最长 ${monitor.maxDurationMs.toFixed(1)}ms`);
    return { ok, longTasks, entries: monitor.entries.slice(), result24: r24, result37: r37 };
  }

  // ---------- 事件绑定 ----------
  els.scaleX.addEventListener('input', () => {
    state.scaleX = Number(els.scaleX.value);
    els.scaleXValue.textContent = state.scaleX.toFixed(1);
    updateBoardGeometry();
    scheduleRerender();
  });
  els.scaleY.addEventListener('input', () => {
    state.scaleY = Number(els.scaleY.value);
    els.scaleYValue.textContent = state.scaleY.toFixed(1);
    updateBoardGeometry();
    scheduleRerender();
  });
  els.count.addEventListener('input', () => {
    els.countValue.textContent = String(els.count.value);
  });
  els.count.addEventListener('change', () => {
    renderMarks(Number(els.count.value), 'chunked');
  });
  els.btnOpen.addEventListener('click', () => renderMarks(24, 'chunked'));
  els.btnExpand.addEventListener('click', () => renderMarks(37, 'chunked'));
  els.btnRedraw.addEventListener('click', () => renderMarks(Number(els.count.value), 'chunked'));
  els.btnAcceptance.addEventListener('click', () => { runAcceptanceScenario().catch((err) => {
    els.acceptance.hidden = false;
    els.acceptance.className = 'ga-acceptance is-fail';
    els.acceptance.textContent = `验收场景异常：${err && err.message ? err.message : err}`;
  }); });
  els.btnLegacy.addEventListener('click', async () => {
    const n = Number(els.count.value);
    log(`诊断对照：旧版同步绘制 ${n} 个标记（全部采样在同一主线程任务）`);
    await renderMarks(n, 'sync');
    await monitor.settle(300);
    updateLongBadge();
  });

  // 初始图纸几何
  updateBoardGeometry();
  updateLongBadge();
  log('应用已挂载：图纸已就绪，点击“打开标距层（24）”或等待自动演示。');

  const api = {
    root,
    svg: els.board,
    markLayer: els.markLayer,
    state,
    monitor,
    ready: Promise.resolve(),
    openLayer: (n = 24) => renderMarks(n, 'chunked'),
    setCount: (n) => renderMarks(n, 'chunked'),
    expandTo37: () => renderMarks(37, 'chunked'),
    runLegacySync: (n = 24) => renderMarks(n, 'sync'),
    runAcceptanceScenario,
    setScales: async (scales = {}) => {
      if (Number.isFinite(Number(scales.scaleX))) {
        state.scaleX = Number(scales.scaleX);
        els.scaleX.value = String(state.scaleX);
        els.scaleXValue.textContent = state.scaleX.toFixed(1);
      }
      if (Number.isFinite(Number(scales.scaleY))) {
        state.scaleY = Number(scales.scaleY);
        els.scaleY.value = String(state.scaleY);
        els.scaleYValue.textContent = state.scaleY.toFixed(1);
      }
      updateBoardGeometry();
      return renderMarks(state.count, 'chunked');
    },
    getPlans: () => lastPlans,
    getMarkNodes: () => Array.from(els.markLayer.querySelectorAll('.ga-mark')),
    getDotElements: () => Array.from(els.markLayer.querySelectorAll('.ga-mark-dot')),
    getLastResult: () => lastResult,
    log,
  };

  // 供浏览器测试与外部驱动使用的稳定全局入口
  window.GaugeApp = api;

  if (options.autoOpen !== false) {
    // 入口页加载后自动按修复后的分块方式打开 24 个标记，便于直接核验。
    setTimeout(() => { renderMarks(24, 'chunked').catch((err) => log(`自动打开失败：${err.message}`)); }, 60);
  }

  return api;
}
