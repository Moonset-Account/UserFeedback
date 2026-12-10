/* app.js — 页面接线：清单加载、会话驱动、渲染与指标。
 * 渲染严格按清单顺序；每个印位只显示自己的显示名、修订、封面与正文。
 */
(function () {
  'use strict';

  var Core = window.PasteCore;
  var els = {
    slots: document.getElementById('slots'),
    log: document.getElementById('log'),
    ledger: document.getElementById('ledger'),
    coverReq: document.getElementById('m-cover-req'),
    coverDedup: document.getElementById('m-cover-dedup'),
    coverBytes: document.getElementById('m-cover-bytes'),
    coverBar: document.getElementById('m-cover-bar'),
    bodyBytes: document.getElementById('m-body-bytes'),
    bodyBar: document.getElementById('m-body-bar'),
    slotsCount: document.getElementById('m-slots'),
    phases: document.getElementById('m-phases'),
    stale: document.getElementById('m-stale'),
    manifest: document.getElementById('m-manifest'),
    note: document.getElementById('slots-note'),
    tpl: document.getElementById('slot-template'),
  };

  var objectUrls = new Map(); // coverHash -> { url, refs: Set<slotId> }
  var rows = new Map();       // slotId -> { li, fields }
  var session = null;
  var lastLogLength = 0;
  var logAutoScroll = true;

  var PHASE_TEXT = { idle: '待命', pending: '取件中', stable: '已稳定', error: '失败' };

  /* 同一封面哈希只创建一个对象 URL：37 个印位共享三份封面，浏览器只需解码三次。 */
  function coverUrlFor(hash, bytes, slotId) {
    var rec = objectUrls.get(hash);
    if (!rec) {
      var url = URL.createObjectURL(new Blob([bytes], { type: 'image/svg+xml' }));
      rec = { url: url, refs: new Set() };
      objectUrls.set(hash, rec);
    }
    rec.refs.add(slotId);
    return rec.url;
  }

  function releaseCover(slotId) {
    objectUrls.forEach(function (rec, hash) {
      if (rec.refs.delete(slotId) && rec.refs.size === 0) {
        URL.revokeObjectURL(rec.url);
        objectUrls.delete(hash);
      }
    });
  }

  function setCover(row, slot) {
    var img = row.img;
    var oldHash = img.dataset.hash || '';
    if (oldHash === slot.coverHash) return;
    if (oldHash) releaseCover(slot.id);
    img.dataset.hash = slot.coverHash || '';
    img.src = coverUrlFor(slot.coverHash, slot.coverBytes, slot.id);
  }

  function revokeAllCovers() {
    objectUrls.forEach(function (rec) { URL.revokeObjectURL(rec.url); });
    objectUrls.clear();
  }

  function createSession() {
    if (session) session.dispose();
    revokeAllCovers();
    rows.clear();
    els.slots.textContent = '';
    els.log.textContent = '';
    lastLogLength = 0;
    session = Core.createSession({ contentBase: 'content' });
    session.subscribe(onSessionEvent);
    window.__paste = api;
    return session;
  }

  function onSessionEvent(ev) {
    if (ev.type === 'state') scheduleRender(ev.state);
    if (ev.type === 'log') appendLog(ev.entry);
  }

  /* 状态事件在批量解析时会连续到来；合并到每帧最多渲染一次，
   * 并且逐行比较签名，只更新真正变化的印位，避免 37×37 次重复 DOM 写入。
   */
  var pendingState = null;
  var frameQueued = false;

  function scheduleRender(state) {
    pendingState = state;
    if (frameQueued) return;
    frameQueued = true;
    requestAnimationFrame(function () {
      frameQueued = false;
      var s = pendingState;
      pendingState = null;
      if (s) render(s);
    });
  }

  /* 测试与脚本入口需要“当前的最终渲染结果”，因此同步冲刷一次待渲染状态。 */
  function flushRender(state) {
    var s = state || pendingState;
    pendingState = null;
    if (s) render(s);
  }

  function slotSignature(slot) {
    return slot.phase + '|' + (slot.rev || '') + '|' + (slot.coverHash || '') + '|' + (slot.error || '');
  }

  function render(state) {
    var stable = 0;
    var failed = 0;
    var pending = 0;
    var needsReorder = false;
    var expectedDomOrder = []; // 本轮渲染后应有的 DOM 顺序

    state.slots.forEach(function (slot) {
      var row = ensureRow(slot);
      expectedDomOrder.push(row.li);
      if (Number(row.li.dataset.order) !== slot.index + 1) needsReorder = true;
      if (slot.phase === 'stable') stable++;
      else if (slot.phase === 'error') failed++;
      else if (slot.phase === 'pending') pending++;

      var sig = slotSignature(slot);
      var stateSig = state.manifestRev + '#' + state.slots.length;
      var unchanged = row.li.dataset.sig === sig && row.li.dataset.stateSig === stateSig;
      row.li.dataset.sig = sig;
      row.li.dataset.stateSig = stateSig;
      row.li.dataset.order = String(slot.index + 1);
      if (unchanged) return; // 行内容没有变化

      row.li.dataset.slotId = slot.id;
      row.li.dataset.phase = slot.phase;
      row.li.dataset.rev = slot.rev || '';
      if (row.order.textContent !== String(slot.index + 1).padStart(2, '0')) {
        row.order.textContent = String(slot.index + 1).padStart(2, '0');
      }
      if (row.name.textContent !== slot.name) row.name.textContent = slot.name;
      var revText = slot.rev || '—';
      if (row.rev.textContent !== revText) row.rev.textContent = revText;
      var phaseText = PHASE_TEXT[slot.phase] || slot.phase;
      if (row.phase.textContent !== phaseText) row.phase.textContent = phaseText;
      row.phase.className = 'slot__phase slot__phase--' + slot.phase;

      if (slot.phase === 'stable') {
        row.meta.textContent = slot.addr + ' · 封面 ' + slot.coverSize + ' B · ' + (slot.coverHash || '');
        row.text.textContent = slot.body;
        row.error.textContent = '';
        var img = row.img;
        setCover(row, slot);
        img.dataset.rev = slot.rev || '';
        img.dataset.slot = slot.id;
        img.alt = slot.name + ' 的封面（' + slot.rev + '）';
      } else {
        row.meta.textContent = slot.addr || '';
        row.text.textContent = slot.phase === 'pending' ? '取件中…' : '';
        row.error.textContent = slot.error || '';
        if (row.img.hasAttribute('src')) {
          row.img.removeAttribute('src');
          releaseCover(slot.id);
        }
        row.img.dataset.hash = '';
        row.img.dataset.rev = '';
        row.img.dataset.slot = slot.id;
        row.img.alt = slot.name + ' 尚未稳定';
      }
    });

    /* 清单顺序变化后整批重排：按清单顺序依次 append，一次 O(n) 的 DOM 调整。 */
    if (needsReorder) {
      var frag = document.createDocumentFragment();
      expectedDomOrder.forEach(function (li) { frag.appendChild(li); });
      els.slots.appendChild(frag);
    }

    /* 清单里已移除的印位：同步移除 DOM 与对象 URL */
    Array.from(rows.keys()).forEach(function (id) {
      if (!state.slots.some(function (s) { return s.id === id; })) {
        var row = rows.get(id);
        if (row) row.li.remove();
        rows.delete(id);
        releaseCover(id);
      }
    });

    var cover = state.stats.cover;
    var body = state.stats.body;
    els.coverReq.textContent = String(cover.requests);
    els.coverDedup.textContent = '去重命中 ' + cover.dedupHits +
      (cover.rejected ? ' · 预算拒绝 ' + cover.rejected : '');
    els.coverBytes.textContent = Core.formatBytes(cover.bytes) + ' / 6.00 KiB';
    els.coverBar.style.width = Math.min(100, cover.bytes / 6144 * 100).toFixed(1) + '%';
    els.coverBar.dataset.over = cover.bytes > 6144 ? 'true' : 'false';
    els.bodyBytes.textContent = Core.formatBytes(body.bytes) + ' / 6.00 KiB';
    els.bodyBar.style.width = Math.min(100, body.bytes / 6144 * 100).toFixed(1) + '%';
    els.bodyBar.dataset.over = body.bytes > 6144 ? 'true' : 'false';
    els.slotsCount.textContent = stable + ' / ' + state.slots.length;
    els.phases.textContent = '取件中 ' + pending + ' · 失败 ' + failed;
    els.stale.textContent = String(state.staleIgnored);
    els.manifest.textContent = '清单：' + (state.manifestRev || '—');
    els.slots.dataset.pending = String(state.pending);

    document.body.dataset.sessionReady = state.pending === 0 && state.slots.length > 0 ? 'true' : 'false';
    document.body.dataset.stable = String(stable);
    document.body.dataset.failed = String(failed);
    document.body.dataset.slots = String(state.slots.length);
  }

  function ensureRow(slot) {
    var row = rows.get(slot.id);
    if (row) return row;
    var frag = els.tpl.content.cloneNode(true);
    var li = frag.querySelector('.slot');
    li.dataset.slotId = slot.id;
    var built = {
      li: li,
      order: frag.querySelector('.slot__order'),
      img: frag.querySelector('.slot__thumb img'),
      name: frag.querySelector('.slot__name'),
      rev: frag.querySelector('.slot__rev'),
      phase: frag.querySelector('.slot__phase'),
      meta: frag.querySelector('.slot__meta'),
      text: frag.querySelector('.slot__text'),
      error: frag.querySelector('.slot__error'),
    };
    rows.set(slot.id, built);
    insertInOrder(built.li, slot.index);
    return built;
  }

  function insertInOrder(li, index) {
    var existing = Array.from(els.slots.children);
    var target = existing.find(function (el) { return Number(el.dataset.order) > index + 1; });
    if (target) els.slots.insertBefore(li, target);
    else els.slots.appendChild(li);
  }

  function appendLog(entry) {
    var li = document.createElement('li');
    li.className = 'log__item log__item--' + entry.level;
    li.textContent = entry.at.slice(11, 23) + '  ' + entry.message;
    els.log.appendChild(li);
    while (els.log.children.length > 300) els.log.removeChild(els.log.firstChild);
    if (logAutoScroll) els.log.scrollTop = els.log.scrollHeight;
  }

  function loadManifest(url, reason) {
    return fetch(url, { cache: 'no-store' })
      .then(function (res) {
        if (!res.ok) throw new Error('清单加载失败 HTTP ' + res.status);
        return res.json();
      })
      .then(function (manifest) { return session.setManifest(manifest, { reason: reason }); })
      .then(function (state) {
        flushRender(state);
        updateButtons(state);
        return state;
      })
      .catch(function (err) {
        var li = document.createElement('li');
        li.className = 'log__item log__item--error';
        li.textContent = '启动失败：' + (err && err.message || err);
        els.log.appendChild(li);
        throw err;
      });
  }

  function updateButtons(state) {
    var anyError = state.slots.some(function (s) { return s.phase === 'error'; });
    document.getElementById('btn-retry').disabled = !anyError;
  }

  /* ---------- 服务端台账 ---------- */

  function refreshLedger() {
    var started = Date.now();
    fetch('/__control/log', { cache: 'no-store' })
      .then(function (res) {
        if (!res.ok) throw new Error('HTTP ' + res.status);
        return res.json();
      })
      .then(function (data) {
        var byPath = new Map();
        data.entries.forEach(function (e) {
          var key = e.path;
          var rec = byPath.get(key) || { count: 0, bytes: 0, lastStatus: 0, delayed: 0 };
          rec.count++;
          rec.bytes = e.bytes;
          rec.lastStatus = e.status;
          rec.delayed = e.delayed || 0;
          byPath.set(key, rec);
        });
        var rows = Array.from(byPath.entries()).sort(function (a, b) { return a[0].localeCompare(b[0]); });
        var coverPaths = rows.filter(function (r) { return /\/cover-/.test(r[0]); });
        var bodyPaths = rows.filter(function (r) { return /\/body-/.test(r[0]); });
        var sum = function (list) { return list.reduce(function (n, r) { return n + r[1].bytes; }, 0); };
        var lines = [];
        lines.push('台账共 ' + data.entries.length + ' 次请求（' + (Date.now() - started) + ' ms 内读取）');
        lines.push('封面路径 ' + coverPaths.length + ' 条 · 单次响应合计 ' + sum(coverPaths) + ' B');
        lines.push('正文路径 ' + bodyPaths.length + ' 条 · 单次响应合计 ' + sum(bodyPaths) + ' B');
        lines.push('');
        rows.forEach(function (r) {
          lines.push(r[0] + '  ×' + r[1].count + '  ' + r[1].bytes + ' B' + (r[1].delayed ? '  延迟 ' + r[1].delayed + ' ms' : ''));
        });
        els.ledger.textContent = lines.join('\n');
      })
      .catch(function (err) {
        els.ledger.textContent = '读取台账失败：' + (err && err.message || err) + '\n（仅本地演示服务提供该接口）';
      });
  }

  /* ---------- 测试与手动操作入口 ---------- */

  var api = {
    cold: function () { return loadManifest('data/demo.json', '冷开'); },
    swap: function () { return loadManifest('data/swap.json', '中途换版'); },
    /* 让旧地址在服务端慢 1200 ms，并在冷开尚未收齐时换版：
     * 用于真实复现“旧地址仍可慢速返回”的场景。 */
    slowSwap: function () {
      return api.setDelay('c5d6e7f8-0711', 1200)
        .then(function () {
          var cold = api.cold();
          return new Promise(function (r) { setTimeout(r, 120); }).then(function () {
            var swap = api.swap();
            return Promise.all([cold, swap]).then(function (r) { return r[1]; });
          });
        })
        .finally(function () { api.clearDelay(); });
    },
    load: loadManifest,
    retry: function () { return session.retryFailed().then(function (s) { flushRender(s); return s; }); },
    reset: function () {
      createSession();
      document.body.dataset.sessionReady = 'false';
      render(session.snapshot());
      return session.snapshot();
    },
    snapshot: function () { return session.snapshot(); },
    flush: function () { flushRender(); return session.snapshot(); },
    ledger: function () { return fetch('/__control/log').then(function (r) { return r.json(); }); },
    setDelay: function (match, ms) {
      return fetch('/__control/delay', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ match: match, ms: ms }),
      }).then(function (r) { return r.json(); });
    },
    clearDelay: function () {
      return fetch('/__control/delay', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ clear: true }),
      }).then(function (r) { return r.json(); });
    },
    rows: function () {
      return Array.from(document.querySelectorAll('#slots .slot')).map(function (li) {
        var img = li.querySelector('img');
        return {
          slotId: li.dataset.slotId,
          order: Number(li.dataset.order),
          phase: li.dataset.phase,
          rev: li.dataset.rev,
          name: li.querySelector('.slot__name').textContent,
          bodyFirstLine: (li.querySelector('.slot__text').textContent || '').split('\n')[0],
          imgHash: img.dataset.hash || '',
          imgRev: img.dataset.rev || '',
          hasSrc: !!img.getAttribute('src'),
        };
      });
    },
    ready: function () {
      return document.body.dataset.sessionReady === 'true';
    },
  };

  function attachButtons() {
    document.getElementById('btn-cold').addEventListener('click', function () { api.cold(); });
    document.getElementById('btn-swap').addEventListener('click', function () { api.swap(); });
    document.getElementById('btn-slow-swap').addEventListener('click', function () { api.slowSwap(); });
    document.getElementById('btn-retry').addEventListener('click', function () { api.retry(); });
    document.getElementById('btn-reset').addEventListener('click', function () { api.reset(); });
    document.getElementById('btn-ledger').addEventListener('click', refreshLedger);
    els.log.addEventListener('scroll', function () {
      logAutoScroll = els.log.scrollHeight - els.log.scrollTop - els.log.clientHeight < 24;
    });
  }

  createSession();
  attachButtons();
  render(session.snapshot());
  window.__paste = api;
})();
