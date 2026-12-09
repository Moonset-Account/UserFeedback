/*!
 * 校样台 · 浏览器内真实核验套件（被 tests/browser-check.html 加载）
 *
 * 运行方式：
 *   1) 手动：经本地静态服务打开 tests/browser-check.html；
 *   2) 自动：node tests/cdp-run.cjs 会启动本机 headless Chrome 打开本页并读取结果。
 *
 * 本脚本只操作同源 iframe 中真实运行的 ../index.html：
 *   - 通过 window.__PROOF_STATION__ 读取状态/统计、调用与按钮等价的动作；
 *   - 关键动作一律点击卡片上真实存在的按钮（clickAction 内部调用 button.click()）；
 *   - 断言基于真实 DOM、真实 getBoundingClientRect 几何与真实 iframe 文档对象。
 */
(function () {
  'use strict';

  var frame = document.getElementById('app-frame');
  var logEl = document.getElementById('log');
  var casesEl = document.getElementById('cases');
  var summaryEl = document.getElementById('summary');
  var frameStateEl = document.getElementById('frame-state');
  var rerunBtn = document.getElementById('rerun-btn');

  var globalAssertions = 0;
  var caseResults = [];
  var running = false;

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function log(msg, cls) {
    var li = document.createElement('li');
    if (cls) li.className = cls;
    var time = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    li.textContent = '[' + time + '] ' + msg;
    logEl.appendChild(li);
    logEl.scrollTop = logEl.scrollHeight;
  }

  function assert(cond, msg) {
    globalAssertions += 1;
    if (!cond) {
      var err = new Error(msg || '断言失败');
      err.assertion = msg;
      throw err;
    }
  }

  function eq(actual, expected, msg) {
    globalAssertions += 1;
    var a = JSON.stringify(actual);
    var e = JSON.stringify(expected);
    if (a !== e) {
      throw new Error((msg || '相等断言失败') + '\n  期望: ' + e + '\n  实际: ' + a);
    }
  }

  function waitFor(fn, timeoutMs, label) {
    var deadline = Date.now() + (timeoutMs || 25000);
    var lastErr = null;
    return new Promise(function (resolve, reject) {
      (function poll() {
        var v;
        try { v = fn(); } catch (e) { lastErr = e; }
        if (v) return resolve(v);
        if (Date.now() > deadline) {
          reject(new Error('等待超时' + (label ? '（' + label + '）' : '') + (lastErr ? '：' + lastErr.message : '')));
          return;
        }
        setTimeout(poll, 50);
      })();
    });
  }

  /* ---------- 加载被测应用（每次用例组都拿到全新会话） ---------- */

  function appWindow() {
    return frame.contentWindow;
  }

  async function loadApp(count) {
    var url = '../index.html' + (count ? '?count=' + count : '');
    frameStateEl.textContent = '导航到 ' + url;
    frame.src = url;
    var win = await waitFor(function () {
      var w = appWindow();
      try {
        if (w && w.__PROOF_STATION__ && w.location && w.location.search === (count ? '?count=' + count : '')) {
          return w;
        }
      } catch (e) { /* 导航瞬间跨文档访问可能异常，下轮重试 */ }
      return null;
    }, 15000, '应用 API 出现');

    await waitFor(function () {
      var S = win.__PROOF_STATION__;
      var st = S.getStats();
      return S.getCount() === count && st.total === count && st.ready === count;
    }, 25000, count + ' 张子页全部首次载入');

    frameStateEl.textContent = '已加载 ' + url + '（session ' + win.__PROOF_STATION__.getSessionId() + '）';
    return win;
  }

  async function reloadAppAndWait() {
    var oldWin = appWindow();
    var oldSession = oldWin.__PROOF_STATION__ && oldWin.__PROOF_STATION__.getSessionId();
    oldWin.location.reload();
    var win = await waitFor(function () {
      var w = appWindow();
      try {
        var S = w && w.__PROOF_STATION__;
        if (S && S.getSessionId() !== oldSession && w.location.search === '?count=5') return w;
      } catch (e) {}
      return null;
    }, 15000, '主台重载后新 API');
    await waitFor(function () {
      var st = win.__PROOF_STATION__.getStats();
      return st.total === 5 && st.ready === 5;
    }, 25000, '重载后 5 张子页重新首次载入');
    return win;
  }

  function makeDrafts(S, win, n, token) {
    var drafts = {};
    var ids = S.getOrder();
    ids.forEach(function (id, i) {
      var text = '合成草稿 ' + id + ' / 用例标记 ' + token + ' / 第' + (i + 1) + '页独立内容 ' +
        'ZXQ-' + token + '-' + id + '-末尾；提页后必须原样留在本框。';
      S.setDraft(id, text); // 立即写入 textarea 与 localStorage
      drafts[id] = text;
    });
    return drafts;
  }

  function assertDraftsIntact(S, drafts, tag) {
    Object.keys(drafts).forEach(function (id) {
      eq(S.getDraft(id), drafts[id], '[' + tag + '] ' + id + ' 文本框草稿保持不变');
    });
  }

  function assertZeroNav(S, tag) {
    var st = S.getStats();
    eq(st.extraNavs, 0, '[' + tag + '] ready 口径额外导航为 0');
    eq(st.extraLoads, 0, '[' + tag + '] load 口径额外导航为 0');
    st.cards.forEach(function (c) {
      eq(c.extraNavs, 0, '[' + tag + '] ' + c.id + ' 无首次后的 ready');
      eq(c.extraLoads, 0, '[' + tag + '] ' + c.id + ' 无首次后的 subpage load');
    });
  }

  function act(S, id, action) {
    /* 优先点真实按钮；边界禁用时走同一控制器 API（等价于被禁用的边界语义）。 */
    if (S.getButtonDisabled(id, action)) {
      S.move(id, action);
    } else {
      S.clickAction(id, action);
    }
  }

  var rndFactory = function (seed) {
    return function () {
      seed = (seed * 1103515245 + 12345) & 0x7fffffff;
      return seed / 0x7fffffff;
    };
  };

  /* ---------- 用例：指定张数的完整链路 ---------- */

  async function runCountSuite(n) {
    var win = await loadApp(n);
    var S = win.__PROOF_STATION__;
    var Core = win.ProofCore;
    var token = 'N' + n + '-' + Math.random().toString(36).slice(2, 8);
    var tag = 'count=' + n;

    log('开始 ' + tag + ' 套件，token=' + token, 'info');

    // 1) 初始顺序与首次载入口径
    eq(S.getCount(), n, tag + ' count');
    eq(S.getOrder(), Core.initialOrder(n), tag + ' 初始可见状态顺序 p1..p' + n);
    var st0 = S.getStats();
    eq(st0.total, n, tag + ' 卡片总数');
    eq(st0.ready, n, tag + ' 全部子页首次 ready');
    st0.cards.forEach(function (c) {
      eq(c.readyMessages, 1, tag + ' ' + c.id + ' 每个文档实例只 ready 一次');
      eq(c.subpageLoads, 1, tag + ' ' + c.id + ' subpage 首次 load 一次');
      var info = S.getFrame(c.id).contentWindow.__SUBPAGE__.getLoadInfo();
      assert(info.id === c.id, tag + ' ' + c.id + ' 子页 API id 正确');
      eq(info.navType, 'navigate', tag + ' ' + c.id + ' 首次导航类型为 navigate');
    });
    eq(S.getVisibleOrder(), S.getOrder(), tag + ' 初始几何顺序与状态一致');

    // 2) 各自独立草稿（写入并核对 localStorage 隔离键）
    var drafts = makeDrafts(S, win, n, token);
    Object.keys(drafts).forEach(function (id) {
      eq(win.localStorage.getItem(Core.draftKey(id)), drafts[id], tag + ' ' + id + ' 草稿写入独立键');
      assert(S.getFrame(id).contentWindow.__docNonce, tag + ' ' + id + ' 文档 nonce 存在');
    });

    // 记录 iframe 元素、文档对象与 nonce 身份（用于证明排序不更换子文档）
    var frameRef = {}, docRef = {}, nonceRef = {};
    S.getOrder().forEach(function (id) {
      frameRef[id] = S.getFrame(id);
      docRef[id] = S.getDocument(id);
      nonceRef[id] = S.getFrame(id).contentWindow.__docNonce;
      assert(frameRef[id] && frameRef[id].tagName === 'IFRAME', tag + ' ' + id + ' iframe 存在');
    });

    // 3) 题面核心动作：把页尾 pN 用真实按钮“提到最前”
    var lastId = 'p' + n;
    var expectedAfterTailFront = [lastId].concat(Core.initialOrder(n).filter(function (x) { return x !== lastId; }));
    S.clickAction(lastId, 'front');
    await sleep(30); // 控制器同步应用样式；留一个事件轮询余量

    eq(S.getOrder(), expectedAfterTailFront, tag + ' 页尾提到最前后状态顺序');
    eq(S.getVisibleOrder(), expectedAfterTailFront, tag + ' 真实几何可见顺序跟随提页结果');
    var lastCardEl = S.getCardElement(lastId);
    eq(lastCardEl.dataset.index, '1', tag + ' 尾页卡片 data-index=1');
    eq(lastCardEl.style.order, '0', tag + ' 尾页卡片 CSS order=0（DOM 位置未动）');
    eq(lastCardEl.dataset.pageId, lastId, tag + ' 首位卡片仍属于原 id');
    eq(S.getButtonDisabled(lastId, 'front'), true, tag + ' 已在首位时“提到最前”禁用');
    eq(S.getButtonDisabled(lastId, 'prev'), true, tag + ' 已在首位时“前移”禁用');
    eq(S.getButtonDisabled(lastId, 'next'), false, tag + ' 首位“后移”可用');
    assertDraftsIntact(S, drafts, tag + ' 尾提前');
    assertZeroNav(S, tag + ' 尾提前');
    S.getOrder().forEach(function (id) {
      eq(S.getFrame(id), frameRef[id], tag + ' ' + id + ' iframe 节点身份不变');
      eq(S.getDocument(id), docRef[id], tag + ' ' + id + ' 子文档对象未更换（无重载）');
      eq(S.getFrame(id).contentWindow.__docNonce, nonceRef[id], tag + ' ' + id + ' 文档 nonce 不变');
    });

    // 4) 确定性随机反复调整（真实按钮优先；每步核对顺序/几何/草稿/导航/节点身份）
    var rnd = rndFactory(20261209 + n * 97);
    var actions = ['front', 'prev', 'next', 'back'];
    var ops = n === 7 ? 90 : 45;
    for (var k = 0; k < ops; k++) {
      var id = 'p' + (1 + Math.floor(rnd() * n));
      var action = actions[Math.floor(rnd() * actions.length)];
      act(S, id, action);

      var order = S.getOrder();
      assert(Core.isPermutationOf(order, Core.initialOrder(n)), tag + ' 第' + (k + 1) + '步后仍是同组页排列');
      eq(order.length, n, tag + ' 顺序长度不变');
      eq(S.getVisibleOrder(), order, tag + ' 第' + (k + 1) + '步 ' + action + '@' + id + ' 几何顺序一致');
      assertDraftsIntact(S, drafts, tag + ' 随机第' + (k + 1) + '步');
      assertZeroNav(S, tag + ' 随机第' + (k + 1) + '步');
      order.forEach(function (pid) {
        eq(S.getFrame(pid), frameRef[pid], tag + ' 第' + (k + 1) + '步 ' + pid + ' iframe 未重建');
        eq(S.getFrame(pid).contentWindow.__docNonce, nonceRef[pid], tag + ' 第' + (k + 1) + '步 ' + pid + ' 文档未重载');
      });
    }

    // 5) 再做一次题面序列：当前页尾 → 最前（真实按钮，尾项的 front 始终可用）
    var curLast = S.getOrder()[n - 1];
    S.clickAction(curLast, 'front');
    eq(S.getOrder()[0], curLast, tag + ' 再次页尾提前：首位正确');
    eq(S.getVisibleOrder()[0], curLast, tag + ' 再次页尾提前：几何首位正确');
    assertZeroNav(S, tag + ' 再次尾提前');
    assertDraftsIntact(S, drafts, tag + ' 再次尾提前');

    // 6) 边界空操作语义（API 层；按钮禁用态已在上面验证）
    var firstId = S.getOrder()[0];
    var lastIdNow = S.getOrder()[n - 1];
    var oFirst = S.getOrder();
    S.move(firstId, 'front');
    S.move(firstId, 'prev');
    eq(S.getOrder(), oFirst, tag + ' 首项 front/prev 为空操作结果');
    var oLast = S.getOrder();
    S.move(lastIdNow, 'next');
    S.move(lastIdNow, 'back');
    eq(S.getOrder(), oLast, tag + ' 末项 next/back 为空操作结果');
    assertZeroNav(S, tag + ' 边界空操作');

    // 7) 性能：100 次连续提页（含真实按钮点击），测量耗时与零导航
    var t0 = performance.now();
    for (var q = 0; q < 100; q++) {
      var pid = 'p' + (1 + (q % n));
      act(S, pid, q % 2 === 0 ? 'next' : 'prev');
    }
    var burstMs = performance.now() - t0;
    assert(burstMs < 3000, tag + ' 100 次连续提页耗时 ' + burstMs.toFixed(1) + 'ms < 3000ms');
    eq(S.getVisibleOrder(), S.getOrder(), tag + ' 压测后几何顺序一致');
    assertZeroNav(S, tag + ' 100 次压测');
    assertDraftsIntact(S, drafts, tag + ' 压测');
    log(tag + ' 100 次连续提页耗时 ' + burstMs.toFixed(1) + 'ms', 'ok');

    // 8) 原位放大编辑（只改类名/尺寸，不移动 iframe）
    var midId = S.getOrder()[Math.floor(n / 2)];
    S.clickAction(midId, 'focus');
    var midEl = S.getCardElement(midId);
    assert(midEl.classList.contains('is-focused'), tag + ' 放大类名生效');
    var midRect = midEl.getBoundingClientRect();
    var otherId = S.getOrder()[0] === midId ? S.getOrder()[1] : S.getOrder()[0];
    var otherRect = S.getCardElement(otherId).getBoundingClientRect();
    var gs = win.getComputedStyle(midEl).gridColumnEnd;
    assert(midRect.width > otherRect.width + 80 || gs === '-1' || gs === 'span 1 / -1',
      tag + ' 放大卡横向展开（width ' + midRect.width.toFixed(0) + ' vs ' + otherRect.width.toFixed(0) + '，grid-column-end=' + gs + '）');
    eq(S.getDraft(midId), drafts[midId], tag + ' 放大后草稿仍在');
    assertZeroNav(S, tag + ' 放大切换');
    S.clickAction(midId, 'focus');
    assert(!midEl.classList.contains('is-focused'), tag + ' 还原类名移除');

    // 9) 拖拽排序（真实 DragEvent + DataTransfer 走同一控制器；仅在 6 张套件做）
    if (n === 6 && typeof win.DataTransfer === 'function') {
      var dragId = S.getOrder()[0];
      var targetId = S.getOrder()[3];
      var handle = S.getCardElement(dragId).querySelector('[data-drag-handle]');
      var targetCard = S.getCardElement(targetId);
      var rect = targetCard.getBoundingClientRect();
      var dt = new win.DataTransfer();
      handle.dispatchEvent(new win.DragEvent('dragstart', { bubbles: true, cancelable: true, dataTransfer: dt }));
      targetCard.dispatchEvent(new win.DragEvent('dragover', {
        bubbles: true, cancelable: true, dataTransfer: dt,
        clientX: rect.left + 6, clientY: rect.top + rect.height / 2
      }));
      targetCard.dispatchEvent(new win.DragEvent('drop', {
        bubbles: true, cancelable: true, dataTransfer: dt,
        clientX: rect.left + 6, clientY: rect.top + rect.height / 2
      }));
      handle.dispatchEvent(new win.DragEvent('dragend', { bubbles: true, cancelable: true, dataTransfer: dt }));
      var rest = S.getOrder().filter(function (x) { return x !== dragId; });
      var at = rest.indexOf(targetId); // 左半区 → 插到 target 之前
      var expectedDnd = rest.slice();
      expectedDnd.splice(at, 0, dragId);
      eq(S.getOrder(), expectedDnd, tag + ' 拖拽（左半区插入）顺序正确');
      eq(S.getVisibleOrder(), S.getOrder(), tag + ' 拖拽后几何顺序一致');
      assertDraftsIntact(S, drafts, tag + ' 拖拽');
      assertZeroNav(S, tag + ' 拖拽');
      log(tag + ' 拖拽排序路径通过：' + expectedDnd.join(' → '), 'ok');
    }

    return { ops: ops, burstMs: Math.round(burstMs), assertions: globalAssertions };
  }

  /* ---------- 用例：子页数切换 ---------- */

  async function runCountSwitchCase() {
    var win = await loadApp(4);
    var S = win.__PROOF_STATION__;
    var token = 'SW-' + Math.random().toString(36).slice(2, 8);
    var drafts = makeDrafts(S, win, 4, token);

    // 真实点击计数按钮 4 → 7
    win.document.querySelector('#count-control [data-count="7"]').click();
    await waitFor(function () {
      var st = S.getStats();
      return S.getCount() === 7 && st.total === 7 && st.ready === 7;
    }, 20000, '切换到 7 张并载入新子页');
    eq(S.getOrder(), ['p1', 'p2', 'p3', 'p4', 'p5', 'p6', 'p7'], '扩容后旧页保持原序、新页追加尾部');
    Object.keys(drafts).forEach(function (id) {
      eq(S.getDraft(id), drafts[id], '扩容后 p' + id.slice(1) + ' 草稿不丢');
    });
    // 新加入的 p5..p7 各自有非空、按 id 独立的草稿（可能是此前套件写入的值或合成初稿）
    var readdedDrafts = {};
    ['p5', 'p6', 'p7'].forEach(function (id) {
      var text = S.getDraft(id);
      assert(typeof text === 'string' && text.length > 0, '新加入 ' + id + ' 有独立草稿文本');
      readdedDrafts[id] = text;
    });

    // 在 7 张下把 p6 提前，再切到 6（移除尾部 p7），重排结果应被保留过滤
    S.moveToFront('p6');
    eq(S.getOrder()[0], 'p6', '切换前 p6 已提前');
    win.document.querySelector('#count-control [data-count="6"]').click();
    await waitFor(function () {
      var st = S.getStats();
      return S.getCount() === 6 && st.total === 6 && st.ready === 6;
    }, 20000, '切换到 6 张');
    eq(S.getOrder(), ['p6', 'p1', 'p2', 'p3', 'p4', 'p5'], '7→6 移除 p7 并保留 p6 提前的次序');
    eq(S.getVisibleOrder(), S.getOrder(), '计数切换后几何顺序一致');
    ['p6', 'p1', 'p2', 'p3', 'p4'].forEach(function (id) {
      assert(S.getDraft(id) != null, '保留页 ' + id + ' 草稿仍在');
    });
    assertZeroNav(S, '计数切换 7→6（现存卡片）');

    // 6 → 4：移除 p5/p6（含被提前的 p6 卡片），剩余 p1..p4 草稿完好
    win.document.querySelector('#count-control [data-count="4"]').click();
    await waitFor(function () {
      var st = S.getStats();
      return S.getCount() === 4 && st.total === 4 && st.ready === 4;
    }, 20000, '切换到 4 张');
    eq(S.getOrder(), ['p1', 'p2', 'p3', 'p4'], '6→4 后剩余页回到 p1..p4 的保留次序');
    assertDraftsIntact(S, drafts, '计数切换到 4');
    assertZeroNav(S, '计数切换 6→4（现存卡片）');

    // 再扩回 7：被移除的 p5..p7 以同一 id 重新建卡，草稿从同一 localStorage 键恢复
    win.document.querySelector('#count-control [data-count="7"]').click();
    await waitFor(function () {
      var st = S.getStats();
      return S.getCount() === 7 && st.total === 7 && st.ready === 7;
    }, 20000, '重新扩容到 7 张');
    eq(S.getOrder().length, 7, '重新扩容长度 7');
    ['p5', 'p6', 'p7'].forEach(function (id) {
      eq(S.getDraft(id), readdedDrafts[id], '移除再重建后 ' + id + ' 草稿按原 id 恢复');
    });
    assertDraftsIntact(S, drafts, '重新扩容后 p1..p4');
    assertZeroNav(S, '重新扩容（旧卡片零额外导航）');
  }

  /* ---------- 用例：主台重载后的草稿恢复 + 新会话零导航 ---------- */

  async function runReloadRecoveryCase() {
    var win = await loadApp(5);
    var S = win.__PROOF_STATION__;
    var token = 'RL-' + Math.random().toString(36).slice(2, 8);
    var textP2 = '重载恢复核验 p2 专属草稿 ' + token + '，只应回到 p2 子页。';
    var textP5 = '重载恢复核验 p5 专属草稿 ' + token + '。';
    S.setDraft('p2', textP2);
    S.setDraft('p5', textP5);

    // 确认已落 localStorage
    eq(win.localStorage.getItem('proofstation:draft:v1:p2'), textP2, 'p2 草稿已持久化');

    // 重载整个主台（其下子文档随之首次载入——这属于新会话的首次载入基线）
    win = await reloadAppAndWait();
    S = win.__PROOF_STATION__;

    await waitFor(function () {
      return S.getDraft('p2') === textP2 && S.getDraft('p5') === textP5;
    }, 10000, '重载后草稿按 id 恢复');
    eq(S.getDraft('p2'), textP2, '主台重载后 p2 草稿恢复到原 p2 子页');
    eq(S.getDraft('p5'), textP5, '主台重载后 p5 草稿恢复到原 p5 子页');
    eq(S.getStats().extraNavs, 0, '新会话首次载入后额外导航基线为 0');

    // 在恢复后的会话里执行题面动作
    S.clickAction('p5', 'front');
    eq(S.getOrder()[0], 'p5', '恢复会话中尾页 p5 提到最前');
    eq(S.getVisibleOrder()[0], 'p5', '恢复会话几何顺序正确');
    eq(S.getDraft('p2'), textP2, '提页后 p2 草稿不受影响');
    eq(S.getDraft('p5'), textP5, '提页后 p5 草稿仍在');
    assertZeroNav(S, '恢复会话提页');

    for (var k = 0; k < 30; k++) {
      act(S, 'p' + (1 + (k % 5)), k % 2 ? 'prev' : 'next');
    }
    eq(S.getVisibleOrder(), S.getOrder(), '恢复会话 30 次调整后几何一致');
    assertZeroNav(S, '恢复会话反复调整');
  }

  /* ---------- 用例：URL count 参数边界夹取 ---------- */

  async function loadAppUrl(url, expectedCount) {
    frameStateEl.textContent = '导航到 ' + url;
    frame.src = url;
    var win = await waitFor(function () {
      var w = appWindow();
      try {
        var S = w && w.__PROOF_STATION__;
        if (S && S.getCount() === expectedCount) return w;
      } catch (e) {}
      return null;
    }, 15000, 'URL 边界应用 API');
    await waitFor(function () {
      var st = win.__PROOF_STATION__.getStats();
      return st.total === expectedCount && st.ready === expectedCount;
    }, 25000, 'URL 边界子页载入');
    return win;
  }

  async function runUrlClampCase() {
    var winHigh = await loadAppUrl('../index.html?count=99', 7);
    var SH = winHigh.__PROOF_STATION__;
    eq(SH.getOrder(), ['p1', 'p2', 'p3', 'p4', 'p5', 'p6', 'p7'], 'count=99 夹取为 7 且次序完整');
    eq(SH.getStats().extraNavs, 0, 'count=99 首次载入零额外导航');

    var winLow = await loadAppUrl('../index.html?count=1', 4);
    var SL = winLow.__PROOF_STATION__;
    eq(SL.getOrder(), ['p1', 'p2', 'p3', 'p4'], 'count=1 夹取为 4');
    eq(SL.getVisibleOrder(), SL.getOrder(), 'count=1 夹取后几何顺序一致');
    SL.clickAction('p4', 'front');
    eq(SL.getVisibleOrder()[0], 'p4', '夹取到 4 张后尾页提前仍生效');
    assertZeroNav(SL, 'URL 边界 count=1');
  }

  /* ---------- 运行器框架 ---------- */

  function renderCaseStart(c) {
    var el = document.createElement('div');
    el.className = 'case run';
    el.id = 'case-' + c.index;
    el.innerHTML = '<div class="case-head"><span class="case-badge">RUN</span>' +
      '<span class="case-name"></span><span class="case-meta"></span></div>' +
      '<p class="case-detail"></p>';
    el.querySelector('.case-name').textContent = c.name;
    casesEl.appendChild(el);
    c.el = el;
  }

  function renderCaseEnd(c, ok, error, durationMs, extra) {
    c.ok = ok;
    c.durationMs = durationMs;
    c.result = { name: c.name, ok: ok, durationMs: durationMs,
      assertions: globalAssertions - (c.assertionsBefore || 0),
      error: error ? String(error && error.message || error) : null, extra: extra || null };
    caseResults.push(c.result);
    if (c.el) {
      c.el.className = 'case ' + (ok ? 'ok' : 'fail');
      c.el.querySelector('.case-badge').textContent = ok ? 'PASS' : 'FAIL';
      c.el.querySelector('.case-meta').textContent = durationMs + 'ms';
      var detail = c.el.querySelector('.case-detail');
      if (ok) {
        detail.textContent = '断言 ' + c.result.assertions + ' 项通过' + (extra ? '；' + extra : '');
      } else {
        detail.textContent = (error && error.stack ? error.stack.split('\n').slice(0, 4).join('\n') : String(error));
      }
    }
  }

  async function runAll() {
    if (running) return;
    running = true;
    rerunBtn.disabled = true;
    casesEl.innerHTML = '';
    logEl.innerHTML = '';
    caseResults = [];
    globalAssertions = 0;
    summaryEl.className = 'running';
    summaryEl.textContent = '运行中…';
    window.__BROWSER_TEST_RESULT__ = null;

    var suiteDefs = [
      { name: '边界 min=4：尾页提前 + 45 步随机 + 压测 + 放大', fn: function () { return runCountSuite(4); } },
      { name: '正常 count=5：全链路 + 反复调整', fn: function () { return runCountSuite(5); } },
      { name: '正常 count=6：全链路 + 90 步随机 + 100 次压测 + 拖拽', fn: function () { return runCountSuite(6); } },
      { name: '边界 max=7：尾页提前 + 90 步随机 + 压测', fn: function () { return runCountSuite(7); } },
      { name: '子页数切换 4→7→6→4→7：次序保留与草稿隔离', fn: runCountSwitchCase },
      { name: '主台重载：草稿恢复到原子页 + 新会话零额外导航', fn: runReloadRecoveryCase },
      { name: 'URL 边界：count=99 夹到 7、count=1 夹到 4 后提页仍正确', fn: runUrlClampCase }
    ];

    var startedAt = Date.now();
    for (var i = 0; i < suiteDefs.length; i++) {
      var def = suiteDefs[i];
      var c = { index: i, name: def.name, assertionsBefore: globalAssertions };
      renderCaseStart(c);
      log('▶ ' + def.name, 'info');
      var t0 = performance.now();
      try {
        var extra = await def.fn();
        var ms = Math.round(performance.now() - t0);
        var extraText = extra && extra.burstMs != null ? ('压测 ' + extra.burstMs + 'ms / 随机 ' + extra.ops + ' 步') : '';
        renderCaseEnd(c, true, null, ms, extraText);
        log('✔ ' + def.name + ' (' + ms + 'ms)', 'ok');
      } catch (e) {
        var ms2 = Math.round(performance.now() - t0);
        renderCaseEnd(c, false, e, ms2);
        log('✘ ' + def.name + '：' + (e && e.message), 'bad');
        // 失败后仍继续运行其余用例，以便一次性暴露所有问题
      }
    }

    var passed = caseResults.filter(function (c) { return c.ok; }).length;
    var failed = caseResults.length - passed;
    var result = {
      finishedAt: new Date().toISOString(),
      durationMs: Date.now() - startedAt,
      total: caseResults.length,
      passed: passed,
      failed: failed,
      assertions: globalAssertions,
      cases: caseResults
    };
    window.__BROWSER_TEST_RESULT__ = result;
    document.title = 'BROWSER_TESTS ' + (failed === 0 ? 'PASS' : 'FAIL') + ' ' + passed + '/' + result.total;
    summaryEl.className = failed === 0 ? 'pass' : 'fail';
    summaryEl.textContent = (failed === 0 ? '全部通过' : '存在失败') +
      '：' + passed + '/' + result.total + ' 用例，' + globalAssertions + ' 项断言，耗时 ' + result.durationMs + 'ms';
    log('核验结束：' + summaryEl.textContent, failed === 0 ? 'ok' : 'bad');
    rerunBtn.disabled = false;
    running = false;
    // 供 CDP 轮询的显式完成标记
    window.__BROWSER_TEST_DONE__ = true;
  }

  rerunBtn.addEventListener('click', runAll);

  // 自动开始（脚本在页面末尾加载，DOM 已就绪）
  runAll().catch(function (e) {
    console.error('核验运行器致命错误', e);
    summaryEl.className = 'fail';
    summaryEl.textContent = '运行器致命错误：' + (e && e.message);
    window.__BROWSER_TEST_RESULT__ = {
      total: 0, passed: 0, failed: 1, assertions: globalAssertions,
      fatal: String(e && e.stack || e), cases: caseResults
    };
    window.__BROWSER_TEST_DONE__ = true;
  });
})();
