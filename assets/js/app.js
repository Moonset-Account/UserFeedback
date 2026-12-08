/*
 * 移动端产品示意图说明页
 *
 * 核心策略（对应题面验收点）：
 * 1. 32 个产品的选择按钮只含文字，列表本身不放任何 <img>，
 *    因此未被选中/查看的产品不会产生任何图片请求。
 * 2. 只有在某个产品进入查看器时，才为当前规格（缩略态 96 / 放大态 384）
 *    创建一个真实的 HTMLImageElement 并设置一次 src，由真实浏览器解码。
 * 3. 以 `pid@size` 为键缓存“同一个已解码 img 节点”。再次打开同一商品同一规格时
 *    只是把该节点重新挂到舞台（replaceChildren），不会重新设置 src、不会再次传输；
 *    放大/缩小只是在两个已缓存节点之间切换，像素保持不变。
 */
(function () {
  'use strict';

  var PRODUCTS = window.PRODUCTS || [];
  var SIZE_THUMB = 96;
  var SIZE_LARGE = 384;

  var listEl = document.getElementById('product-list');
  var stageEl = document.getElementById('stage');
  var nameEl = document.getElementById('current-name');
  var specEl = document.getElementById('current-spec');
  var toggleBtn = document.getElementById('zoom-toggle');
  var prevBtn = document.getElementById('prev-btn');
  var nextBtn = document.getElementById('next-btn');
  var positionEl = document.getElementById('position');
  var statusEl = document.getElementById('load-status');
  var statSpecsEl = document.getElementById('stat-specs');
  var statProductsEl = document.getElementById('stat-products');

  /** 当前查看状态：pid + 模式（thumb=96 / large=384） */
  var state = { pid: PRODUCTS.length ? PRODUCTS[0].id : null, mode: 'thumb' };
  /** key pid@size -> { pid, size, url, el, ready } 每个规格至多一个 Image、一次 src */
  var cache = new Map();
  /** 已查看过的产品 id（仅用于界面标记与统计，不参与加载决策） */
  var viewed = new Set();
  var currentEntry = null;
  var renderSeq = 0;

  /* ---------------- 像素指纹（供真实浏览器测试核验） ---------------- */
  var CRC_TABLE = (function () {
    var table = [];
    for (var n = 0; n < 256; n++) {
      var c = n;
      for (var k = 0; k < 8; k++) {
        c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
      }
      table[n] = c >>> 0;
    }
    return table;
  })();

  function crc32Bytes(bytes) {
    var crc = 0xFFFFFFFF;
    for (var i = 0; i < bytes.length; i++) {
      crc = CRC_TABLE[(crc ^ bytes[i]) & 0xFF] ^ (crc >>> 8);
    }
    return (crc ^ 0xFFFFFFFF) >>> 0;
  }

  /** 把已解码图片按其自然像素尺寸画到 canvas，返回 RGBA 的 CRC32（十六进制） */
  function crcImage(img) {
    if (!img || !img.naturalWidth || !img.naturalHeight) return null;
    var canvas = document.createElement('canvas');
    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
    var ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    var data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
    return crc32Bytes(data).toString(16).padStart(8, '0');
  }

  /* ---------------- 按需加载与节点缓存 ---------------- */
  function sizeForMode(mode) {
    return mode === 'large' ? SIZE_LARGE : SIZE_THUMB;
  }

  function urlFor(pid, size) {
    return 'assets/img/' + pid + '-w' + size + '.svg';
  }

  function getShot(pid, size) {
    var key = pid + '@' + size;
    var existing = cache.get(key);
    if (existing) return existing;

    var el = document.createElement('img');
    el.className = 'shot shot-' + size;
    el.setAttribute('data-shot-key', key);
    el.alt = ''; // alt 在 render 时按产品名补全
    el.decoding = 'async';
    // 注意：src 只在创建时赋值这一次；之后复用同一节点，绝不重复请求
    var url = urlFor(pid, size);

    var ready = new Promise(function (resolve) {
      el.addEventListener('load', function () {
        if (typeof el.decode === 'function') {
          el.decode().then(
            function () { resolve({ ok: true }); },
            function () { resolve({ ok: true }); }
          );
        } else {
          resolve({ ok: true });
        }
      }, { once: true });
      el.addEventListener('error', function () {
        resolve({ ok: false });
      }, { once: true });
    });

    var entry = { key: key, pid: pid, size: size, url: url, el: el, ready: ready };
    cache.set(key, entry);
    el.src = url; // 唯一一次网络请求触发点
    return entry;
  }

  function productIndex(pid) {
    for (var i = 0; i < PRODUCTS.length; i++) {
      if (PRODUCTS[i].id === pid) return i;
    }
    return -1;
  }

  /* ---------------- 渲染 ---------------- */
  function render() {
    if (!state.pid) return;
    var seq = ++renderSeq;
    var size = sizeForMode(state.mode);
    var entry = getShot(state.pid, size);
    currentEntry = entry;

    // 复用同一个已解码节点：移动 DOM 节点不会重新解码/请求
    stageEl.replaceChildren(entry.el);
    stageEl.setAttribute('data-pid', state.pid);
    stageEl.setAttribute('data-size', String(size));

    var product = PRODUCTS[productIndex(state.pid)] || { name: state.pid };
    entry.el.alt = product.name + ' 商品示意图 ' + size + ' 像素宽';

    nameEl.textContent = product.name;
    specEl.textContent = state.mode === 'large'
      ? '放大态 · 384px 原图（解码 ' + SIZE_LARGE + 'px）'
      : '缩略态 · 96px 原图（解码 ' + SIZE_THUMB + 'px）';

    toggleBtn.textContent = state.mode === 'large' ? '缩小为 96px' : '放大查看 384px';
    toggleBtn.setAttribute('aria-pressed', state.mode === 'large' ? 'true' : 'false');
    toggleBtn.dataset.mode = state.mode;

    var idx = productIndex(state.pid);
    positionEl.textContent = (idx + 1) + ' / ' + PRODUCTS.length;
    prevBtn.disabled = idx <= 0;
    nextBtn.disabled = idx >= PRODUCTS.length - 1;

    document.body.dataset.currentPid = state.pid;
    viewed.add(state.pid);

    var buttons = listEl.querySelectorAll('.product-option');
    for (var i = 0; i < buttons.length; i++) {
      var btn = buttons[i];
      var active = btn.dataset.pid === state.pid;
      btn.classList.toggle('is-active', active);
      btn.classList.toggle('is-viewed', viewed.has(btn.dataset.pid));
      btn.setAttribute('aria-current', active ? 'true' : 'false');
    }

    statSpecsEl.textContent = String(cache.size);
    statProductsEl.textContent = String(viewed.size);

    statusEl.textContent = '正在解码 ' + entry.url + ' …';
    entry.ready.then(function (result) {
      if (seq !== renderSeq) return; // 已被更新的选择取代，状态行归新渲染负责
      if (result.ok && entry.el.naturalWidth === size) {
        statusEl.textContent = '已显示 ' + entry.url +
          ' · 真实解码尺寸 ' + entry.el.naturalWidth + '×' + entry.el.naturalHeight;
      } else if (!result.ok) {
        statusEl.textContent = '示意图加载失败：' + entry.url;
      } else {
        statusEl.textContent = '尺寸异常：' + entry.url +
          ' naturalWidth=' + entry.el.naturalWidth;
      }
    });
  }

  function select(pid) {
    if (productIndex(pid) < 0) return; // 边界：非法 id 忽略
    state.pid = pid;
    render();
  }

  function toggleZoom() {
    state.mode = state.mode === 'large' ? 'thumb' : 'large';
    render();
  }

  function step(delta) {
    var idx = productIndex(state.pid);
    var next = idx + delta;
    if (next < 0 || next >= PRODUCTS.length) return; // 边界：两端不循环
    select(PRODUCTS[next].id);
  }

  /* ---------------- 构建 32 个纯文字选择按钮 ---------------- */
  function buildList() {
    var frag = document.createDocumentFragment();
    PRODUCTS.forEach(function (p) {
      var li = document.createElement('li');
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'product-option';
      btn.dataset.pid = p.id;
      btn.style.setProperty('--c', p.color);
      btn.setAttribute('aria-label', '选择' + p.name + '，提供 96px 与 384px 示意图');

      var chip = document.createElement('span');
      chip.className = 'num-chip';
      chip.textContent = String(p.index);

      var text = document.createElement('span');
      text.className = 'opt-text';
      var name = document.createElement('span');
      name.className = 'opt-name';
      name.textContent = p.name;
      var spec = document.createElement('span');
      spec.className = 'opt-spec';
      spec.textContent = '96px 缩略 · 384px 放大';
      text.appendChild(name);
      text.appendChild(spec);

      var mark = document.createElement('span');
      mark.className = 'viewed-mark';
      mark.setAttribute('aria-hidden', 'true');
      mark.textContent = '✓';

      btn.appendChild(chip);
      btn.appendChild(text);
      btn.appendChild(mark);
      li.appendChild(btn);
      frag.appendChild(li);
    });
    listEl.appendChild(frag);
  }

  /* ---------------- 事件 ---------------- */
  listEl.addEventListener('click', function (event) {
    var btn = event.target.closest ? event.target.closest('.product-option') : null;
    if (btn && listEl.contains(btn)) select(btn.dataset.pid);
  });
  toggleBtn.addEventListener('click', toggleZoom);
  prevBtn.addEventListener('click', function () { step(-1); });
  nextBtn.addEventListener('click', function () { step(1); });

  // 键盘快捷键：左右方向键切换产品，Enter/空格由按钮原生处理；z 切换缩放
  document.addEventListener('keydown', function (event) {
    if (event.target && /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName)) return;
    if (event.key === 'ArrowLeft') { step(-1); }
    else if (event.key === 'ArrowRight') { step(1); }
    else if (event.key === 'z' || event.key === 'Z') { toggleZoom(); }
  });

  /* ---------------- 初始首张：p01 缩略态（真实解码 96px） ---------------- */
  buildList();
  render();

  /* ---------------- 测试/核验钩子（只读为主，供真实浏览器测试调用） ---------------- */
  window.__APP__ = {
    version: 1,
    getState: function () {
      var idx = productIndex(state.pid);
      return {
        pid: state.pid,
        index: idx + 1,
        mode: state.mode,
        cacheKeys: Array.from(cache.keys()),
        requestedUrls: Array.from(cache.values()).map(function (e) { return e.url; }),
        viewed: Array.from(viewed),
        productCount: PRODUCTS.length
      };
    },
    currentInfo: function () {
      if (!currentEntry || !currentEntry.el) return null;
      var el = currentEntry.el;
      var rect = el.getBoundingClientRect();
      return {
        pid: currentEntry.pid,
        size: currentEntry.size,
        url: currentEntry.url,
        naturalWidth: el.naturalWidth,
        naturalHeight: el.naturalHeight,
        complete: el.complete,
        rectWidth: rect.width,
        rectHeight: rect.height
      };
    },
    waitForCurrent: function () {
      return currentEntry ? currentEntry.ready.then(function () { return true; })
        : Promise.resolve(false);
    },
    waitForAll: function () {
      return Promise.all(Array.from(cache.values()).map(function (e) { return e.ready; }))
        .then(function () { return true; });
    },
    crcCurrent: function () { return currentEntry ? crcImage(currentEntry.el) : null; },
    crcOf: function (pid, size) {
      var entry = cache.get(pid + '@' + size);
      return entry ? crcImage(entry.el) : null;
    },
    select: select,
    toggleZoom: toggleZoom,
    step: step
  };
})();
