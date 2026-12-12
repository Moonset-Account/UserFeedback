/* ============================================================
 * 长篇目录：筛选 / 恢复负载下的原生选区与段首位置保持
 *
 * 问题契约（公开样例）：
 *   滚动窗上方交替存在 20px 与 40px 高的条目；锚点正文含原生
 *   选择「乙丙」。前方不匹配条目被移除、随后重新出现后：
 *     1) 原生选区仍是「乙丙」，且属于原来的锚点段落元素；
 *     2) 条目稳定后，锚点段首相对滚动窗上边的位移 <= 1 CSS px。
 *
 * 保持策略（唯一的滚动补偿来源）：
 *   - 只做“目标节点移除 / 原节点按原序插回”，绝不整体 innerHTML
 *     重建列表，锚点段落与其文本节点始终是同一个 DOM 节点；
 *   - 选择建立时冻结 {段首相对窗顶, 字符区间快照}；
 *   - 每次筛选/恢复在“服务帧 + 布局帧 + fonts.ready + RO 静默”
 *     多个帧点上恢复 Range（按文本节点字符偏移重建）并按实测
 *     几何补偿 scrollTop（rel = rect.top 之差，与边框/缩放无关）；
 *   - 滚动窗关闭浏览器自带 scroll anchoring，避免双重补偿。
 *
 * 全部数据为合成输入；不访问网络、不加载外部字体。
 * ============================================================ */
(function () {
  'use strict';

  /* ---------------- 确定性的合成目录数据 ---------------- */

  var ROW_H_NORMAL = 20; // 普通行高
  var ROW_H_TALL = 40;   // 比普通行高一倍
  var BEFORE_COUNT = 48;  // 锚点之前的常规条目数（序号 0..47，高度交替）
  var AFTER_COUNT = 72;   // 锚点之后的常规条目数
  var BATCH_START = 8;    // 题面样例中被筛除的“上方批次”起点（含）
  var BATCH_END = 18;     // 终点（不含）→ row-0008..row-0017，共 10 行
  var CANONICAL_KEYWORD = '典章'; // 所有“在册”条目文本含此词；批次不含
  var ANCHOR_ID = 'anchor-yi-bing';
  var ANCHOR_PARAGRAPH_ID = 'anchorParagraph';
  var ANCHOR_WORD = '乙丙';
  var TARGET_REL_TOP = 200; // 样例布置：段首相对窗顶 200px（视口中段）
  var DRIFT_TOLERANCE_PX = 1;

  var ANCHOR_BEFORE_TEXT = '这是长目录中段的锚点正文：读者在此保留了原生选区“';
  var ANCHOR_AFTER_TEXT = '”。筛选服务移除视口上方若干不匹配条目（其中有 40px 高的双倍行），' +
    '随后恢复这些条目时，选中词与原段落、段首相对滚动窗上边的位置都必须保持。';

  function rowHeightForOrdinal(i) {
    // 偶数序号 20px，奇数序号 40px —— 严格交替
    return (i % 2 === 0) ? ROW_H_NORMAL : ROW_H_TALL;
  }

  function pad4(n) {
    return String(n).padStart(4, '0');
  }

  var ENTRIES = [];

  (function buildData() {
    for (var i = 0; i < BEFORE_COUNT; i++) {
      var isBatch = i >= BATCH_START && i < BATCH_END;
      ENTRIES.push({
        id: 'row-' + pad4(i),
        kind: 'row',
        ordinal: i,
        height: rowHeightForOrdinal(i),
        code: 'ML-' + pad4(i + 1),
        title: isBatch
          ? '杂散条目 ' + pad4(i) + '（不匹配批次）'
          : '典章目录条目 ' + pad4(i),
        group: isBatch ? 'mismatch-batch' : 'catalog',
        batch: isBatch,
        keywords: isBatch ? ['杂散', '不匹配'] : ['典章', '目录']
      });
    }
    ENTRIES.push({
      id: ANCHOR_ID,
      kind: 'anchor',
      height: null, // 锚点条目高度由内容决定；核验对象是内部 <p> 段首
      code: 'ANCHOR',
      title: '典章锚点段落 · 原生选择乙丙',
      group: 'anchor',
      batch: false,
      keywords: ['典章', '乙丙', '锚点'],
      body: ANCHOR_BEFORE_TEXT + ANCHOR_WORD + ANCHOR_AFTER_TEXT
    });
    for (var j = 0; j < AFTER_COUNT; j++) {
      var ord = j; // 锚点之后重新按 20/40 交替，仅为目录节奏
      ENTRIES.push({
        id: 'row-after-' + pad4(j),
        kind: 'row',
        ordinal: ord,
        height: rowHeightForOrdinal(ord),
        code: 'ML-A' + pad4(j + 1),
        title: '典章目录续条 ' + pad4(j),
        group: 'catalog-after',
        batch: false,
        keywords: ['典章', '目录']
      });
    }
  })();

  var ENTRY_BY_ID = {};
  ENTRIES.forEach(function (e) { ENTRY_BY_ID[e.id] = e; });

  /* ---------------- 帧工具 ---------------- */

  // 跨帧等待：rAF 为主，超时兜底，避免后台/无头环境挂起测试。
  function waitFrames(frameCount, timeoutMs) {
    return new Promise(function (resolve) {
      var left = Math.max(1, frameCount || 1);
      var settled = false;
      var timer = setTimeout(finish, timeoutMs == null ? 600 : timeoutMs);
      function finish() {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        resolve();
      }
      function step() {
        left -= 1;
        if (left <= 0) finish();
        else requestAnimationFrame(step);
      }
      requestAnimationFrame(step);
    });
  }

  function waitMs(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function fontsReadyQuiet() {
    try {
      if (document.fonts && document.fonts.ready) {
        return Promise.race([
          document.fonts.ready.then(function () { return 'fonts-ready'; }),
          waitMs(300).then(function () { return 'fonts-timeout'; })
        ]);
      }
    } catch (e) { /* 忽略：环境无 FontFaceSet */ }
    return Promise.resolve('no-fonts-api');
  }

  /* ---------------- 筛选服务（模拟“服务帧”稳定） ---------------- */

  // 真实走异步服务形态：先跨 2 个动画帧，再经一个服务 tick 返回匹配 id。
  // 与字体/排版帧解耦，保证保持器必须自行等待布局稳定。
  var FilterService = {
    query: function (keyword) {
      var kw = String(keyword == null ? '' : keyword).trim();
      return waitFrames(2, 500).then(function () {
        return waitMs(40).then(function () {
          var ids = [];
          ENTRIES.forEach(function (e) {
            if (!kw) { ids.push(e.id); return; }
            var haystack = [e.title, e.code, e.group, (e.keywords || []).join(' '), e.body || '']
              .join(' ');
            if (haystack.indexOf(kw) !== -1) ids.push(e.id);
          });
          return { keyword: kw, ids: ids, servedAt: Date.now() };
        });
      });
    }
  };

  /* ---------------- DOM 视图：节点身份保持 ---------------- */

  function createRowElement(entry) {
    var el = document.createElement('div');
    el.className = 'catalog-item catalog-row ' +
      (entry.height === ROW_H_TALL ? 'is-tall' : 'is-normal') +
      (entry.batch ? ' is-batch' : '');
    el.id = 'item-' + entry.id;
    el.setAttribute('data-id', entry.id);
    el.setAttribute('data-kind', 'row');
    el.setAttribute('data-height', String(entry.height));
    el.setAttribute('role', 'listitem');
    el.style.height = entry.height + 'px'; // 内联精确高度，防样式覆盖

    var code = document.createElement('span');
    code.className = 'row-code';
    code.textContent = entry.code;

    var title = document.createElement('span');
    title.className = 'row-title';
    title.textContent = entry.title;

    var tag = document.createElement('span');
    tag.className = 'row-tag';
    tag.textContent = entry.batch ? '不匹配' : '在册';

    el.appendChild(code);
    el.appendChild(title);
    el.appendChild(tag);
    return el;
  }

  function createAnchorElement(entry) {
    var el = document.createElement('section');
    el.className = 'catalog-item catalog-anchor';
    el.id = 'anchorItem';
    el.setAttribute('data-id', entry.id);
    el.setAttribute('data-kind', 'anchor');
    el.setAttribute('data-anchor', 'true');
    el.setAttribute('aria-label', '锚点条目');

    var label = document.createElement('div');
    label.className = 'anchor-label';
    label.textContent = '锚点条目 · 原生选区正文';

    var p = document.createElement('p');
    p.className = 'anchor-paragraph';
    p.id = ANCHOR_PARAGRAPH_ID;
    p.setAttribute('data-anchor-paragraph', 'true');

    p.appendChild(document.createTextNode(ANCHOR_BEFORE_TEXT));
    var word = document.createElement('mark');
    word.className = 'anchor-word';
    word.id = 'anchorWord';
    word.setAttribute('data-anchor-word', ANCHOR_WORD);
    word.textContent = ANCHOR_WORD;
    p.appendChild(word);
    p.appendChild(document.createTextNode(ANCHOR_AFTER_TEXT));

    el.appendChild(label);
    el.appendChild(p);
    return el;
  }

  function CatalogView(listEl) {
    this.list = listEl;
    this.nodes = new Map(); // 稳定 id -> 元素（移除后仍保留引用，恢复时原节点插回）
    this.renderAll();
  }

  CatalogView.prototype.renderAll = function () {
    this.list.textContent = '';
    this.nodes.clear();
    var self = this;
    ENTRIES.forEach(function (entry) {
      var node = entry.kind === 'anchor' ? createAnchorElement(entry) : createRowElement(entry);
      self.nodes.set(entry.id, node);
      self.list.appendChild(node);
    });
  };

  CatalogView.prototype.anchorItem = function () {
    return document.getElementById('anchorItem');
  };

  CatalogView.prototype.anchorParagraph = function () {
    return document.getElementById(ANCHOR_PARAGRAPH_ID);
  };

  CatalogView.prototype.removeIds = function (ids) {
    var self = this;
    var removed = [];
    ids.forEach(function (id) {
      var node = self.nodes.get(id);
      var entry = ENTRY_BY_ID[id];
      if (node && node.parentNode === self.list) {
        self.list.removeChild(node);
        removed.push({ id: id, height: entry ? entry.height : null, title: entry ? entry.title : id });
      }
    });
    return removed;
  };

  CatalogView.prototype.restoreAll = function () {
    var self = this;
    // 按规范次序依次 appendChild：已挂载节点只是移动到末尾（次序纠正），
    // 被移除的节点重新挂载；元素身份与内部状态完全保留。
    ENTRIES.forEach(function (entry) {
      var node = self.nodes.get(entry.id);
      if (node) self.list.appendChild(node);
    });
    var spacers = this.list.querySelectorAll('[data-late-shift]');
    Array.prototype.forEach.call(spacers, function (sp) { sp.parentNode.removeChild(sp); });
  };

  CatalogView.prototype.orderedVisibleIds = function () {
    return Array.prototype.map.call(this.list.children, function (node) {
      return node.getAttribute && node.getAttribute('data-id');
    }).filter(Boolean);
  };

  CatalogView.prototype.itemCount = function () {
    return this.list.querySelectorAll('.catalog-item').length;
  };

  /* ---------------- Selection 快照 / 重建（字符偏移） ---------------- */

  function collectTextNodes(root) {
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    var nodes = [];
    var current;
    while ((current = walker.nextNode())) nodes.push(current);
    return nodes;
  }

  // 计算 range 起止在 paragraph.textContent 中的字符偏移。
  function charOffsetsWithin(paragraph, range) {
    var startPrefix = document.createRange();
    startPrefix.selectNodeContents(paragraph);
    startPrefix.setEnd(range.startContainer, range.startOffset);
    var start = startPrefix.toString().length;

    var endPrefix = document.createRange();
    endPrefix.selectNodeContents(paragraph);
    endPrefix.setEnd(range.endContainer, range.endOffset);
    var end = endPrefix.toString().length;

    return { start: Math.min(start, end), end: Math.max(start, end) };
  }

  function snapshotSelection(paragraph) {
    var sel = window.getSelection();
    if (!sel || sel.rangeCount === 0) return null;
    var range = sel.getRangeAt(0);
    if (!paragraph.contains(range.commonAncestorContainer)) return null;
    var offsets = charOffsetsWithin(paragraph, range);
    return {
      text: range.toString(),
      start: offsets.start,
      end: offsets.end,
      collapsed: range.collapsed
    };
  }

  // 按字符偏移把区间重建为真实 Range（锚点段落 DOM 稳定，文本内容不变）。
  function rangeFromCharOffsets(paragraph, start, end) {
    var nodes = collectTextNodes(paragraph);
    if (!nodes.length) return null;

    function locate(offset) {
      var acc = 0;
      for (var i = 0; i < nodes.length; i++) {
        var len = nodes[i].nodeValue.length;
        if (offset <= acc + len) {
          return { node: nodes[i], offset: Math.max(0, Math.min(len, offset - acc)) };
        }
        acc += len;
      }
      var last = nodes[nodes.length - 1];
      return { node: last, offset: last.nodeValue.length };
    }

    var s = locate(start);
    var e = locate(end);
    var range = document.createRange();
    try {
      range.setStart(s.node, s.offset);
      range.setEnd(e.node, e.offset);
    } catch (err) {
      return null;
    }
    return range;
  }

  /* ---------------- PreservationKeeper：基线冻结 + 多帧补偿 ---------------- */

  function PreservationKeeper(scrollWindow, view, hooks) {
    this.win = scrollWindow;
    this.view = view;
    this.hooks = hooks || {};
    this.baseline = null;       // { top, snap } 选择建立时冻结
    this.lastReport = null;
    this.reportSeq = 0;
    this.busy = false;
    this.queue = Promise.resolve();
    this._protectUntil = 0;
    this._ro = null;
    this._reconcileRaf = 0;
    this._boundSelectionChange = this._onSelectionChange.bind(this);
    document.addEventListener('selectionchange', this._boundSelectionChange);

    var self = this;
    if (typeof ResizeObserver !== 'undefined') {
      this._ro = new ResizeObserver(function () {
        // 布局尺寸变化（含晚到的字体排版帧）后，在保护窗口内重新对齐。
        if (Date.now() < self._protectUntil || self.busy) self._scheduleReconcile();
      });
      this._ro.observe(this.view.list);
      var para = this.view.anchorParagraph();
      if (para) this._ro.observe(para);
    }
    // 滚动本身不改变 rect 差的目标逻辑，但尺寸/方向变化时也校准一次。
    this._boundResize = function () { self._scheduleReconcile(); };
    window.addEventListener('resize', this._boundResize);
  }

  PreservationKeeper.prototype.relTop = function () {
    var winRect = this.win.getBoundingClientRect();
    var paraRect = this.view.anchorParagraph().getBoundingClientRect();
    return paraRect.top - winRect.top; // 相对滚动窗边框盒上边
  };

  PreservationKeeper.prototype.captureBaseline = function () {
    var para = this.view.anchorParagraph();
    var snap = snapshotSelection(para);
    this.baseline = { top: this.relTop(), snap: snap, capturedAt: Date.now() };
    return this.baseline;
  };

  PreservationKeeper.prototype._onSelectionChange = function () {
    if (this.busy) return; // 补偿过程中的程序化恢复不得改写冻结基线
    var para = this.view.anchorParagraph();
    if (!para) return;
    var snap = snapshotSelection(para);
    if (snap && !snap.collapsed && snap.text === ANCHOR_WORD) {
      // 用户/测试在锚点上做出「乙丙」原生选择：以此刻几何为契约基线。
      this.baseline = { top: this.relTop(), snap: snap, capturedAt: Date.now(), via: 'selectionchange' };
      if (this.hooks.onMetrics) this.hooks.onMetrics();
    }
  };

  PreservationKeeper.prototype._scheduleReconcile = function () {
    var self = this;
    if (this._reconcileRaf) return;
    this._reconcileRaf = requestAnimationFrame(function () {
      self._reconcileRaf = 0;
      if (!self.baseline) return;
      self._restoreSelection(self.baseline.snap);
      self.correctScroll(self.baseline.top);
      if (self.hooks.onMetrics) self.hooks.onMetrics();
    });
  };

  // 唯一的滚动补偿：让段首相对窗顶回到 targetTop。
  PreservationKeeper.prototype.correctScroll = function (targetTop) {
    if (targetTop == null || !isFinite(targetTop)) {
      return { moved: false, drift: null };
    }
    var scrollBefore = this.win.scrollTop;
    var relBefore = this.relTop();
    var delta = relBefore - targetTop; // rel 偏大则向下滚（scrollTop 增加）
    var desired = scrollBefore + delta;
    if (Math.abs(delta) > 1e-6) {
      this.win.scrollTop = desired; // 浏览器会钳制到 [0, maxScroll]
    }
    var scrollAfter = this.win.scrollTop;
    var relAfter = this.relTop();
    var maxScroll = Math.max(0, this.win.scrollHeight - this.win.clientHeight);
    // 是否超出可滚动范围（0..maxScroll）；0.5px 容差吸收亚像素读回舍入。
    var clamped = desired < -0.5 || desired > maxScroll + 0.5;
    return {
      moved: Math.abs(delta) > 1e-6,
      targetTop: targetTop,
      relBefore: relBefore,
      relAfter: relAfter,
      drift: relAfter - targetTop,
      scrollTopBefore: scrollBefore,
      scrollTopAfter: scrollAfter,
      desiredScrollTop: desired,
      maxScroll: maxScroll,
      clamped: clamped
    };
  };

  PreservationKeeper.prototype._restoreSelection = function (snap) {
    if (!snap) return false;
    var sel = window.getSelection();
    var para = this.view.anchorParagraph();
    var alreadyOk = !!(sel && sel.rangeCount > 0 &&
      sel.toString() === snap.text &&
      para.contains(sel.anchorNode) &&
      para.contains(sel.focusNode));
    if (alreadyOk) return true;
    var range = rangeFromCharOffsets(para, snap.start, snap.end);
    if (!range) return false;
    sel.removeAllRanges();
    sel.addRange(range); // 仍是浏览器原生 Selection / 原生高亮
    return window.getSelection().toString() === snap.text;
  };

  PreservationKeeper.prototype.whenIdle = function () {
    return this.queue;
  };

  // 串行化所有保持型更新，避免“筛选未完成又恢复”的帧间竞态。
  PreservationKeeper.prototype.enqueue = function (label, mutator, options) {
    var self = this;
    var task = this.queue.then(function () {
      return self._runUpdate(label, mutator, options || {});
    });
    this.queue = task.catch(function () { /* 队列不被单个失败打断 */ });
    return task;
  };

  PreservationKeeper.prototype._runUpdate = function (label, mutator, options) {
    var self = this;
    var para = this.view.anchorParagraph();
    var startTop = this.relTop();
    var armed = this.baseline;
    var targetTop = options.targetTop != null
      ? options.targetTop
      : (armed ? armed.top : startTop);
    var snap = options.snapshot || (armed ? armed.snap : snapshotSelection(para));

    this.busy = true;
    this.reportSeq += 1;
    this._emitState('updating', label);
    if (this.hooks.onEvent) this.hooks.onEvent({ kind: 'start', label: label, seq: this.reportSeq });

    var mutationInfo;
    var correction;

    return Promise.resolve()
      .then(function () { return mutator(); })
      .then(function (info) {
        mutationInfo = info || null;
        // 1) 突变后的首个布局帧
        return waitFrames(2, 500);
      })
      .then(function () { return fontsReadyQuiet(); })
      .then(function () {
        // 2) 多帧校正：吸收服务帧之后才到达的排版/尺寸变化
        return self._settlePasses(targetTop, snap, 4);
      })
      .then(function () {
        // 3) 再等一个静默帧，让 RO 回调与最终布局落地
        return waitFrames(2, 500);
      })
      .then(function () {
        self._restoreSelection(snap);
        correction = self.correctScroll(targetTop);
        return waitFrames(1, 300);
      })
      .then(function () {
        self._restoreSelection(snap);
        correction = self.correctScroll(targetTop);

        var sel = window.getSelection();
        var currentSnap = snapshotSelection(para);
        var finalTop = self.relTop();
        var selectionText = sel ? sel.toString() : '';
        var anchorSameParagraph = !!(sel && sel.rangeCount > 0 &&
          para.contains(sel.anchorNode) && para.contains(sel.focusNode));
        var drift = finalTop - targetTop;
        var selectionKept = selectionText === ANCHOR_WORD &&
          (!snap || selectionText === snap.text);
        var positionOk = Math.abs(drift) <= DRIFT_TOLERANCE_PX;
        var report = {
          seq: self.reportSeq,
          label: label,
          startedAt: Date.now(),
          targetTop: targetTop,
          baselineTop: armed ? armed.top : null,
          startTop: startTop,
          finalTop: finalTop,
          drift: drift,
          driftAbs: Math.abs(drift),
          tolerance: DRIFT_TOLERANCE_PX,
          selectionText: selectionText,
          expectedSelection: snap ? snap.text : ANCHOR_WORD,
          selectionKept: selectionKept,
          anchorSameParagraph: anchorSameParagraph,
          anchorId: ENTRY_BY_ID[ANCHOR_ID] ? ANCHOR_ID : null,
          selectionOffsets: currentSnap ? { start: currentSnap.start, end: currentSnap.end } : null,
          correction: correction,
          mutation: mutationInfo,
          removedCount: mutationInfo && mutationInfo.removedCount != null ? mutationInfo.removedCount
            : (mutationInfo && mutationInfo.removed ? mutationInfo.removed.length : 0),
          removedHeight: mutationInfo && mutationInfo.removedHeight != null
            ? mutationInfo.removedHeight
            : null,
          itemCount: self.view.itemCount(),
          clamped: correction ? correction.clamped : false,
          pass: selectionKept && anchorSameParagraph && positionOk,
          stable: true
        };
        self.lastReport = report;
        // 冻结基线保持为选择建立时的位置；后续操作都向它对齐。
        self._protectUntil = Date.now() + 400;
        self.busy = false;
        self._emitState('stable', label, report);
        if (self.hooks.onReport) self.hooks.onReport(report);
        if (self.hooks.onEvent) {
          self.hooks.onEvent({
            kind: 'report', label: label, report: report,
            message: formatReportMessage(report)
          });
        }
        return report;
      })
      .catch(function (err) {
        self.busy = false;
        var message = err && err.message ? err.message : String(err);
        self._emitState('error', label, { message: message });
        if (self.hooks.onEvent) self.hooks.onEvent({ kind: 'error', label: label, message: message });
        throw err;
      });
  };

  PreservationKeeper.prototype._settlePasses = function (targetTop, snap, passes) {
    var self = this;
    function pass(i) {
      if (i >= passes) return Promise.resolve();
      self._restoreSelection(snap);
      self.correctScroll(targetTop);
      return waitFrames(2, 400).then(function () { return pass(i + 1); });
    }
    return pass(0);
  };

  PreservationKeeper.prototype._emitState = function (state, label, report) {
    document.documentElement.setAttribute('data-keeper-state', state);
    if (this.hooks.onState) this.hooks.onState(state, label, report);
  };

  function formatReportMessage(r) {
    var bits = ['<strong>' + escapeHtml(r.label) + '</strong>'];
    if (r.removedCount) bits.push('移除 ' + r.removedCount + ' 条' +
      (r.removedHeight != null ? '（合计 ' + r.removedHeight + 'px）' : ''));
    bits.push('选区=' + (r.selectionText ? '「' + escapeHtml(r.selectionText) + '」' : '空'));
    bits.push('drift=' + r.drift.toFixed(2) + 'px');
    bits.push(r.pass ? '✓ 契约达成' : '✗ 未达契约');
    return bits.join(' · ');
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  /* ---------------- 应用装配与公共 API ---------------- */

  var scrollWindow = document.getElementById('scrollWindow');
  var listEl = document.getElementById('catalogList');
  var filterInput = document.getElementById('filterInput');
  var filterButton = document.getElementById('filterButton');
  var restoreButton = document.getElementById('restoreButton');
  var selectAnchorButton = document.getElementById('selectAnchorButton');
  var sampleButton = document.getElementById('sampleButton');
  var announcer = document.getElementById('announcer');
  var sampleBanner = document.getElementById('sampleBanner');
  var eventLog = document.getElementById('eventLog');

  var mState = document.getElementById('mState');
  var mSelection = document.getElementById('mSelection');
  var mAnchor = document.getElementById('mAnchor');
  var mTop = document.getElementById('mTop');
  var mBaseline = document.getElementById('mBaseline');
  var mDrift = document.getElementById('mDrift');
  var mCount = document.getElementById('mCount');
  var mLast = document.getElementById('mLast');

  var view = new CatalogView(listEl);

  function announce(text) {
    if (announcer) announcer.textContent = text;
  }

  function logEvent(html) {
    if (!eventLog) return;
    var li = document.createElement('li');
    li.innerHTML = html; // 内容均为合成常量 / 本应用生成的转义文本
    eventLog.insertBefore(li, eventLog.firstChild);
    while (eventLog.children.length > 8) eventLog.removeChild(eventLog.lastChild);
  }

  function setMetric(el, text, tone) {
    if (!el) return;
    el.textContent = text;
    if (tone) el.setAttribute('data-tone', tone);
  }

  var keeper = new PreservationKeeper(scrollWindow, view, {
    onState: function (state, label, report) {
      var map = { updating: ['更新中… ' + label, 'updating'], stable: ['稳定：' + label, 'stable'], error: ['错误：' + label, 'error'] };
      var pair = map[state] || [state, ''];
      setMetric(mState, pair[0], pair[1]);
      if (state === 'stable' && report) setMetric(mLast, label + ' · ' + (report.pass ? '通过' : '未通过'));
    },
    onEvent: function (ev) {
      if (ev.kind === 'start') logEvent('开始操作：<strong>' + escapeHtml(ev.label) + '</strong>');
      else if (ev.kind === 'report') logEvent(ev.message);
      else if (ev.kind === 'error') logEvent('<span style="color:var(--bad)">错误：' + escapeHtml(ev.message) + '</span>');
    },
    onMetrics: updateInspector
  });

  function updateInspector() {
    try {
      var para = view.anchorParagraph();
      if (!para) return;
      var top = keeper.relTop();
      setMetric(mTop, top.toFixed(2) + ' px');
      if (keeper.baseline) {
        setMetric(mBaseline, keeper.baseline.top.toFixed(2) + ' px');
        var drift = top - keeper.baseline.top;
        setMetric(mDrift, (drift >= 0 ? '+' : '') + drift.toFixed(2) + ' px',
          Math.abs(drift) <= DRIFT_TOLERANCE_PX ? 'ok' : 'bad');
      } else {
        setMetric(mBaseline, '未建立');
        setMetric(mDrift, '—');
      }
      var sel = window.getSelection();
      if (sel && sel.toString()) {
        setMetric(mSelection, '「' + sel.toString() + '」');
        var inAnchor = sel.rangeCount > 0 && para.contains(sel.anchorNode);
        setMetric(mAnchor, inAnchor ? (para.id + '（原段落）') : '不在锚点段落', inAnchor ? 'ok' : 'bad');
      } else {
        setMetric(mSelection, '（无选区）');
        setMetric(mAnchor, '—');
      }
      setMetric(mCount, String(view.itemCount()));
    } catch (e) { /* 度量面板永不影响主流程 */ }
  }

  // 面板每帧轻量刷新（只读），保证鼠标拖选后读数即时变化。
  function inspectorLoop() {
    updateInspector();
    requestAnimationFrame(inspectorLoop);
  }
  requestAnimationFrame(inspectorLoop);

  /* ---------------- 公共操作（UI 与自动化测试共用） ---------------- */

  function resetCatalog() {
    view.renderAll();
    keeper.baseline = null;
    keeper.lastReport = null;
    scrollWindow.scrollTop = 0;
    filterInput.value = '';
    updateInspector();
    return { count: view.itemCount() };
  }

  // 把锚点段首布置到相对窗顶 targetPx 的位置（迭代到亚像素收敛）。
  function setupCanonicalGeometry(targetPx) {
    var target = targetPx == null ? TARGET_REL_TOP : targetPx;
    for (var i = 0; i < 6; i++) {
      var rel = keeper.relTop();
      scrollWindow.scrollTop += (rel - target);
      if (Math.abs(keeper.relTop() - target) < 0.01) break;
    }
    updateInspector();
    return keeper.relTop();
  }

  // 通过原生 Selection API 在 #anchorWord 上建立「乙丙」选区并冻结基线。
  function selectAnchorWord() {
    var word = document.getElementById('anchorWord');
    var range = document.createRange();
    range.selectNodeContents(word);
    var sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    keeper.captureBaseline();
    updateInspector();
    return sel.toString();
  }

  // 真实关键词筛选：FilterService 异步返回匹配 id，视图定向移除不匹配节点，
  // 全程由 keeper 串行化并保持选区/位置。
  function filterByKeyword(keyword) {
    var kw = keyword == null ? filterInput.value : keyword;
    filterInput.value = kw;
    announce('筛选服务请求：' + (kw || '（空）'));
    return keeper.enqueue('filter:' + (kw || '空'), function () {
      return FilterService.query(kw).then(function (res) {
        if (!res.keyword) {
          view.restoreAll();
          return { keyword: '', removed: [], removedCount: 0, removedHeight: 0, restored: true };
        }
        var keep = Object.create(null);
        res.ids.forEach(function (id) { keep[id] = true; });
        var removedIds = ENTRIES.filter(function (e) { return !keep[e.id]; })
          .map(function (e) { return e.id; });
        var removed = view.removeIds(removedIds);
        var removedHeight = removed.reduce(function (sum, r) { return sum + (r.height || 0); }, 0);
        announce('筛选完成：移除 ' + removed.length + ' 条，合计 ' + removedHeight + 'px');
        updateInspector();
        return {
          keyword: res.keyword,
          removed: removed,
          removedIds: removed.map(function (r) { return r.id; }),
          removedCount: removed.length,
          removedHeight: removedHeight
        };
      });
    });
  }

  function restoreCatalog() {
    filterInput.value = '';
    announce('恢复全部条目');
    return keeper.enqueue('restore', function () {
      view.restoreAll();
      updateInspector();
      return { restored: true, count: view.itemCount() };
    });
  }

  // 测试用：按 id 集合做受控移除，走同一条保持管线（边界条件）。
  function removeByIds(ids, label) {
    return keeper.enqueue(label || ('remove:' + ids.join(',')), function () {
      var removed = view.removeIds(ids);
      var removedHeight = removed.reduce(function (sum, r) { return sum + (r.height || 0); }, 0);
      updateInspector();
      return { removed: removed, removedCount: removed.length, removedHeight: removedHeight };
    });
  }

  // 故障/帧稳定性注入：在更新管线内部跨帧后，于列表顶部插入一个指定高度的
  // 合成占位条，模拟“排版在更晚的帧才稳定”的位移负载。
  function injectLateShift(heightPx, delayFrames) {
    return keeper.enqueue('late-shift:' + heightPx + 'px', function () {
      return waitFrames(delayFrames == null ? 2 : delayFrames, 500).then(function () {
        var spacer = document.createElement('div');
        spacer.className = 'catalog-item late-shift-spacer';
        spacer.setAttribute('data-late-shift', 'true');
        spacer.setAttribute('data-height', String(heightPx));
        spacer.style.height = heightPx + 'px';
        spacer.style.background = 'repeating-linear-gradient(45deg,#fde9c8,#fde9c8 6px,#fbd9a0 6px,#fbd9a0 12px)';
        spacer.textContent = '晚到排版帧占位 ' + heightPx + 'px';
        spacer.style.padding = '0 14px';
        spacer.style.fontSize = '11px';
        spacer.style.color = '#8a5a00';
        spacer.style.display = 'flex';
        spacer.style.alignItems = 'center';
        view.list.insertBefore(spacer, view.list.firstChild);
        return waitFrames(2, 500).then(function () {
          return { lateShift: heightPx };
        });
      });
    });
  }

  function clearLateShift() {
    return keeper.enqueue('clear-late-shift', function () {
      var spacers = view.list.querySelectorAll('[data-late-shift]');
      Array.prototype.forEach.call(spacers, function (sp) { sp.parentNode.removeChild(sp); });
      return { cleared: spacers.length };
    });
  }

  // 题面公开样例的完整时间线：布置几何 → 原生选择 → 冻结基线 →
  // 移除上方交替高度批次（典章筛选）→ 稳定核验 → 恢复 → 稳定核验。
  function runPublicSample(options) {
    options = options || {};
    if (sampleBanner) {
      sampleBanner.hidden = false;
      sampleBanner.setAttribute('data-result', 'running');
      sampleBanner.textContent = '题面样例运行中：布置几何 → 原生选择「乙丙」 → 筛选移除上方批次 → 恢复…';
    }
    resetCatalog();
    return waitFrames(1, 300)
      .then(function () { setupCanonicalGeometry(TARGET_REL_TOP); })
      .then(function () {
        var text = selectAnchorWord();
        if (text !== ANCHOR_WORD) throw new Error('样例选择失败：' + text);
        return waitFrames(1, 300);
      })
      .then(function () {
        var baseTop = keeper.baseline.top;
        return filterByKeyword(CANONICAL_KEYWORD).then(function (reportFilter) {
          return { baseTop: baseTop, filter: reportFilter };
        });
      })
      .then(function (acc) {
        return restoreCatalog().then(function (reportRestore) {
          acc.restore = reportRestore;
          acc.finalSelection = window.getSelection().toString();
          acc.pass = !!(acc.filter.pass && acc.restore.pass && acc.finalSelection === ANCHOR_WORD);
          window.__SAMPLE_REPORT__ = acc;
          document.documentElement.setAttribute('data-sample-state', acc.pass ? 'passed' : 'failed');
          if (sampleBanner) {
            sampleBanner.setAttribute('data-result', acc.pass ? 'passed' : 'failed');
            sampleBanner.innerHTML = acc.pass
              ? '✔ 样例通过：筛选与恢复后选区仍为「乙丙」（属原段落）；' +
                '筛选后 drift=' + acc.filter.drift.toFixed(2) + 'px，恢复后 drift=' +
                acc.restore.drift.toFixed(2) + 'px（阈值 ≤1px）。'
              : '✘ 样例未通过：筛选 drift=' + (acc.filter && acc.filter.drift) +
                '，恢复 drift=' + (acc.restore && acc.restore.drift) +
                '，选区=' + acc.finalSelection;
          }
          announce(acc.pass ? '题面样例通过' : '题面样例未通过');
          return acc;
        });
      })
      .catch(function (err) {
        var msg = err && err.message ? err.message : String(err);
        document.documentElement.setAttribute('data-sample-state', 'error');
        if (sampleBanner) {
          sampleBanner.hidden = false;
          sampleBanner.setAttribute('data-result', 'failed');
          sampleBanner.textContent = '题面样例运行出错：' + msg;
        }
        window.__SAMPLE_REPORT__ = { pass: false, error: msg };
        throw err;
      });
  }

  /* ---------------- UI 接线 ---------------- */

  filterButton.addEventListener('click', function () {
    filterByKeyword();
  });
  filterInput.addEventListener('keydown', function (ev) {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      filterByKeyword();
    }
  });
  restoreButton.addEventListener('click', function () {
    restoreCatalog();
  });
  selectAnchorButton.addEventListener('click', function () {
    var text = selectAnchorWord();
    announce('已建立原生选区：' + text);
    logEvent('手动建立选区：<strong>「' + escapeHtml(text) + '」</strong>，基线段首=' +
      keeper.baseline.top.toFixed(2) + 'px');
  });
  sampleButton.addEventListener('click', function () {
    sampleButton.disabled = true;
    runPublicSample()
      .catch(function () { /* 报告已写入横幅与 window.__SAMPLE_REPORT__ */ })
      .then(function () { sampleButton.disabled = false; });
  });

  // 按钮在更新期间给出忙碌视觉（不阻断点击；队列负责串行化）。
  keeper.hooks.onState = (function (existing) {
    return function (state, label, report) {
      if (existing) existing(state, label, report);
      var busy = state === 'updating';
      filterButton.disabled = busy;
      restoreButton.disabled = busy;
      sampleButton.disabled = busy && document.documentElement.getAttribute('data-sample-running') === '1';
    };
  })(keeper.hooks.onState);

  // 初始读数
  updateInspector();
  logEvent('应用就绪：共 ' + ENTRIES.length + ' 条合成目录（锚点前 ' + BEFORE_COUNT +
    ' 条，20/40px 交替；题面批次 row-0008..row-0017 合计 300px）。');
  announce('就绪：可运行题面样例，或手动选择「乙丙」后筛选。');

  /* ---------------- 对外自动化 API ---------------- */

  var CatalogApp = {
    version: '1.0.0',
    constants: {
      ROW_H_NORMAL: ROW_H_NORMAL,
      ROW_H_TALL: ROW_H_TALL,
      BEFORE_COUNT: BEFORE_COUNT,
      AFTER_COUNT: AFTER_COUNT,
      BATCH_START: BATCH_START,
      BATCH_END_EXCLUSIVE: BATCH_END,
      BATCH_IDS: ENTRIES.slice(BATCH_START, BATCH_END).map(function (e) { return e.id; }),
      CANONICAL_KEYWORD: CANONICAL_KEYWORD,
      ANCHOR_WORD: ANCHOR_WORD,
      TARGET_REL_TOP: TARGET_REL_TOP,
      DRIFT_TOLERANCE_PX: DRIFT_TOLERANCE_PX,
      TOTAL_ENTRIES: ENTRIES.length
    },
    entries: ENTRIES,
    view: view,
    keeper: keeper,
    service: FilterService,
    reset: resetCatalog,
    setupCanonicalGeometry: setupCanonicalGeometry,
    selectAnchorWord: selectAnchorWord,
    filter: filterByKeyword,
    filterSampleBatch: function () { return filterByKeyword(CANONICAL_KEYWORD); },
    restore: restoreCatalog,
    removeByIds: removeByIds,
    injectLateShift: injectLateShift,
    clearLateShift: clearLateShift,
    runPublicSample: runPublicSample,
    whenIdle: function () { return keeper.whenIdle(); },
    getMetrics: function () {
      return {
        relTop: keeper.relTop(),
        baselineTop: keeper.baseline ? keeper.baseline.top : null,
        drift: keeper.baseline ? keeper.relTop() - keeper.baseline.top : null,
        selectionText: window.getSelection() ? window.getSelection().toString() : '',
        itemCount: view.itemCount(),
        state: document.documentElement.getAttribute('data-keeper-state')
      };
    }
  };

  window.CatalogApp = CatalogApp;
  window.__CATALOG__ = CatalogApp; // 便于不同核验脚本发现

  // URL 钩子：index.html?sample=1 时自动运行完整公开样例，
  // 供无交互的浏览器核验直接读取 window.__SAMPLE_REPORT__ 与横幅。
  try {
    var params = new URLSearchParams(window.location.search);
    if (params.get('sample') === '1') {
      document.documentElement.setAttribute('data-sample-running', '1');
      runPublicSample()
        .catch(function () {})
        .then(function () {
          document.documentElement.removeAttribute('data-sample-running');
          document.documentElement.setAttribute('data-sample-done', '1');
        });
    }
  } catch (e) { /* URLSearchParams 不可用时忽略 */ }
})();
