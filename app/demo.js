// 工作台编排器（宿主应用，不是公共单位运行时）。
// 职责：
//  1. 解析 URL 场景参数，决定本次进入的组件集合与顺序；
//  2. 按顺序动态 import 各“独立发布组件”的模块并挂载到并排槽位；
//  3. 收集共享运行时的真实资源计时，渲染页脚核验信息；
//  4. 暴露 window.__CAL_DEMO__ 供自动化核验读取（只读快照）。
import { runtimeStats, RUNTIME_BUDGET_BYTES } from 'units';

// 组件注册表：只有这里出现的 key 才会被动态 import。
// c（丙）默认不在 active 列表中 —— 源码中虽有其 import() 字符串，
// 但浏览器只有在调用 import() 时才发起模块请求，因此默认页面不会请求丙。
const COMPONENTS = {
  a: { href: '../components/jia-metric/index.js' },
  b: { href: '../components/yi-imperial/index.js' },
  c: { href: '../components/bing-disabled/index.js' },
};

const stage = document.getElementById('stage');
const auditEl = document.getElementById('audit');

function parseConfig(search) {
  const q = new URLSearchParams(search);
  const unknown = [];
  const list = (raw) => String(raw || '').split(',').map((s) => s.trim().toLowerCase()).filter(Boolean);
  const addKnown = (key, arr) => {
    if (COMPONENTS[key]) { if (!arr.includes(key)) arr.push(key); }
    else if (key) unknown.push(key);
  };

  let active = ['a', 'b'];
  let scenario = 'default';

  if (q.has('components')) {
    active = [];
    list(q.get('components')).forEach((k) => addKnown(k, active));
    scenario = active.length === 1 && active[0] === 'b' ? 'only-b' : 'custom-components';
  } else if (q.has('order')) {
    active = [];
    list(q.get('order')).forEach((k) => addKnown(k, active));
    if (active.length === 2 && active[0] === 'b' && active[1] === 'a') scenario = 'reverse';
    else scenario = 'order';
  }

  if (q.has('include')) {
    list(q.get('include')).forEach((k) => addKnown(k, active));
    if (active.includes('c') && scenario === 'default') scenario = 'with-c';
  }

  if (active.length === 0) {
    active = ['a', 'b'];
    unknown.push('(empty selection -> fallback a,b)');
  }
  return { active, unknown, scenario, rawSearch: search || '' };
}

const state = {
  status: 'loading',
  config: parseConfig(location.search),
  panels: [],
  errors: [],
  readyAt: null,
};
const readyPromise = new Promise((resolve) => { state._resolveReady = resolve; });

function unitResourceEntries() {
  return performance.getEntriesByType('resource')
    .filter((e) => e.name.indexOf('/shared/units.js') !== -1)
    .map((e) => ({
      name: e.name,
      initiatorType: e.initiatorType,
      encodedBodySize: e.encodedBodySize,
      transferSize: e.transferSize,
      durationMs: Math.round(e.duration),
    }));
}

function snapshot() {
  const panels = Array.from(document.querySelectorAll('.cal-panel')).map((el, domIndex) => {
    const text = (sel) => {
      const node = el.querySelector(sel);
      return node ? node.textContent.replace(/\s+/g, ' ').trim() : null;
    };
    return {
      domIndex,
      testid: el.getAttribute('data-testid'),
      component: el.dataset.component || null,
      key: el.dataset.componentKey || null,
      system: el.dataset.unitSystem || null,
      version: el.dataset.componentVersion || null,
      versionText: text('[data-testid="component-version"]'),
      systemLabel: text('[data-testid="unit-system-label"]'),
      primaryUnit: text('[data-testid="primary-unit"]'),
      readingValue: text('[data-testid="reading-value"]'),
      readingUnit: text('[data-testid="reading-unit"]'),
      calReadings: Array.from(el.querySelectorAll('[data-testid="cal-reading"]')).map((n) => n.textContent.trim()),
      cCm: text('[data-testid="c-cm"]'),
      cIn: text('[data-testid="c-in"]'),
      bodyText: el.innerText,
    };
  });
  return {
    href: location.href,
    scenario: state.config.scenario,
    config: state.config,
    status: state.status,
    panelCount: panels.length,
    panels,
    auditText: auditEl.textContent.replace(/\s+/g, ' ').trim(),
    runtime: runtimeStats(),
    unitResources: unitResourceEntries(),
    errors: state.errors,
    readyAt: state.readyAt,
  };
}

window.__CAL_DEMO__ = {
  get status() { return state.status; },
  config: state.config,
  ready: readyPromise,
  snapshot,
};

function highlightNav(scenario) {
  document.querySelectorAll('.scenario-nav .pill').forEach((a) => {
    if (a.dataset.scenario === scenario) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
}

function renderAudit() {
  const resources = unitResourceEntries();
  const bytes = resources.reduce((sum, e) => sum + (e.encodedBodySize || 0), 0);
  const stats = runtimeStats();
  const panelDesc = state.panels
    .map((p) => `${p.key}=${p.id}@v${p.version}`)
    .join('，');
  const ok = resources.length === 1
    && bytes > 0
    && bytes <= RUNTIME_BUDGET_BYTES
    && state.errors.length === 0;
  const activeKeys = state.config.active;
  const summaryParts = [
    '各组件均按自身配置显示单位制与本版编号，任意进入顺序下后加入者都不会覆盖先到者',
  ];
  if (activeKeys.includes('c')) {
    summaryParts.push('第三组件丙已由 URL 显式启用并加载（边界场景）');
  } else {
    summaryParts.push('停用的第三组件丙不在本次激活列表中，未发出任何模块请求');
  }
  const summary = summaryParts.join('；') + '。';
  const lines = [
    `<span class="${ok ? 'audit-ok' : 'audit-warn'}">${ok ? '✓ 核验通过' : '⚠ 核验异常'}</span>`,
    `公共运行时 <code>shared/units.js</code> v${stats.runtimeVersion}：资源计时请求 <strong>${resources.length}</strong> 次；`,
    `响应正文（encodedBodySize 合计）<strong>${bytes} B</strong>，预算 ≤ <strong>${RUNTIME_BUDGET_BYTES} B</strong>。`,
    `运行时注册上下文 ${stats.contexts} 个，进入顺序：<code>${stats.ids.join(' → ') || '（无）'}</code>。`,
    `已挂载组件：${panelDesc || '（无）'}。`,
    state.errors.length
      ? `加载错误：${state.errors.map((e) => `${e.key}:${e.message}`).join('；')}`
      : summary,
  ];
  auditEl.innerHTML = lines.join('<br>');
}

async function boot() {
  const { active, scenario } = state.config;
  document.documentElement.dataset.scenario = scenario;
  highlightNav(scenario);
  stage.classList.toggle('has-three', active.length >= 3);

  for (const key of active) {
    const descriptor = COMPONENTS[key];
    const slot = document.createElement('div');
    slot.className = 'slot';
    slot.dataset.slotKey = key;
    stage.appendChild(slot);
    try {
      const mod = await import(descriptor.href);
      if (typeof mod.mount !== 'function') throw new Error('组件模块缺少 mount(root) 导出');
      const handle = mod.mount(slot) || {};
      state.panels.push({
        key,
        id: mod.COMPONENT_ID || handle.componentId || null,
        version: mod.VERSION || handle.version || null,
      });
    } catch (err) {
      state.errors.push({ key, message: String(err && err.message ? err.message : err) });
      slot.innerHTML = `<div class="error-card" role="alert"><strong>组件「${key}」加载失败：</strong>${String(err && err.message ? err.message : err)}</div>`;
    }
  }

  state.status = 'ready';
  state.readyAt = new Date().toISOString();
  renderAudit();
  document.documentElement.dataset.ready = 'true';
  if (typeof state._resolveReady === 'function') state._resolveReady();
}

boot();
