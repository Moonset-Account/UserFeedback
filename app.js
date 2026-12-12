/* ============================================================
 * 晨钟日报 · 阅读窗封面艺术指导控制器
 *
 * 关键约束（对应题面与公开样例）：
 *  1. 断点基于【阅读窗容器自身宽度】，不是浏览器视口宽度；
 *     容器宽 < 300 CSS px 使用红签竖裁版（20×32，正文 4096 B）；
 *     容器宽 >= 300 CSS px 使用绿签横跨版（80×20，正文 12288 B）。
 *  2. HTML 中 <img> 的默认 src 就是窄栏红签，解析期立即发起且只发起
 *     这一个封面请求；任何宽栏资源都不会在冷开时被预取/预加载。
 *  3. 切换时同步 width/height 属性与 aspect-ratio，比例盒始终预留，
 *     封面解码前后下方标题位移 <= 1 CSS px。
 *  4. 同一会话内窄→宽→折回，两张资源合计 4096 + 12288 = 16384 B，
 *     折回时窄图走本地缓存（服务端带 immutable 缓存头 / 304），
 *     不产生第二份完整响应正文。
 * ============================================================ */
(function () {
  'use strict';

  var BREAKPOINT_PX = 300;          // >= 300 即宽栏（CSS 惯例 min-width:300px）
  var MIN_WIDTH = 200;
  var MAX_WIDTH = 420;
  var BUDGET_LIMIT_BYTES = 16 * 1024; // 16 KiB

  var ASSETS = {
    narrow: {
      key: 'narrow',
      src: 'assets/cover-red-vertical-20x32.svg',
      width: 20,
      height: 32,
      bytes: 4096,
      badge: '窄栏 · 红签 20×32',
      readout: '红签竖裁版 20×32，封面正文 4096 B（4 KiB）',
      alt: '红色题签的竖裁封面，取景 20×32，按阅读窗容器宽度展示'
    },
    wide: {
      key: 'wide',
      src: 'assets/cover-green-horizontal-80x20.svg',
      width: 80,
      height: 20,
      bytes: 12288,
      badge: '宽栏 · 绿签 80×20',
      readout: '绿签横跨版 80×20，封面正文 12288 B（12 KiB）',
      alt: '绿色题签的横跨封面，取景 80×20，按阅读窗容器宽度展示'
    }
  };

  var win = document.getElementById('readingWindow');
  var frame = document.getElementById('coverFrame');
  var img = document.getElementById('coverImg');
  var readout = document.getElementById('widthReadout');
  var output = document.getElementById('widthOutput');
  var range = document.getElementById('widthRange');
  var foldBtn = document.getElementById('foldBack');
  var badge = document.getElementById('variantBadge');
  var budgetText = document.getElementById('budgetText');
  var budgetBar = document.getElementById('budgetBar');
  var handle = document.getElementById('resizeHandle');
  var widthButtons = Array.prototype.slice.call(document.querySelectorAll('.width-btn'));

  if (!win || !img) { return; }

  var params = new URLSearchParams(window.location.search);
  var queryWidth = Number(params.get('w') || params.get('width'));
  var initialWidth = Number.isFinite(queryWidth) && queryWidth >= MIN_WIDTH && queryWidth <= MAX_WIDTH
    ? Math.round(queryWidth)
    : 240;

  var state = {
    width: initialWidth,          // 控件设定的请求宽度
    containerWidth: initialWidth,// 实际边框盒宽度（可能被 max-width:100% 钳制）
    baseWidth: initialWidth,     // “折回原宽”的目标：首次完整呈现时的栏宽
    variant: 'narrow',
    breakpoint: BREAKPOINT_PX,
    budgetBytes: 0,
    changeCount: 0
  };

  /* ---------- 预算统计：按资源 URL 去重，读取 Resource Timing 正文大小 ---------- */
  function updateBudget() {
    var entries;
    try {
      entries = performance.getEntriesByType('resource').filter(function (e) {
        return e.name.indexOf('/assets/cover-') !== -1;
      });
    } catch (err) {
      entries = [];
    }
    var byUrl = {};
    entries.forEach(function (e) {
      // 同一 URL 只计一次完整正文（折回命中缓存时不会重复累计）
      if (!Object.prototype.hasOwnProperty.call(byUrl, e.name)) {
        byUrl[e.name] = e.encodedBodySize || e.transferSize || 0;
      }
    });
    var bytes = 0;
    Object.keys(byUrl).forEach(function (u) { bytes += byUrl[u]; });
    state.budgetBytes = bytes;
    if (budgetText) {
      budgetText.textContent =
        bytes + ' B / ' + BUDGET_LIMIT_BYTES + ' B（' +
        (bytes / 1024).toFixed(1) + ' / 16.0 KiB）';
    }
    if (budgetBar) {
      budgetBar.style.width = Math.min(100, (bytes / BUDGET_LIMIT_BYTES) * 100) + '%';
    }
  }

  /* ---------- 切换取景（仅在变体真正变化时更换 src） ---------- */
  function swapVariant(next) {
    var asset = ASSETS[next];
    if (!asset || state.variant === next) { return; }

    state.variant = next;
    state.changeCount += 1;

    win.setAttribute('data-variant', next);
    frame.setAttribute('data-variant', next);
    badge.setAttribute('data-variant', next);
    badge.textContent = asset.badge;

    // 同步固有尺寸与比例盒：布局在图片解码前就已正确预留
    img.setAttribute('width', String(asset.width));
    img.setAttribute('height', String(asset.height));
    img.style.aspectRatio = asset.width + ' / ' + asset.height;
    img.alt = asset.alt;

    if (img.getAttribute('src') !== asset.src) {
      img.src = asset.src;
    }

    readout.setAttribute('data-variant', next);
    readout.textContent =
      '栏宽 ' + Math.round(state.containerWidth) + 'px（' +
      (next === 'wide' ? '≥300' : '<300') + '）→ ' + asset.readout;

    window.dispatchEvent(new CustomEvent('cover:variantchange', {
      detail: {
        variant: next,
        width: state.containerWidth,
        asset: asset.key,
        src: asset.src,
        changeCount: state.changeCount
      }
    }));

    console.info('[cover] 切换取景 ->', next, asset.src, '栏宽', Math.round(state.containerWidth));
    window.requestAnimationFrame(updateBudget);
    window.setTimeout(updateBudget, 300);
  }

  /* ---------- 依据容器实际宽度判定变体 ---------- */
  function evaluate() {
    var rect = win.getBoundingClientRect();
    state.containerWidth = rect.width;
    var target = rect.width >= BREAKPOINT_PX ? 'wide' : 'narrow';

    //  readout 的宽度数字始终刷新（拖拽过程中也能看到实时栏宽）
    var asset = ASSETS[target];
    readout.setAttribute('data-variant', target);
    readout.textContent =
      '栏宽 ' + Math.round(rect.width) + 'px（' +
      (target === 'wide' ? '≥300，越过断点' : '<300，窄栏') + '）→ ' + asset.readout;

    if (target !== state.variant) {
      swapVariant(target);
    }
    updateBudget();
  }

  /* ---------- 设置栏宽（控件 / API / 拖拽统一入口） ---------- */
  function clampWidth(px) {
    var n = Math.round(Number(px));
    if (!Number.isFinite(n)) { n = initialWidth; }
    return Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, n));
  }

  function applyWidth(px, source) {
    state.width = clampWidth(px);
    win.style.width = state.width + 'px';
    if (range) { range.value = String(state.width); }
    if (output) { output.textContent = String(state.width); }
    widthButtons.forEach(function (btn) {
      btn.setAttribute('aria-pressed', String(Number(btn.getAttribute('data-width')) === state.width));
    });
    evaluate();
    return state.width;
  }

  /* ---------- 控件绑定 ---------- */
  widthButtons.forEach(function (btn) {
    btn.addEventListener('click', function () {
      applyWidth(Number(btn.getAttribute('data-width')), 'preset');
    });
  });

  if (range) {
    range.addEventListener('input', function () {
      applyWidth(Number(range.value), 'range');
    });
  }

  if (foldBtn) {
    foldBtn.addEventListener('click', function () {
      applyWidth(state.baseWidth, 'fold');
    });
  }

  /* 右缘握柄：指针拖拽 */
  var dragging = false;
  var dragStartX = 0;
  var dragStartWidth = initialWidth;

  if (handle) {
    handle.addEventListener('pointerdown', function (e) {
      if (typeof e.button === 'number' && e.button !== 0) { return; }
      dragging = true;
      dragStartX = e.clientX;
      dragStartWidth = state.width;
      handle.classList.add('is-dragging');
      try { handle.setPointerCapture(e.pointerId); } catch (err) { /* 旧浏览器忽略 */ }
      e.preventDefault();
    });

    handle.addEventListener('pointermove', function (e) {
      if (!dragging) { return; }
      var next = dragStartWidth + (e.clientX - dragStartX);
      applyWidth(next, 'drag');
    });

    function endDrag(e) {
      if (!dragging) { return; }
      dragging = false;
      handle.classList.remove('is-dragging');
      try { handle.releasePointerCapture(e.pointerId); } catch (err) { /* noop */ }
    }
    handle.addEventListener('pointerup', endDrag);
    handle.addEventListener('pointercancel', endDrag);

    /* 键盘可达性：方向键 ±1，Shift+方向键 ±10 */
    handle.addEventListener('keydown', function (e) {
      var step = e.shiftKey ? 10 : 1;
      var next = state.width;
      switch (e.key) {
        case 'ArrowRight':
        case 'ArrowUp': next += step; break;
        case 'ArrowLeft':
        case 'ArrowDown': next -= step; break;
        case 'Home': next = MIN_WIDTH; break;
        case 'End': next = MAX_WIDTH; break;
        default: return;
      }
      e.preventDefault();
      applyWidth(next, 'keyboard');
    });
  }

  /* ---------- 容器尺寸观察：侧栏伸缩 / 视口变化 / 样式加载后都重新判定 ---------- */
  if (typeof ResizeObserver === 'function') {
    var ro = new ResizeObserver(function () { evaluate(); });
    ro.observe(win);
  }
  window.addEventListener('resize', evaluate);
  window.addEventListener('load', function () { evaluate(); updateBudget(); });

  // 图片加载完成后再统计一次 Resource Timing
  if (img.complete) {
    window.setTimeout(updateBudget, 0);
  } else {
    img.addEventListener('load', updateBudget);
    img.addEventListener('error', function () {
      console.error('[cover] 封面资源加载失败：', img.getAttribute('src'));
    });
  }

  /* ---------- 初始化（支持 ?w=280 等公开样例初宽） ---------- */
  applyWidth(initialWidth, 'init');

  /* ---------- 供自动化核验 / 外部脚本使用的稳定钩子 ---------- */
  window.readingWindow = {
    setWidth: function (px) { return applyWidth(px, 'api'); },
    getState: function () {
      return {
        width: state.width,
        containerWidth: state.containerWidth,
        baseWidth: state.baseWidth,
        variant: state.variant,
        breakpoint: BREAKPOINT_PX,
        changeCount: state.changeCount,
        budgetBytes: state.budgetBytes,
        src: img.getAttribute('src'),
        naturalWidth: img.naturalWidth,
        naturalHeight: img.naturalHeight,
        complete: img.complete
      };
    },
    breakpoint: BREAKPOINT_PX,
    assets: ASSETS
  };
  window.__cover = window.readingWindow;

  console.info('[cover] reading-window ready', window.readingWindow.getState());
})();
