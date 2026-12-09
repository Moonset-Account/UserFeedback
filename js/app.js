/*!
 * 校样台 · 主台控制器
 *
 * 核心不变量（对应题面验收口径）：
 *  1) 每张子页只创建一个 <iframe>，卡片元素在整个会话中只创建一次；
 *     提页只修改卡片的 CSS `order`（以及 data-index / aria 位置），
 *     绝不 appendChild/remove 卡片、绝不改 iframe 的 src —— 所以不触发子文档导航。
 *  2) state.order 是可见优先次序的唯一事实源；applyOrder() 把它映射到 CSS order，
 *     getVisibleOrder() 再用真实几何位置反推可见顺序，供测试双向核对。
 *  3) 每份草稿属于固定 id 的子页：文本框在 iframe 内，草稿键 proofstation:draft:v1:<id>。
 *  4) 父台通过两条独立口径统计“首次载入后的额外子文档导航”：
 *     - 子页每次执行脚本发来的 proof:sub-ready（首个为基线，其后每个 +1）；
 *     - iframe 的 load 事件中 URL 属于 subpage.html 的次数（首次为基线，其后 +1）。
 *     两个口径在正常实现下应始终一致且为 0。
 */
(function () {
  'use strict';

  var Core = globalThis.ProofCore;
  if (!Core) {
    document.body.innerHTML = '<p style="padding:24px">proof-core.js 未能加载，请通过本地 HTTP 静态服务打开 index.html。</p>';
    return;
  }

  var board = document.getElementById('board');
  var countControl = document.getElementById('count-control');
  var resetOrderBtn = document.getElementById('reset-order');
  var loadStatusEl = document.getElementById('load-status');
  var navStatusEl = document.getElementById('nav-status');
  var orderReadoutEl = document.getElementById('order-readout');
  var panelMetaEl = document.getElementById('panel-meta');

  var state = {
    sessionId: 'station-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8),
    count: Core.DEFAULT_COUNT,
    order: [],          // 可见优先次序：id 数组，下标 0 为最前
    cards: new Map(),   // id -> card 运行时对象
    navEvents: [],      // 导航相关事件流水（最近 120 条）
    dragId: null,
    actionCount: 0
  };

  /* ---------------- 工具 ---------------- */

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function recordEvent(kind, id, detail) {
    state.navEvents.push({
      t: Math.round(performance.now()),
      kind: kind,
      id: id || null,
      detail: detail || null
    });
    if (state.navEvents.length > 120) state.navEvents.shift();
  }

  function parseCountFromUrl() {
    var raw = new URLSearchParams(location.search).get('count');
    if (raw === null || raw === '') return Core.DEFAULT_COUNT;
    return Core.clampCount(raw);
  }

  /* ---------------- 卡片（每张子页一个常驻 iframe） ---------------- */

  function cardTemplate(def) {
    var safeLabel = def.label;
    return (
      '<header class="card-bar">' +
        '<div class="card-heading">' +
          '<span class="card-index" data-role="index" aria-hidden="true">1</span>' +
          '<span class="card-title">' + safeLabel +
            ' <span class="card-sub">' + def.short + '</span></span>' +
        '</div>' +
        '<div class="card-actions" role="group" aria-label="' + safeLabel + ' 优先次序操作">' +
          '<button type="button" class="btn btn-primary" data-action="front" data-testid="move-front" ' +
            'title="把本页提到最前" aria-label="把' + safeLabel + '提到最前">提到最前</button>' +
          '<button type="button" class="btn btn-icon" data-action="prev" data-testid="move-prev" ' +
            'title="前移一位" aria-label="把' + safeLabel + '前移一位">‹</button>' +
          '<button type="button" class="btn btn-icon" data-action="next" data-testid="move-next" ' +
            'title="后移一位" aria-label="把' + safeLabel + '后移一位">›</button>' +
          '<button type="button" class="btn" data-action="back" data-testid="move-back" ' +
            'title="移到最后" aria-label="把' + safeLabel + '移到最后">移到最后</button>' +
          '<button type="button" class="btn" data-action="focus" data-testid="focus-card" ' +
            'title="在原位放大编辑" aria-pressed="false">放大编辑</button>' +
        '</div>' +
      '</header>' +
      '<div class="frame-viewport">' +
        '<iframe class="sub-frame" data-subpage-id="' + def.id + '" ' +
          'data-testid="subpage-frame" title="' + def.label + ' · ' + def.title + '（同源子文档）" ' +
          'loading="eager" referrerpolicy="no-referrer"></iframe>' +
      '</div>' +
      '<footer class="card-foot">' +
        '<span class="nav-meta" data-role="nav-meta" data-testid="nav-meta">子文档载入 0 次 · 额外导航 0</span>' +
        '<span class="drag-handle" data-drag-handle="true" draggable="true" ' +
          'title="按住拖动可调整次序（与按钮等价，只改可见顺序）" aria-hidden="true">⠿ 拖动排序</span>' +
      '</footer>'
    );
  }

  function createCard(id) {
    var def = Core.PAGE_BY_ID[id];
    var el = document.createElement('section');
    el.className = 'card';
    el.dataset.pageId = id;
    el.dataset.testid = 'proof-card';
    el.setAttribute('aria-label', def.label + ' 校样卡片');
    el.innerHTML = cardTemplate(def);

    var iframe = el.querySelector('iframe');

    var card = {
      id: id,
      def: def,
      el: el,
      iframe: iframe,
      ready: false,
      readyMessages: 0,   // 收到 proof:sub-ready 的次数（每个文档实例一次）
      subpageLoads: 0,    // load 事件中 URL 为 subpage.html 的次数
      loadEvents: 0,      // iframe 全部 load 事件（含 about:blank）
      extraNavs: 0,       // ready 口径：首次 ready 之后的新文档数
      extraLoads: 0,      // load 口径：首次 subpage load 之后的次数
      draftState: 'idle'
    };

    /* 先挂监听，再赋 src，保证首次载入也被完整计数。 */
    iframe.addEventListener('load', function () { onFrameLoad(card); });

    /* 注意：这里只在卡片创建时设置一次 src；排序流程永远不会再触碰它。 */
    iframe.src = 'subpage.html?id=' + encodeURIComponent(id);

    board.appendChild(el);
    state.cards.set(id, card);
    wireDragAndDrop(card);
    updateCardMeta(card);
    return card;
  }

  function removeCard(id) {
    var card = state.cards.get(id);
    if (!card) return;
    card.el.remove(); // 仅在“子页数 4↔7 调整”时发生；被移除的是整个卡片及其子文档
    state.cards.delete(id);
    recordEvent('card-removed', id);
  }

  /* ---------------- 导航计数（两条独立口径） ---------------- */

  function onFrameLoad(card) {
    card.loadEvents += 1;
    var href = '';
    try {
      href = card.iframe.contentWindow.location.href || '';
    } catch (e) {
      href = '(cross-origin)';
    }
    if (/subpage\.html(?:\?|#|$)/.test(href)) {
      card.subpageLoads += 1;
      if (card.subpageLoads > 1) {
        card.extraLoads += 1;
        recordEvent('frame-load-again', card.id, { href: href, count: card.subpageLoads });
      } else {
        recordEvent('frame-load-first', card.id, { href: href });
      }
    }
    updateCardMeta(card);
    renderStatus();
  }

  window.addEventListener('message', function (event) {
    var data = event.data;
    if (!data || typeof data !== 'object' || !data.type) return;

    if (data.type === 'proof:sub-ready') {
      var card = state.cards.get(data.id);
      if (!card || event.source !== card.iframe.contentWindow) return;
      card.readyMessages += 1;
      if (card.ready) {
        /* 同一卡片在首次 ready 之后又发来 ready = 子文档确实重新导航/重载过。 */
        card.extraNavs += 1;
        recordEvent('sub-ready-again', card.id, { nonce: data.nonce, navType: data.navType });
      } else {
        card.ready = true;
        recordEvent('sub-ready-first', card.id, { nonce: data.nonce, navType: data.navType });
      }
      updateCardMeta(card);
      renderStatus();
      return;
    }

    if (data.type === 'proof:draft-state') {
      var c = state.cards.get(data.id);
      if (!c) return;
      c.draftState = data.state;
      var el = c.el.querySelector('[data-role="draft-state"]');
      if (el) {
        if (data.state === 'editing') {
          el.textContent = '编辑中…（草稿防抖保存）';
          el.dataset.kind = 'editing';
        } else if (data.state === 'saved') {
          el.textContent = '草稿已保存在本子页';
          el.dataset.kind = 'ok';
        } else if (data.state === 'error') {
          el.textContent = '草稿保存异常';
          el.dataset.kind = 'bad';
        }
      }
    }
  });

  /* ---------------- 顺序应用（只改 CSS order，不移动 DOM 节点） ---------------- */

  function setButtonDisabled(card, action, disabled) {
    var btn = card.el.querySelector('button[data-action="' + action + '"]');
    if (btn) btn.disabled = !!disabled;
  }

  function applyOrder() {
    state.order.forEach(function (id, i) {
      var card = state.cards.get(id);
      if (!card) return;
      /* 关键操作：仅写入视觉排序属性；card 与其 iframe 在 DOM 中的位置保持不变。 */
      card.el.style.order = String(i);
      card.el.dataset.index = String(i + 1);
      card.el.setAttribute('aria-posinset', String(i + 1));
      card.el.setAttribute('aria-setsize', String(state.order.length));

      var indexBadge = card.el.querySelector('[data-role="index"]');
      if (indexBadge) indexBadge.textContent = String(i + 1);

      setButtonDisabled(card, 'front', i === 0);
      setButtonDisabled(card, 'prev', i === 0);
      setButtonDisabled(card, 'next', i === state.order.length - 1);
      setButtonDisabled(card, 'back', i === state.order.length - 1);
    });
    renderOrderReadout();
    renderStatus();
  }

  function move(id, action, extra) {
    if (!state.cards.has(id)) return state.order.slice();
    var next = Core.applyAction(state.order, id, action, extra);
    state.order = next;
    state.actionCount += 1;
    recordEvent('reorder', id, { action: action, extra: extra == null ? null : extra, order: next.slice() });
    applyOrder();
    return state.order.slice();
  }

  function toggleFocus(id) {
    var card = state.cards.get(id);
    if (!card) return;
    var willFocus = !card.el.classList.contains('is-focused');
    state.cards.forEach(function (c) {
      c.el.classList.remove('is-focused');
      var btn = c.el.querySelector('button[data-action="focus"]');
      if (btn) {
        btn.classList.remove('active');
        btn.setAttribute('aria-pressed', 'false');
        btn.textContent = '放大编辑';
      }
    });
    if (willFocus) {
      card.el.classList.add('is-focused');
      var btn2 = card.el.querySelector('button[data-action="focus"]');
      if (btn2) {
        btn2.classList.add('active');
        btn2.setAttribute('aria-pressed', 'true');
        btn2.textContent = '还原缩略';
      }
      recordEvent('focus', id);
    }
    /* 仅尺寸/类名变化，iframe 不移动、不导航；ResizeObserver/重排由浏览器处理。 */
    return willFocus;
  }

  /* ---------------- 拖拽排序（渐进增强，与按钮走同一个 move） ---------------- */

  function clearDropMarks() {
    state.cards.forEach(function (c) { c.el.classList.remove('drop-target', 'drop-before', 'drop-after'); });
  }

  function wireDragAndDrop(card) {
    var handle = card.el.querySelector('[data-drag-handle]');

    handle.addEventListener('dragstart', function (e) {
      state.dragId = card.id;
      card.el.classList.add('dragging');
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = 'move';
        try { e.dataTransfer.setData('text/plain', card.id); } catch (_) {}
      }
    });

    handle.addEventListener('dragend', function () {
      card.el.classList.remove('dragging');
      state.dragId = null;
      clearDropMarks();
    });

    card.el.addEventListener('dragover', function (e) {
      if (!state.dragId || state.dragId === card.id) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
      clearDropMarks();
      card.el.classList.add('drop-target');
      var rect = card.el.getBoundingClientRect();
      var before = e.clientX < rect.left + rect.width / 2;
      card.el.classList.add(before ? 'drop-before' : 'drop-after');
    });

    card.el.addEventListener('dragleave', function (e) {
      if (!card.el.contains(e.relatedTarget)) card.el.classList.remove('drop-target', 'drop-before', 'drop-after');
    });

    card.el.addEventListener('drop', function (e) {
      e.preventDefault();
      var dragId = state.dragId;
      try {
        if (!dragId && e.dataTransfer) dragId = e.dataTransfer.getData('text/plain');
      } catch (_) {}
      clearDropMarks();
      if (!dragId || dragId === card.id) return;
      var rect = card.el.getBoundingClientRect();
      var before = e.clientX < rect.left + rect.width / 2;
      /* 先从序列中移除被拖项，再按目标卡位置计算插入下标，避免偏移。 */
      var rest = state.order.filter(function (x) { return x !== dragId; });
      var targetAt = rest.indexOf(card.id);
      if (targetAt === -1) return;
      var insertAt = targetAt + (before ? 0 : 1);
      move(dragId, 'index', insertAt);
    });
  }

  /* ---------------- 子页数量 4..7 ---------------- */

  async function setCount(n) {
    var next = Core.clampCount(n);
    var targetIds = Core.idsForCount(next);

    /* 删除不在目标集合中的尾部卡片（仅数量切换时）。 */
    Array.from(state.cards.keys()).forEach(function (id) {
      if (targetIds.indexOf(id) === -1) removeCard(id);
    });

    /* 已存在的卡片保留原顺序位置；新加入的 id 追加到末尾。 */
    var kept = state.order.filter(function (id) {
      return state.cards.has(id) && targetIds.indexOf(id) !== -1;
    });
    var added = targetIds.filter(function (id) { return !state.cards.has(id); });
    state.order = kept.concat(added);
    state.count = next;

    added.forEach(function (id) { createCard(id); });

    applyOrder();
    syncCountButtons();
    await waitForReady(20000);
    return getStats();
  }

  function syncCountButtons() {
    if (!countControl) return;
    countControl.querySelectorAll('button[data-count]').forEach(function (btn) {
      var active = Number(btn.dataset.count) === state.count;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  }

  /* ---------------- 状态渲染与统计 ---------------- */

  function updateCardMeta(card) {
    var meta = card.el.querySelector('[data-role="nav-meta"]');
    if (meta) {
      meta.textContent = '子文档载入 ' + card.subpageLoads + ' 次 · 额外导航 ' + card.extraNavs;
      meta.dataset.kind = card.extraNavs === 0 && card.extraLoads === 0 ? 'ok' : 'bad';
    }
  }

  function getStats() {
    var cards = Array.from(state.cards.values()).map(function (c) {
      return {
        id: c.id,
        ready: c.ready,
        readyMessages: c.readyMessages,
        subpageLoads: c.subpageLoads,
        loadEvents: c.loadEvents,
        extraNavs: c.extraNavs,
        extraLoads: c.extraLoads,
        draftState: c.draftState
      };
    });
    var extraNavs = cards.reduce(function (s, c) { return s + c.extraNavs; }, 0);
    var extraLoads = cards.reduce(function (s, c) { return s + c.extraLoads; }, 0);
    return {
      count: state.count,
      total: cards.length,
      ready: cards.filter(function (c) { return c.ready; }).length,
      extraNavs: extraNavs,
      extraLoads: extraLoads,
      actionCount: state.actionCount,
      cards: cards
    };
  }

  function renderStatus() {
    var stats = getStats();
    if (loadStatusEl) {
      loadStatusEl.textContent = '子文档首次载入完成：' + stats.ready + ' / ' + stats.total;
      loadStatusEl.dataset.kind = stats.ready === stats.total ? 'ok' : 'pending';
    }
    if (navStatusEl) {
      navStatusEl.textContent =
        '首次载入后额外子文档导航：' + stats.extraNavs +
        '（load 口径 ' + stats.extraLoads + '）';
      navStatusEl.dataset.kind = stats.extraNavs === 0 && stats.extraLoads === 0 ? 'ok' : 'bad';
      navStatusEl.classList.toggle('is-bad', stats.extraNavs !== 0 || stats.extraLoads !== 0);
    }
    if (panelMetaEl) {
      panelMetaEl.textContent = '提页操作累计 ' + state.actionCount + ' 次 · 全部仅改可见次序';
    }
    document.body.dataset.readyCount = String(stats.ready);
    document.body.dataset.totalCount = String(stats.total);
    document.body.dataset.extraNavs = String(stats.extraNavs);
  }

  function renderOrderReadout() {
    if (!orderReadoutEl) return;
    var text = state.order.map(function (id) { return id.toUpperCase(); }).join(' → ');
    orderReadoutEl.innerHTML = '当前可见顺序（优先次序）：<strong>' + text + '</strong>';
  }

  /** 用真实几何位置反推阅读顺序（先按行聚类 top，再按 left 排序）。 */
  function getVisibleOrder() {
    var rects = state.order.map(function (id) {
      var card = state.cards.get(id);
      var r = card.el.getBoundingClientRect();
      return { id: id, top: r.top, left: r.left, height: r.height };
    });
    var sorted = rects.slice().sort(function (a, b) {
      return (a.top - b.top) || (a.left - b.left);
    });
    var rows = [];
    sorted.forEach(function (r) {
      var row = null;
      for (var i = 0; i < rows.length; i++) {
        if (Math.abs(rows[i].top - r.top) <= Math.max(24, r.height * 0.35)) { row = rows[i]; break; }
      }
      if (row) { row.items.push(r); row.top = Math.min(row.top, r.top); }
      else rows.push({ top: r.top, items: [r] });
    });
    rows.sort(function (a, b) { return a.top - b.top; });
    var out = [];
    rows.forEach(function (row) {
      row.items.sort(function (a, b) { return a.left - b.left; });
      row.items.forEach(function (r) { out.push(r.id); });
    });
    return out;
  }

  function waitForReady(timeoutMs) {
    var deadline = Date.now() + (timeoutMs || 20000);
    return new Promise(function (resolve, reject) {
      (function poll() {
        var stats = getStats();
        if (stats.total > 0 && stats.ready === stats.total) { resolve(stats); return; }
        if (Date.now() > deadline) {
          reject(new Error('等待子文档首次载入超时：ready ' + stats.ready + '/' + stats.total +
            '（extraNavs=' + stats.extraNavs + '）'));
          return;
        }
        setTimeout(poll, 60);
      })();
    });
  }

  /* ---------------- 事件绑定 ---------------- */

  board.addEventListener('click', function (event) {
    var btn = event.target.closest ? event.target.closest('button[data-action]') : null;
    if (!btn || !board.contains(btn)) return;
    var cardEl = btn.closest('.card');
    var id = btn.dataset.id || (cardEl && cardEl.dataset.pageId);
    var action = btn.dataset.action;
    if (!id || !action) return;
    if (action === 'focus') { toggleFocus(id); return; }
    move(id, action);
  });

  if (countControl) {
    countControl.addEventListener('click', function (event) {
      var btn = event.target.closest ? event.target.closest('button[data-count]') : null;
      if (!btn) return;
      setCount(Number(btn.dataset.count)).catch(function (err) {
        console.error('[校样台] 切换子页数失败', err);
      });
    });
  }

  if (resetOrderBtn) {
    resetOrderBtn.addEventListener('click', function () {
      state.order = Core.initialOrder(state.count);
      recordEvent('reset-order', null, { order: state.order.slice() });
      applyOrder();
    });
  }

  /* ---------------- 对外核验 / 自动化 API ---------------- */

  var api = {
    version: '1.0.0',
    sessionId: state.sessionId,
    getSessionId: function () { return state.sessionId; },
    Core: Core,
    getCount: function () { return state.count; },
    getOrder: function () { return state.order.slice(); },
    getVisibleOrder: getVisibleOrder,
    getStats: getStats,
    getNavEvents: function () { return state.navEvents.slice(); },
    whenReady: function () { return waitForReady(); },
    move: move,
    moveToFront: function (id) { return move(id, 'front'); },
    moveToBack: function (id) { return move(id, 'back'); },
    moveBy: function (id, delta) { return move(id, delta < 0 ? 'prev' : 'next'); },
    moveToIndex: function (id, index) { return move(id, 'index', index); },
    toggleFocus: toggleFocus,
    setCount: function (n) { return setCount(n); },
    resetOrder: function () {
      state.order = Core.initialOrder(state.count);
      applyOrder();
      return state.order.slice();
    },
    getCardElement: function (id) { return state.cards.has(id) ? state.cards.get(id).el : null; },
    getFrame: function (id) { return state.cards.has(id) ? state.cards.get(id).iframe : null; },
    getDocument: function (id) {
      var card = state.cards.get(id);
      try { return card && card.iframe.contentDocument; } catch (e) { return null; }
    },
    getDraft: function (id) {
      var card = state.cards.get(id);
      var sub = card && card.iframe.contentWindow && card.iframe.contentWindow.__SUBPAGE__;
      return sub ? sub.getText() : null;
    },
    setDraft: function (id, text) {
      var card = state.cards.get(id);
      var sub = card && card.iframe.contentWindow && card.iframe.contentWindow.__SUBPAGE__;
      if (!sub) throw new Error('子页尚未就绪：' + id);
      return sub.setText(text, true);
    },
    clickAction: function (id, action) {
      var card = state.cards.get(id);
      if (!card) throw new Error('未知子页：' + id);
      var btn = card.el.querySelector('button[data-action="' + action + '"]');
      if (!btn) throw new Error('缺少操作按钮：' + id + ' ' + action);
      if (btn.disabled) throw new Error('按钮处于禁用边界状态：' + id + ' ' + action);
      btn.click();
      return true;
    },
    getButtonDisabled: function (id, action) {
      var card = state.cards.get(id);
      var btn = card && card.el.querySelector('button[data-action="' + action + '"]');
      return btn ? btn.disabled : null;
    }
  };
  window.__PROOF_STATION__ = api;

  /* ---------------- 启动：按 URL count（夹在 4..7）建卡 ---------------- */

  function init() {
    state.count = parseCountFromUrl();
    state.order = Core.initialOrder(state.count);
    state.order.forEach(function (id) { createCard(id); });
    syncCountButtons();
    applyOrder();
    renderStatus();
    recordEvent('init', null, { count: state.count, order: state.order.slice() });
    /* 就绪统计由 message/load 事件驱动；外部可用 whenReady() 等待。 */
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }
})();
