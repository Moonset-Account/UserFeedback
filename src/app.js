// 前端应用装配：构建“八纹理条带 + 双窗预览 + 逐步颜色核验台”的全部 DOM 与交互。
// 所有审计数字都来自 replay 引擎对真实预览 Canvas 的 getImageData 解码。

import {
  TEXTURE_COUNT,
  TEXTURE_SIZE,
  TEXTURE_AREA,
  PEAK_LIMIT_AREA,
  PEAK_LIMIT_TEXTURES,
  PREVIEW_WIDTH,
  PREVIEW_HEIGHT,
} from './config.js';
import { FAMILIES, FAMILY_LABELS } from './palette.js';
import { createTextureCanvases } from './textures.js';
import { PreviewRenderer } from './renderer.js';
import { auditStep } from './replay.js';
import { runAllScenarios, SCENARIO_DEFS } from './scenarios.js';
import { windowSlots, mod } from './geometry.js';

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') node.className = v;
    else if (k === 'dataset' && v && typeof v === 'object') Object.assign(node.dataset, v);
    else if (k === 'text') node.textContent = v;
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
    else if (k === 'html') node.innerHTML = v;
    else node.setAttribute(k, v);
  }
  for (const child of [].concat(children)) {
    if (child == null) continue;
    node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return node;
}

function fmtTexture(t) {
  return `${t.toFixed(3)} 张（${Math.round(t * TEXTURE_AREA).toLocaleString('en-US')} px²）`;
}

export function createApp(root, options = {}) {
  if (!root) throw new Error('createApp requires a root element');
  const doc = globalThis.document;
  root.innerHTML = '';

  // ---------- 数据与真实渲染器 ----------
  const textureCanvases = createTextureCanvases({ document: doc });
  const previewCanvas = el('canvas', {
    id: 'preview-canvas',
    width: String(PREVIEW_WIDTH),
    height: String(PREVIEW_HEIGHT),
    'aria-label': '产品说明图双纹理预览窗口（后备 256×128）',
  });
  const renderer = new PreviewRenderer(previewCanvas, textureCanvases);
  renderer.renderRest(0);

  const state = {
    pos: 0, // 当前静止窗口起点（循环槽位）
    mode: 'correct', // correct | legacy
    selectedScenario: SCENARIO_DEFS[0].id,
    sessionPeakStepArea: 0,
    sessionPeakFrameArea: 0,
    sessionLegacyHold: new Array(TEXTURE_COUNT).fill(0),
    manualStepCount: 0,
    playbackToken: 0,
    playing: false,
  };

  // 真实颜色帧源：审计与手动单步都走预览画布的实际像素。
  const frameRenderer = (from, dir, p) => renderer.renderStepFrame(from, dir, p);

  // ---------- 静态结构 ----------
  const badge = el('div', { id: 'verdict-badge', class: 'badge badge-pending', text: '正在按实际颜色核验…' });
  const metricPeakStep = el('div', { class: 'metric-value', id: 'metric-peak-step', text: '—' });
  const metricFramePeak = el('div', { class: 'metric-value', id: 'metric-frame-peak', text: '—' });
  const metricLegacy = el('div', { class: 'metric-value', id: 'metric-legacy', text: '—' });
  const metricPerf = el('div', { class: 'metric-value', id: 'metric-perf', text: '—' });

  const windowChips = el('div', { class: 'window-chips', id: 'window-chips' });
  const stepDetail = el('pre', { class: 'step-detail', id: 'step-detail', text: '点击“上一步 / 下一步”或选择回放场景后，这里显示该步每帧的实际颜色解码明细。' });
  const sessionMetrics = el('div', { class: 'session-metrics', id: 'session-metrics' });
  const scenarioList = el('div', { class: 'scenario-list', id: 'scenario-list' });
  const stepTableWrap = el('div', { class: 'table-wrap', id: 'step-table-wrap' });
  const playLabel = el('div', { class: 'play-label', id: 'play-label', text: '' });

  const thumbStrip = el('div', { class: 'thumb-strip', id: 'thumb-strip' });
  textureCanvases.forEach((canvas, id) => {
    const item = el('div', { class: 'thumb-item', dataset: { textureId: String(id) } });
    const thumb = el('canvas', { width: String(TEXTURE_SIZE), height: String(TEXTURE_SIZE), class: 'thumb-canvas' });
    const tctx = thumb.getContext('2d');
    tctx.imageSmoothingEnabled = false;
    tctx.drawImage(canvas, 0, 0);
    const caption = el('div', { class: 'thumb-caption', text: `#${id} ${FAMILY_LABELS[id]}` });
    item.appendChild(thumb);
    item.appendChild(caption);
    thumbStrip.appendChild(item);
  });

  const modeToggle = el('div', { class: 'mode-toggle', role: 'group', 'aria-label': '解码口径' });
  const modeCorrectBtn = el('button', {
    class: 'mode-btn mode-btn-active',
    type: 'button',
    text: '正确口径：逐步作用域（上限 3 张）',
    onclick: () => setMode('correct'),
  });
  const modeLegacyBtn = el('button', {
    class: 'mode-btn',
    type: 'button',
    text: '缺陷对照：跨步骤累计（题面 bug）',
    onclick: () => setMode('legacy'),
  });
  modeToggle.appendChild(modeCorrectBtn);
  modeToggle.appendChild(modeLegacyBtn);

  const prevBtn = el('button', { class: 'btn btn-nav', type: 'button', id: 'btn-prev', text: '⟵ 回退一步', onclick: () => stepManual(-1) });
  const nextBtn = el('button', { class: 'btn btn-nav btn-primary', type: 'button', id: 'btn-next', text: '下一步 ⟶', onclick: () => stepManual(1) });
  const rerunBtn = el('button', { class: 'btn', type: 'button', id: 'btn-rerun', text: '重新运行全部核验', onclick: () => runAllAudits() });

  const scenarioButtons = SCENARIO_DEFS.map((def) => {
    const b = el('button', {
      class: 'btn btn-scenario',
      type: 'button',
      dataset: { scenarioId: def.id },
      text: `${def.title}（${def.script.length} 步）`,
      onclick: () => runScenarioPlayback(def.id),
    });
    return b;
  });

  const header = el('header', { class: 'app-header' }, [
    el('div', { class: 'header-text' }, [
      el('h1', { text: '产品说明图 · 八纹理双窗预览与活动解码核验台' }),
      el('p', { class: 'subtitle', text: '八张 128×128 RGBA 合成纹理；预览窗每次只显示两张，移动时相邻窗口共享一张。所有面积数字均来自回放每一步对真实 Canvas 的实际颜色检查。' }),
    ]),
    badge,
  ]);

  const metricCards = el('section', { class: 'metric-grid', 'aria-label': '核验指标' }, [
    metricCard('峰值活动解码面积（逐步口径）', metricPeakStep, '题面硬上限 ≤ 3 张 = 49,152 px²'),
    metricCard('单帧实际颜色解码峰值', metricFramePeak, '单个预览帧后备仅 256×128 = 2 张'),
    metricCard('跨步累计解码（缺陷对照）', metricLegacy, '从不清理的累计图，32 步应复现到 8 张'),
    metricCard('45 步回放耗时（性能）', metricPerf, '预算 8000 ms，含 45×9 帧 getImageData 解码'),
  ]);

  const stageCard = el('section', { class: 'card stage-card' }, [
    el('div', { class: 'card-head' }, [
      el('h2', { text: '预览窗口（真实 Canvas，256×128 后备 / CSS 放大）' }),
      playLabel,
    ]),
    el('div', { class: 'stage' }, [previewCanvas]),
    windowChips,
    el('div', { class: 'nav-row' }, [prevBtn, nextBtn]),
    el('div', { class: 'scenario-row' }, scenarioButtons),
    el('div', { class: 'row-between' }, [modeToggle, rerunBtn]),
  ]);

  const auditCard = el('section', { class: 'card audit-card' }, [
    el('div', { class: 'card-head' }, [el('h2', { text: '逐场景核验结果（按实际颜色）' })]),
    scenarioList,
    el('h3', { class: 'section-title', text: '所选场景逐步明细' }),
    stepTableWrap,
    el('h3', { class: 'section-title', text: '手动单步颜色解码明细' }),
    sessionMetrics,
    stepDetail,
  ]);

  const stripCard = el('section', { class: 'card strip-card' }, [
    el('div', { class: 'card-head' }, [el('h2', { text: '产品说明图的八张合成纹理（循环条带）' })]),
    thumbStrip,
    el('p', { class: 'hint', text: '高亮边框表示当前静止窗口露出的两张；移动一步后窗口整体平移一个槽位，新旧窗口共享中间那张。' }),
  ]);

  const footer = el('footer', { class: 'app-footer' }, [
    el('span', { text: '全部输入为本地合成纹理，仅访问 localhost；无联网安装、无外部资源。' }),
    el('a', { href: 'tests/browser-tests.html', target: '_blank', rel: 'noopener', text: '打开浏览器自动化测试页 →' }),
    el('a', { href: 'README.md', target: '_blank', rel: 'noopener', text: '运行与核验说明 README' }),
  ]);

  root.appendChild(header);
  root.appendChild(metricCards);
  root.appendChild(el('main', { class: 'layout' }, [stageCard, auditCard]));
  root.appendChild(stripCard);
  root.appendChild(footer);

  // ---------- 渲染辅助 ----------
  function metricCard(title, valueNode, hint) {
    return el('div', { class: 'metric-card' }, [
      el('div', { class: 'metric-title', text: title }),
      valueNode,
      el('div', { class: 'metric-hint', text: hint }),
    ]);
  }

  function renderWindowChips() {
    const [a, b] = windowSlots(state.pos);
    windowChips.innerHTML = '';
    windowChips.appendChild(el('span', { class: 'chip chip-pos', text: `窗口起点 pos=${state.pos}` }));
    windowChips.appendChild(el('span', { class: 'chip chip-texture', id: 'chip-a', text: `纹理 #${a} ${FAMILY_LABELS[a]}` }));
    windowChips.appendChild(el('span', { class: 'chip chip-share', text: '↔ 相邻窗口共享一张' }));
    windowChips.appendChild(el('span', { class: 'chip chip-texture', id: 'chip-b', text: `纹理 #${b} ${FAMILY_LABELS[b]}` }));
    document.querySelectorAll('.thumb-item').forEach((item) => {
      const id = Number(item.dataset.textureId);
      item.classList.toggle('thumb-visible', id === a || id === b);
      item.classList.toggle('thumb-shared', false);
    });
  }

  function renderSessionMetrics() {
    const legacyArea = state.sessionLegacyHold.reduce((s, c) => s + c, 0);
    sessionMetrics.innerHTML = '';
    sessionMetrics.appendChild(el('div', { class: 'session-item' }, [
      el('span', { class: 'session-label', text: `已手动移动 ${state.manualStepCount} 步` }),
    ]));
    sessionMetrics.appendChild(el('div', { class: 'session-item' }, [
      el('span', { class: 'session-label', text: '会话逐步峰值' }),
      el('strong', { id: 'session-peak-step', text: `${(state.sessionPeakStepArea / TEXTURE_AREA).toFixed(3)} 张` }),
    ]));
    sessionMetrics.appendChild(el('div', { class: 'session-item' }, [
      el('span', { class: 'session-label', text: '会话累计（缺陷口径）' }),
      el('strong', { id: 'session-legacy', class: legacyArea > PEAK_LIMIT_AREA ? 'text-danger' : '', text: `${(legacyArea / TEXTURE_AREA).toFixed(3)} 张` }),
    ]));
  }

  function renderScenarioList(report) {
    scenarioList.innerHTML = '';
    report.scenarios.forEach((s) => {
      const row = el('button', {
        class: `scenario-row ${s.id === state.selectedScenario ? 'scenario-row-active' : ''} ${s.pass ? 'scenario-pass' : 'scenario-fail'}`,
        type: 'button',
        dataset: { scenarioId: s.id },
        onclick: () => {
          state.selectedScenario = s.id;
          renderScenarioList(report);
          renderStepTable(report);
        },
      }, [
        el('span', { class: 'scenario-status', text: s.pass ? 'PASS' : 'FAIL' }),
        el('span', { class: 'scenario-title', text: s.title }),
        el('span', { class: 'scenario-nums', text: `步峰值 ${s.peakStepTextures.toFixed(3)} 张｜累计对照 ${s.legacyCumulativeTextures.toFixed(3)} 张｜泄漏 ${s.leakTotal}` }),
      ]);
      scenarioList.appendChild(row);
    });
  }

  function renderStepTable(report) {
    const s = report.scenarios.find((x) => x.id === state.selectedScenario) || report.scenarios[0];
    stepTableWrap.innerHTML = '';
    const table = el('table', { class: 'step-table' });
    table.appendChild(el('thead', {}, [el('tr', {}, [
      el('th', { text: '步' }), el('th', { text: '动作' }), el('th', { text: '起点→终点' }),
      el('th', { text: '涉及纹理（退出/共享/进入）' }), el('th', { text: '单帧峰值(张)' }),
      el('th', { text: '步解码面积(张)' }), el('th', { text: '颜色泄漏 px' }),
    ])]));
    const tbody = el('tbody');
    s.steps.forEach((st) => {
      const dirText = st.action > 0 ? '下一步 +1' : '回退 −1';
      const ids = st.involvedIds.map((id) => `#${id}`).join(' / ');
      const tr = el('tr', { class: st.leakCount > 0 ? 'row-leak' : '' }, [
        el('td', { text: String(st.index + 1) }),
        el('td', { text: dirText }),
        el('td', { text: `${st.from} → ${st.endPos}` }),
        el('td', { class: 'td-ids', text: ids }),
        el('td', { text: st.peakFrameTextures.toFixed(3) }),
        el('td', { class: st.stepTextures > PEAK_LIMIT_TEXTURES + 0.01 ? 'text-danger' : 'text-ok', text: st.stepTextures.toFixed(3) }),
        el('td', { text: String(st.leakCount) }),
      ]);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    stepTableWrap.appendChild(table);
  }

  function renderVerdict(report) {
    const sum = report.summary;
    metricPeakStep.textContent = `${sum.maxPeakStepTextures.toFixed(3)} 张`;
    metricPeakStep.classList.toggle('metric-danger', sum.maxPeakStepTextures > PEAK_LIMIT_TEXTURES + 0.01);
    metricFramePeak.textContent = `${sum.maxPeakFrameTextures.toFixed(3)} 张`;
    metricLegacy.textContent = `${sum.maxLegacyCumulativeTextures.toFixed(3)} 张`;
    metricLegacy.classList.toggle('metric-danger', sum.maxLegacyCumulativeTextures >= 6);
    metricPerf.textContent = `${sum.perf45Ms} ms`;
    metricPerf.classList.toggle('metric-danger', !sum.perfPass);

    if (state.mode === 'correct') {
      if (sum.allPass && sum.legacyControlReproduced && sum.perfPass) {
        badge.className = 'badge badge-pass';
        badge.textContent = `PASS｜五个场景逐帧实际颜色核验全部通过：最大步峰值 ${sum.maxPeakStepTextures.toFixed(3)} 张 ≤ 3 张；回退/环绕/45 步均计入，几何外颜色证据在容差预算内。缺陷对照累计值 ${sum.maxLegacyCumulativeTextures.toFixed(3)} 张，已复现题面“32 步后达到八张”的旧 bug。`;
      } else {
        badge.className = 'badge badge-fail';
        badge.textContent = `FAIL｜allPass=${sum.allPass} legacyControl=${sum.legacyControlReproduced} perf=${sum.perfPass}`;
      }
    } else {
      const c = report.control;
      badge.className = 'badge badge-warn';
      badge.textContent = `缺陷对照模式（跨步骤累计、不清理）：32 步前进累计峰值 ${c.legacy32Textures.toFixed(3)} 张，45 步 ${c.legacy45Textures.toFixed(3)} 张 —— 复现题面所述“峰值活动解码面积达到八张”。切回正确口径即可看到每步重置、上限三张。`;
    }
    modeCorrectBtn.classList.toggle('mode-btn-active', state.mode === 'correct');
    modeLegacyBtn.classList.toggle('mode-btn-active', state.mode === 'legacy');
  }

  // ---------- 全量核验（加载即同步执行，结果写入 DOM 与全局变量） ----------
  // 同步执行：审计本身只是确定性 Canvas 绘制 + getImageData，耗时约数百毫秒；
  // 同步完成可保证静态抓取/headless dump 在页面加载后立刻读到完整报告。
  let report = null;
  function runAllAudits() {
    badge.className = 'badge badge-pending';
    badge.textContent = '正在对 32/45 步回放逐帧执行 getImageData 实际颜色核验…';
    try {
      report = runAllScenarios(frameRenderer);
      renderer.renderRest(state.pos); // 审计把画布停在最后采样帧，恢复当前静止窗
      renderScenarioList(report);
      renderStepTable(report);
      renderVerdict(report);
      renderWindowChips();
      renderSessionMetrics();
      const json = JSON.stringify(report);
      let tag = doc.getElementById('audit-report-json');
      if (!tag) {
        tag = doc.createElement('script');
        tag.id = 'audit-report-json';
        tag.type = 'application/json';
        doc.head.appendChild(tag);
      }
      tag.textContent = json;
      globalThis.__AUDIT_REPORT__ = report;
      globalThis.__PRODUCT_PREVIEW_AUDIT__ = report;
      return Promise.resolve(report);
    } catch (err) {
      badge.className = 'badge badge-fail';
      badge.textContent = `审计执行异常：${err && err.message ? err.message : err}`;
      globalThis.__AUDIT_ERROR__ = String(err && err.stack ? err.stack : err);
      return Promise.reject(err);
    }
  }

  // ---------- 手动单步 ----------
  function stepManual(dir, opts = {}) {
    const animate = opts.animate !== false;
    const from = state.pos;
    const step = auditStep(frameRenderer, from, dir); // 真实像素、逐采样帧
    state.manualStepCount += 1;
    state.sessionPeakStepArea = Math.max(state.sessionPeakStepArea, step.stepArea);
    state.sessionPeakFrameArea = Math.max(state.sessionPeakFrameArea, step.peakFrameArea);
    for (let id = 0; id < TEXTURE_COUNT; id += 1) {
      state.sessionLegacyHold[id] = Math.max(state.sessionLegacyHold[id], step.perTextureMax[id]);
    }
    state.pos = step.endPos;
    renderWindowChips();
    renderSessionMetrics();
    stepDetail.textContent = JSON.stringify({
      type: 'manual-step-color-decode',
      index: state.manualStepCount,
      from: step.from,
      dir: step.action ?? dir,
      endPos: step.endPos,
      involvedIds: step.involvedIds,
      stepAreaPx: step.stepArea,
      stepTextures: Number(step.stepTextures.toFixed(4)),
      limitTextures: PEAK_LIMIT_TEXTURES,
      peakFrameAreaPx: step.peakFrameArea,
      peakFrameTextures: Number(step.peakFrameTextures.toFixed(4)),
      leakPixels: step.leakCount,
      frames: step.frames.map((f) => ({ p: f.p, areaPx: f.area, otherPx: f.other, counts: f.counts, visibleIds: f.visibleIds })),
    }, null, 2);

    if (animate) {
      state.playbackToken += 1;
      const token = state.playbackToken;
      renderer.animateStep(from, dir, { duration: 220 }).then(() => {
        if (token === state.playbackToken) renderWindowChips();
      });
    }
    return step;
  }

  // ---------- 场景可视化回放（审计数字在加载时已由同一引擎算好） ----------
  async function runScenarioPlayback(id) {
    const def = SCENARIO_DEFS.find((d) => d.id === id);
    if (!def) return;
    state.selectedScenario = id;
    if (report) {
      renderScenarioList(report);
      renderStepTable(report);
    }
    state.playbackToken += 1;
    const token = state.playbackToken;
    state.playing = true;
    playLabel.textContent = `正在可视化播放：${def.title}`;
    // 可视化统一从 pos=0 的静止窗口开始，与审计起点一致。
    state.pos = 0;
    renderer.renderRest(0);
    renderWindowChips();
    for (let i = 0; i < def.script.length; i += 1) {
      if (token !== state.playbackToken) return;
      const dir = def.script[i] >= 0 ? 1 : -1;
      playLabel.textContent = `正在可视化播放：${def.title}（第 ${i + 1}/${def.script.length} 步）`;
      await renderer.animateStep(state.pos, dir, { duration: def.script.length >= 40 ? 90 : 150 });
      if (token !== state.playbackToken) return;
      state.pos = mod(state.pos + dir, TEXTURE_COUNT);
      renderWindowChips();
    }
    state.playing = false;
    playLabel.textContent = `播放完成：${def.title}（共 ${def.script.length} 步，核验见上表）`;
  }

  function setMode(mode) {
    state.mode = mode;
    if (report) renderVerdict(report);
  }

  // ---------- 启动 ----------
  renderWindowChips();
  renderSessionMetrics();
  const auditPromise = options.autoAudit === false ? Promise.resolve(null) : runAllAudits();

  const api = {
    root,
    renderer,
    textureCanvases,
    state,
    get report() {
      return report;
    },
    auditPromise,
    runAllAudits,
    stepManual,
    runScenarioPlayback,
    setMode,
    windowSlots,
    // 供自动化核验/控制台使用的稳定入口
    runReplayScenario(id, frameSource) {
      const def = SCENARIO_DEFS.find((d) => d.id === id);
      if (!def) throw new Error(`unknown scenario ${id}`);
      const fr = frameSource || frameRenderer;
      return runAllScenarios(fr).scenarios.find((s) => s.id === id);
    },
  };
  globalThis.__PRODUCT_PREVIEW_APP__ = api;
  return api;
}
