/* ============================================================
 * 校样页应用逻辑（无依赖、无网络安装、无外部资源）
 *
 * 职责：
 *  1. 冷页面挂入 24–37 张编号校样（?n= 可固定边界值）；
 *  2. 基础样式由 index.html 中的 <link> 随冷页加载；
 *  3. 「标记」「警示」两组仅在用户/测试显式打开时才注入 <link>，
 *     存档组永远不加载、不预取；
 *  4. 优先级不依赖 <link> 插入/到达顺序：CSS 层顺序已在 base.css
 *     中按题面固定，本文件只负责挂载与读取实际计算色；
 *  5. 每次有组到达后，逐张读取 getComputedStyle 的真实字色与上边线色，
 *     记录快照并刷新页面自检面板。
 * ============================================================ */
(() => {
  'use strict';

  /** 合成颜色令牌：与 web/styles/*.css 中的色值一一对应。 */
  const GROUPS = Object.freeze({
    base: Object.freeze({
      label: '基础',
      href: 'styles/base.css',
      text: '#1e40af', // T_BASE  普通字色（最弱）
      edge: '#0d9488', // E_BASE  偶数强制上边线（反向序中最强）
    }),
    mark: Object.freeze({
      label: '标记',
      href: 'styles/mark.css',
      text: '#b45309', // T_MARK
      edge: '#7e22ce', // E_MARK
    }),
    warning: Object.freeze({
      label: '警示',
      href: 'styles/warning.css',
      text: '#dc2626', // T_WARNING 普通字色（最强）
      edge: '#15803d', // E_WARNING 强制上边线（反向序中最弱）
    }),
    archive: Object.freeze({
      label: '存档',
      href: 'styles/archive.css',
      text: '#6b7280',
      edge: '#9ca3af',
    }),
  });

  const MIN_COUNT = 24;
  const MAX_COUNT = 37;

  /** 题面约定的两组优先级（数组中靠前 = 优先级高）。 */
  const TEXT_PRIORITY = ['warning', 'mark', 'base'];
  const FORCED_EDGE_PRIORITY = ['base', 'mark', 'warning']; // 恰好相反

  const params = new URLSearchParams(window.location.search);
  const requested = Number.parseInt(params.get('n') || '', 10);
  const count =
    Number.isInteger(requested) && requested >= MIN_COUNT && requested <= MAX_COUNT
      ? requested
      : MIN_COUNT + Math.floor(Math.random() * (MAX_COUNT - MIN_COUNT + 1));

  const state = {
    count,
    /** 已加载（样式表 load 完成）的启用组；base 由冷页 <link> 提供。 */
    loaded: new Set(['base']),
    /** 实际完成加载的先后顺序（base 永远第一）。 */
    arrivalOrder: ['base'],
    /** 每到一组后的逐张实际色快照，供测试与核验面板使用。 */
    snapshots: [],
    mountMs: 0,
  };

  const listEl = document.getElementById('proof-list');
  const summaryEl = document.getElementById('verify-summary');
  const logEl = document.getElementById('event-log');
  const countSelect = document.getElementById('count-select');
  const openMarkBtn = document.getElementById('open-mark');
  const openWarningBtn = document.getElementById('open-warning');
  const openArchiveBtn = document.getElementById('open-archive');
  const resetBtn = document.getElementById('reset-page');
  const pills = document.getElementById('group-pills');

  /* ---------------- 颜色工具 ---------------- */

  function hexToRgb(hex) {
    const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
    if (!m) throw new Error('bad hex: ' + hex);
    const n = Number.parseInt(m[1], 16);
    return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
  }

  function rgbString(hex) {
    const { r, g, b } = hexToRgb(hex);
    return `rgb(${r}, ${g}, ${b})`;
  }

  function normalizeComputedColor(value) {
    // Chrome 返回 "rgb(r, g, b)"；个别环境可能返回 rgba，统一成 rgb 字符串。
    const m = /rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/i.exec(value || '');
    if (!m) return value;
    return `rgb(${Number(m[1])}, ${Number(m[2])}, ${Number(m[3])})`;
  }

  /* ---------------- 约定模型（测试会独立重算，这里只用于页面自检） ---------------- */

  function winningGroup(priority, loaded) {
    for (const id of priority) {
      if (loaded.has(id)) return id;
    }
    return 'base'; // base 冷页必然存在
  }

  /** 按当前已加载组，给出第 index 张（1-based）应当呈现的两色。 */
  function expectedRow(index, loaded) {
    const isEven = index % 2 === 0;
    const textGroup = winningGroup(TEXT_PRIORITY, loaded);
    const text = GROUPS[textGroup].text;
    let edge;
    let edgeSource;
    if (isEven) {
      const edgeGroup = winningGroup(FORCED_EDGE_PRIORITY, loaded); // 反向序
      edge = GROUPS[edgeGroup].edge;
      edgeSource = `forced:${edgeGroup}`;
    } else {
      // 奇数号没有强制边线，结构样式 border-top-color: currentColor，沿用本张字色。
      edge = text;
      edgeSource = 'currentColor';
    }
    return { index, even: isEven, text, edge, textGroup, edgeSource };
  }

  function expectedAll(loaded = state.loaded) {
    const rows = [];
    for (let i = 1; i <= state.count; i += 1) rows.push(expectedRow(i, loaded));
    return rows;
  }

  /* ---------------- 渲染校样卡片 ---------------- */

  const SAMPLE_BODIES = [
    '这是一张仅用于颜色核验的合成校样，正文不包含任何真实内容。',
    '校样的字色由当前最高优先级的已启用样式组决定。',
    '偶数编号样张带有基础组指定的强制上边线，其边线优先级与字色相反。',
    '奇数编号样张的上边线使用 currentColor，因此始终与本张字色同色。',
    '无论标记组与警示组以何种网络顺序抵达，层叠优先级都由 CSS 层顺序固定。',
  ];

  function renderCards() {
    const t0 = performance.now();
    const frag = document.createDocumentFragment();
    for (let i = 1; i <= state.count; i += 1) {
      const even = i % 2 === 0;
      const li = document.createElement('li');
      li.className = 'proof';
      li.dataset.index = String(i);
      li.dataset.parity = even ? 'even' : 'odd';
      li.dataset.forced = even ? 'true' : 'false';

      const meta = document.createElement('div');
      meta.className = 'proof__meta';
      const no = document.createElement('span');
      no.className = 'proof__no';
      no.textContent = `校样 #${String(i).padStart(2, '0')}`;
      const badge = document.createElement('span');
      badge.className = 'proof__badge';
      badge.textContent = even ? '偶数 · 强制上边线' : '奇数 · 边线沿用字色';
      meta.append(no, badge);

      const body = document.createElement('p');
      body.className = 'proof__body';
      body.textContent = `${SAMPLE_BODIES[(i - 1) % SAMPLE_BODIES.length]}（合成编号 ${i}）`;

      const readouts = document.createElement('div');
      readouts.className = 'proof__readouts';
      readouts.innerHTML =
        '<span class="color-chip" data-channel="text"><span class="swatch"></span>字色<code class="value">—</code></span>' +
        '<span class="color-chip" data-channel="edge"><span class="swatch"></span>边线<code class="value">—</code></span>';

      li.append(meta, body, readouts);
      frag.appendChild(li);
    }
    listEl.replaceChildren(frag);
    state.mountMs = performance.now() - t0;
  }

  /* ---------------- 逐张读取浏览器实际计算色 ---------------- */

  function readAll() {
    const cards = listEl.querySelectorAll('.proof');
    const rows = new Array(cards.length);
    for (let k = 0; k < cards.length; k += 1) {
      const el = cards[k];
      const cs = window.getComputedStyle(el);
      rows[k] = {
        index: Number(el.dataset.index),
        parity: el.dataset.parity,
        forced: el.dataset.forced === 'true',
        text: normalizeComputedColor(cs.color),
        edge: normalizeComputedColor(cs.borderTopColor),
        borderTopWidth: cs.borderTopWidth,
        borderTopStyle: cs.borderTopStyle,
      };
    }
    return rows;
  }

  function readAllTimed() {
    const t0 = performance.now();
    const rows = readAll();
    return { rows, readMs: performance.now() - t0 };
  }

  /* ---------------- 自检面板 / 事件日志 ---------------- */

  function logEvent(message) {
    const li = document.createElement('li');
    const t = new Date();
    const stamp = `${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')}:${String(
      t.getSeconds(),
    ).padStart(2, '0')}.${String(t.getMilliseconds()).padStart(3, '0')}`;
    li.textContent = `[${stamp}] ${message}`;
    logEl.prepend(li);
    while (logEl.children.length > 30) logEl.lastElementChild.remove();
  }

  function refreshReadouts(actualRows) {
    const expected = expectedAll();
    let pass = 0;
    let firstFailure = null;

    actualRows.forEach((actual, k) => {
      const exp = expected[k];
      const card = listEl.querySelector(`.proof[data-index="${actual.index}"]`);
      if (!card) return;
      const chips = card.querySelectorAll('.color-chip');
      const textChip = chips[0];
      const edgeChip = chips[1];

      textChip.querySelector('.value').textContent = actual.text;
      edgeChip.querySelector('.value').textContent = actual.edge;
      textChip.querySelector('.swatch').style.backgroundColor = actual.text;
      edgeChip.querySelector('.swatch').style.backgroundColor = actual.edge;

      const textOk = actual.text === rgbString(exp.text);
      const edgeOk = actual.edge === rgbString(exp.edge);
      if (textOk && edgeOk) pass += 1;
      else if (!firstFailure) {
        firstFailure = {
          index: actual.index,
          actualText: actual.text,
          expectedText: rgbString(exp.text),
          actualEdge: actual.edge,
          expectedEdge: rgbString(exp.edge),
        };
      }
    });

    const total = actualRows.length;
    summaryEl.classList.toggle('is-pass', pass === total);
    summaryEl.classList.toggle('is-fail', pass !== total);
    if (pass === total) {
      const orderText = state.arrivalOrder.join(' → ');
      summaryEl.textContent =
        `✓ 全部 ${total} 张校样的实际字色与上边线色均符合当前已启用组约定` +
        `（到达顺序：${orderText}）。挂载耗时 ${state.mountMs.toFixed(1)} ms。`;
    } else {
      summaryEl.textContent = `✗ ${pass}/${total} 张符合约定；首张不符：#${firstFailure.index} ` +
        `字色 实际${firstFailure.actualText}/期望${firstFailure.expectedText}；` +
        `边线 实际${firstFailure.actualEdge}/期望${firstFailure.expectedEdge}`;
    }
    return { pass, total, firstFailure };
  }

  const PILL_LABELS = {
    base: ['基础组 · 已随冷页加载', '基础组 · 加载中'],
    mark: ['标记组 · 已打开', '标记组 · 未打开'],
    warning: ['警示组 · 已打开', '警示组 · 未打开'],
    archive: ['存档组 · 未启用（不预取）', '存档组 · 未启用（不预取）'],
  };

  function updatePillsAndButtons() {
    pills.querySelectorAll('.pill[data-group]').forEach((pill) => {
      const id = pill.dataset.group;
      const on = state.loaded.has(id);
      pill.classList.toggle('is-on', on);
      // 药丸结构为 <span class="dot">…</span> + 末尾文本节点。
      pill.lastChild.textContent = PILL_LABELS[id][on ? 0 : 1];
    });
    openMarkBtn.disabled = state.loaded.has('mark');
    openWarningBtn.disabled = state.loaded.has('warning');
    openMarkBtn.textContent = state.loaded.has('mark') ? '标记组已打开 ✓' : '打开「标记」样式组';
    openWarningBtn.textContent = state.loaded.has('warning') ? '警示组已打开 ✓' : '打开「警示」样式组';
  }

  /* ---------------- 样式组动态挂载（核心入口） ---------------- */

  function loadStylesheet(id) {
    const group = GROUPS[id];
    if (!group) return Promise.reject(new Error(`未知样式组: ${id}`));
    const existing = document.querySelector(`link[data-group="${id}"]`);
    if (existing) return Promise.resolve();

    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.type = 'text/css';
    link.href = group.href;
    link.dataset.group = id;
    link.setAttribute('data-proof-style', id);

    return new Promise((resolve, reject) => {
      link.addEventListener('load', () => resolve(link), { once: true });
      link.addEventListener(
        'error',
        () => reject(new Error(`样式表加载失败: ${group.href}`)),
        { once: true },
      );
      // 挂到 head：插入顺序不决定优先级（层顺序已固定），但保持可观测。
      document.head.appendChild(link);
    });
  }

  async function openGroup(id) {
    if (id === 'archive') {
      throw new Error('存档组未启用：禁止加载 archive.css');
    }
    if (state.loaded.has(id)) {
      return state.snapshots[state.snapshots.length - 1] || null;
    }
    const group = GROUPS[id];
    logEvent(`请求打开「${group.label}」组，注入 ${group.href}`);
    await loadStylesheet(id);

    state.loaded.add(id);
    state.arrivalOrder.push(id);

    // 样式表 load 后强制一次样式计算并逐张读取，形成“每到一组”的快照。
    const { rows, readMs } = readAllTimed();
    const check = refreshReadouts(rows);
    updatePillsAndButtons();

    const snapshot = {
      // 基线快照固定 seq=0 且已先入列；推送前的 length 即本次到达的序号（1、2…）。
      seq: state.snapshots.length,
      arrived: id,
      arrivalOrder: [...state.arrivalOrder],
      loaded: [...state.loaded],
      readMs: Number(readMs.toFixed(3)),
      pass: check.pass,
      total: check.total,
      rows,
      at: performance.now(),
    };
    state.snapshots.push(snapshot);
    logEvent(
      `「${group.label}」组到达并完成逐张读取：${check.pass}/${check.total} 张符合约定` +
        `（读取 ${readMs.toFixed(2)} ms；到达序 ${state.arrivalOrder.join(' → ')}）`,
    );

    document.dispatchEvent(
      new CustomEvent('proof:group-loaded', { detail: { id, snapshot } }),
    );
    return snapshot;
  }

  /* ---------------- 冷页基础样式就绪 ---------------- */

  const baseLink = document.getElementById('base-stylesheet');
  const baseReady = new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (!settled) {
        settled = true;
        resolve();
      }
    };
    baseLink.addEventListener('load', finish, { once: true });
    baseLink.addEventListener('error', finish, { once: true });
    // defer 脚本执行时样式表可能已经加载完、load 事件已错过；
    // 轮询同域 sheet 的规则是否可用，作为可靠的就绪判据（带超时兜底）。
    const startedAt = Date.now();
    const pollSheet = () => {
      let rulesReady = false;
      try {
        rulesReady = Boolean(baseLink.sheet && baseLink.sheet.cssRules && baseLink.sheet.cssRules.length > 0);
      } catch {
        rulesReady = false;
      }
      if (rulesReady || Date.now() - startedAt > 5000) finish();
      else window.setTimeout(pollSheet, 16);
    };
    pollSheet();
  });

  /* ---------------- UI 绑定 ---------------- */

  openMarkBtn.addEventListener('click', () => {
    openGroup('mark').catch((err) => {
      logEvent('错误：' + err.message);
      summaryEl.classList.add('is-fail');
      summaryEl.textContent = '样式组打开失败：' + err.message;
    });
  });
  openWarningBtn.addEventListener('click', () => {
    openGroup('warning').catch((err) => {
      logEvent('错误：' + err.message);
      summaryEl.classList.add('is-fail');
      summaryEl.textContent = '样式组打开失败：' + err.message;
    });
  });
  openArchiveBtn.addEventListener('click', () => {
    // 按钮本身 disabled；这里再兜底，保证任何调用路径都不会加载存档。
    logEvent('存档组保持未启用，不执行任何加载。');
  });
  resetBtn.addEventListener('click', () => window.location.reload());
  countSelect.addEventListener('change', () => {
    const v = countSelect.value;
    window.location.search = v === '' ? '' : `?n=${encodeURIComponent(v)}`;
  });

  /* ---------------- 启动 ---------------- */

  renderCards();
  countSelect.value = params.get('n') || '';
  updatePillsAndButtons();
  logEvent(`冷页面挂入 ${state.count} 张校样（范围 24–37），基础样式随页加载。`);

  // 冷页基线快照（仅基础组）。
  baseReady.then(() => {
    const { rows, readMs } = readAllTimed();
    const check = refreshReadouts(rows);
    updatePillsAndButtons();
    state.snapshots.push({
      seq: 0,
      arrived: 'base',
      arrivalOrder: [...state.arrivalOrder],
      loaded: [...state.loaded],
      readMs: Number(readMs.toFixed(3)),
      pass: check.pass,
      total: check.total,
      rows,
      at: performance.now(),
    });
    logEvent(`基础组基线逐张读取完成：${check.pass}/${check.total} 张符合约定（读取 ${readMs.toFixed(2)} ms）。`);
    document.dispatchEvent(new CustomEvent('proof:ready', { detail: { count: state.count } }));
  });

  /* ---------------- 测试/核验钩子（只读为主） ---------------- */

  window.ProofLab = Object.freeze({
    version: '1.0.0',
    count: state.count,
    minCount: MIN_COUNT,
    maxCount: MAX_COUNT,
    palette: GROUPS,
    priorities: Object.freeze({ text: TEXT_PRIORITY, forcedEdge: FORCED_EDGE_PRIORITY }),
    get state() {
      return {
        count: state.count,
        loaded: [...state.loaded],
        arrivalOrder: [...state.arrivalOrder],
        mountMs: Number(state.mountMs.toFixed(3)),
        snapshotCount: state.snapshots.length,
      };
    },
    ready: baseReady,
    openGroup,
    readAll,
    readAllTimed,
    expectedRow,
    expectedAll,
    hexToRgb,
    rgbString,
    /** 返回当前页面中所有样式表 href（用于确认没有 archive / prefetch）。 */
    stylesheetHrefs: () =>
      Array.from(document.querySelectorAll('link[rel="stylesheet"]')).map((l) => l.getAttribute('href')),
    snapshotAt: (seq) => state.snapshots[seq] || null,
    snapshots: () => state.snapshots.map((s) => ({
      seq: s.seq,
      arrived: s.arrived,
      arrivalOrder: [...s.arrivalOrder],
      loaded: [...s.loaded],
      pass: s.pass,
      total: s.total,
      readMs: s.readMs,
      rows: s.rows,
    })),
  });
})();
