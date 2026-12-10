/*!
 * 3×2 六色版辊 · 相位平铺核验台
 *
 * 关键约束的落地方式：
 *  - 输出画布每次（原点 / 尺寸 / 素材变更后）只提交一次绘制：
 *    用 tile-core 算出整帧 RGBA 字节，经一次 outputCtx.putImageData 提交。
 *  - 随后立即用 outputCtx.getImageData 读回整行（以及整帧）的“最终 RGBA”，
 *    页面上的 JSON、逐像素卡片、矩阵与检查器全部以画布读回值为准。
 *  - 对输出画布上下文的全部绘制方法安装计数探针，UI 与 window.TileRoller
 *    都可独立复核“换原点后绘制操作 ≤ 1”。
 *  - 3×2 原始素材在另一个 material-canvas 上生成（一次 putImageData），
 *    按题面约定不计入输出画布次数。
 */
(function () {
  'use strict';

  var Core = window.TileCore;
  if (!Core) {
    var banner = document.getElementById('error-banner');
    if (banner) { banner.hidden = false; banner.textContent = 'tile-core.js 未能加载，应用无法初始化。'; }
    return;
  }

  function $(id) { return document.getElementById(id); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
  function clampInt(v, min, max, fallback) { return Core.normalizeInt(v, min, max, fallback); }
  function rgbCss(r, g, b) { return 'rgb(' + r + ',' + g + ',' + b + ')'; }
  function fmtReds(pixels) { return '[' + pixels.slice(0, 3).map(function (p) { return p[0]; }).join(', ') + ']'; }

  var state = {
    ox: -2,
    oy: 1,
    width: 12,
    height: 4,
    row: 0,
    reds: Core.DEFAULT_REDS.slice(),
    zoom: null, // null => 按宽度自适应
    showGrid: true,
    showSeams: true,
    selected: { x: 0, y: 0 },
    lastRenderPaintCalls: 0,
    lastPaintMs: 0
  };

  var els = {
    banner: $('error-banner'),
    originX: $('origin-x'), originY: $('origin-y'),
    originXRange: $('origin-x-range'), originYRange: $('origin-y-range'),
    width: $('width'), height: $('height'),
    widthRange: $('width-range'), heightRange: $('height-range'),
    rowSelect: $('row-select'),
    materialEditor: $('material-editor'),
    materialCanvas: $('material-canvas'),
    outputCanvas: $('output-canvas'),
    outputWrap: $('output-wrap'),
    overlay: $('overlay-layer'),
    seamLegend: $('seam-legend'),
    canvasSizeLabel: $('canvas-size-label'),
    firstThreeReds: $('first-three-reds'),
    rowReadoutY: $('row-readout-y'),
    rowRgbaJson: $('row-rgba-json'),
    pixelCount: $('pixel-count'),
    rowPixels: $('row-pixels'),
    frameGrid: $('frame-grid'),
    inspector: $('inspector'),
    badgeReadback: $('badge-readback'),
    badgeDraw: $('badge-draw'),
    badgePhase: $('badge-phase'),
    perfLine: $('perf-line'),
    appStatus: $('app-status'),
    toggleGrid: $('toggle-grid'),
    toggleSeams: $('toggle-seams'),
    downloadRow: $('download-row')
  };

  var materialCtx = els.materialCanvas.getContext('2d');
  var outputCtx = els.outputCanvas.getContext('2d');

  /* ---------------- 输出画布绘制调用探针（独立计数） ---------------- */
  var PAINT_METHODS = ['putImageData', 'drawImage', 'fillRect', 'strokeRect', 'fillText', 'strokeText'];
  var spy = { counts: {}, total: 0, batchStart: 0, lastOriginBatchCalls: null };

  function installPaintSpy(ctx) {
    PAINT_METHODS.forEach(function (m) {
      var current = ctx[m];
      if (current && current.__tileRollerSpy) return; // 幂等
      var native = current;
      var wrapped = function () {
        spy.counts[m] = (spy.counts[m] || 0) + 1;
        spy.total += 1;
        return native.apply(this, arguments);
      };
      wrapped.__tileRollerSpy = true;
      ctx[m] = wrapped;
    });
  }
  installPaintSpy(outputCtx);

  /* ---------------- 画布读回数据 ---------------- */
  var frameReadback = null; // { width, height, data: Uint8ClampedArray }
  var rowPixels = [];       // 所选行 [[r,g,b,a], ...]，来自 getImageData
  var lastSelfCheck = { match: false, checkedPixels: 0, mismatches: 0 };

  function readRowFromCanvas(y) {
    var image = outputCtx.getImageData(0, y, state.width, 1);
    var d = image.data;
    var out = new Array(state.width);
    for (var x = 0; x < state.width; x++) {
      out[x] = [d[x * 4], d[x * 4 + 1], d[x * 4 + 2], d[x * 4 + 3]];
    }
    return out;
  }

  /**
   * 唯一的输出画布绘制入口：一次 putImageData 提交整帧。
   * 之后所有展示数据都来自 getImageData 的真实读回。
   */
  function paintCanvas() {
    var t0 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();

    if (els.outputCanvas.width !== state.width) els.outputCanvas.width = state.width;
    if (els.outputCanvas.height !== state.height) els.outputCanvas.height = state.height;

    var expectedBytes = Core.buildFrameBytes(state.reds, state.ox, state.oy, state.width, state.height);
    var imageData = outputCtx.createImageData(state.width, state.height);
    imageData.data.set(expectedBytes);

    outputCtx.putImageData(imageData, 0, 0); // ← 每次渲染对输出画布的唯一绘制提交

    var full = outputCtx.getImageData(0, 0, state.width, state.height);
    frameReadback = { width: state.width, height: state.height, data: full.data };

    state.row = clampInt(state.row, 0, state.height - 1, 0);
    rowPixels = readRowFromCanvas(state.row);

    // 独立比对：画布读回字节 vs 相位模型期望字节（逐像素 RGBA）。
    var mismatches = 0;
    for (var i = 0; i < expectedBytes.length; i++) {
      if (full.data[i] !== expectedBytes[i]) { mismatches++; }
    }
    lastSelfCheck = {
      match: mismatches === 0,
      checkedPixels: state.width * state.height,
      mismatches: mismatches
    };

    var t1 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
    state.lastPaintMs = t1 - t0;
  }

  /* ---------------- 素材画布（原始六色，不计入输出次数） ---------------- */
  function paintMaterial() {
    var img = materialCtx.createImageData(Core.COLS, Core.ROWS);
    for (var i = 0; i < Core.CELL_COUNT; i++) {
      var p = i * 4;
      img.data[p] = state.reds[i];
      img.data[p + 1] = 0;
      img.data[p + 2] = 0;
      img.data[p + 3] = Core.ALPHA;
    }
    materialCtx.putImageData(img, 0, 0);
  }

  function renderMaterialEditor() {
    els.materialEditor.innerHTML = state.reds.map(function (v, i) {
      var rowLabel = i < Core.COLS ? '第0行' : '第1行';
      var col = i % Core.COLS;
      return '' +
        '<div class="material-cell" data-i="' + i + '">' +
          '<span class="cell-pos">' + rowLabel + ' · col ' + col + ' · #' + i + '</span>' +
          '<span class="swatch" data-swatch="' + i + '" style="background:' + rgbCss(v, 0, 0) + '"></span>' +
          '<input type="number" min="0" max="255" step="1" value="' + v + '" class="red-input" ' +
            'data-i="' + i + '" aria-label="素材格 ' + i + '（' + rowLabel + ' 第 ' + col + ' 列）红度" />' +
        '</div>';
    }).join('');
  }

  /* ---------------- DOM 渲染 ---------------- */
  function fitScale() {
    // 让默认显示宽度接近 620 CSS px，同时把单像素放大倍数限制在 2..24。
    return Math.max(2, Math.min(24, Math.floor(620 / state.width)));
  }

  function syncStageGeometry() {
    var scale = state.zoom == null ? fitScale() : state.zoom;
    els.outputCanvas.style.width = (state.width * scale) + 'px';
    els.outputCanvas.style.height = (state.height * scale) + 'px';
    els.canvasSizeLabel.textContent = state.width + ' × ' + state.height;
    return scale;
  }

  function renderOverlays() {
    var scale = syncStageGeometry();
    var html = '';

    if (state.showGrid) {
      for (var x = 1; x < state.width; x++) {
        html += '<span class="grid-line-v" style="left:' + (x * scale) + 'px"></span>';
      }
      for (var y = 1; y < state.height; y++) {
        html += '<span class="grid-line-h" style="top:' + (y * scale) + 'px"></span>';
      }
    }

    if (state.showSeams) {
      var vSeams = Core.seamPositions(state.ox, Core.COLS, state.width);
      var hSeams = Core.seamPositions(state.oy, Core.ROWS, state.height);
      vSeams.forEach(function (b) {
        html += '<span class="seam-line-v" style="left:' + (b * scale) + 'px"></span>';
      });
      hSeams.forEach(function (b) {
        html += '<span class="seam-line-h" style="top:' + (b * scale) + 'px"></span>';
      });
      // 标注最靠近原点左侧/上方的第一条内部接缝，直接对应样例的跨缝相位。
      // 两个标签分置顶部（纵缝）与左下角（横缝），避免在首个接缝交点重叠。
      var firstV = vSeams.filter(function (b) { return b > 0 && b < state.width; })[0];
      if (firstV != null) {
        html += '<span class="seam-tag" style="left:' + (firstV * scale + 4) + 'px;top:3px;transform:none">接缝 x=' + firstV + '</span>';
      }
      var firstH = hSeams.filter(function (b) { return b > 0 && b < state.height; })[0];
      if (firstH != null) {
        html += '<span class="seam-tag" style="left:3px;bottom:3px;transform:none">接缝 y=' + firstH + '</span>';
      }

      var vText = vSeams.slice(0, 12).join(', ') + (vSeams.length > 12 ? ', …' : '');
      var hText = hSeams.slice(0, 8).join(', ') + (hSeams.length > 8 ? ', …' : '');
      els.seamLegend.innerHTML =
        '<span class="legend-item"><span class="legend-swatch"></span>素材接缝（相位边界）</span>' +
        '<span class="legend-item mono">纵向边界 x ∈ [' + vText + ']</span>' +
        '<span class="legend-item mono">横向边界 y ∈ [' + hText + ']</span>';
    } else {
      els.seamLegend.textContent = '接缝线已隐藏';
    }

    els.overlay.innerHTML = html;
  }

  function renderReadout() {
    els.rowRgbaJson.textContent = JSON.stringify(rowPixels);
    els.firstThreeReds.textContent = fmtReds(rowPixels);
    els.rowReadoutY.textContent = 'y=' + state.row;
    els.pixelCount.textContent = String(state.width);
  }

  function renderRowCards() {
    var y = state.row;
    var html = rowPixels.map(function (rgba, x) {
      var tc = Core.tileCoord(x, y, state.ox, state.oy);
      var selected = state.selected.x === x && state.selected.y === y ? ' is-selected' : '';
      return '' +
        '<button type="button" class="pixel-card' + selected + '" data-x="' + x + '" data-y="' + y + '" ' +
          'data-rgba="' + rgba[0] + ',' + rgba[1] + ',' + rgba[2] + ',' + rgba[3] + '" ' +
          'aria-label="输出像素 x=' + x + ', y=' + y + '，RGBA ' + rgba.join(',') + '，素材相位列 ' + tc.col + ' 行 ' + tc.row + '">' +
          '<span class="pixel-chip" style="background:' + rgbCss(rgba[0], rgba[1], rgba[2]) + '"></span>' +
          '<span class="pixel-meta">' +
            '<b>x=' + x + ' · y=' + y + '</b><br>' +
            '相位 (col=' + tc.col + ', row=' + tc.row + ')<br>' +
            '<code class="pixel-rgba">RGBA ' + rgba.join(',') + '</code>' +
          '</span>' +
        '</button>';
    }).join('');
    els.rowPixels.innerHTML = html;
  }

  function renderFrameGrid() {
    var W = state.width, H = state.height;
    els.frameGrid.style.gridTemplateColumns = 'repeat(' + W + ', 22px)';
    var html = '';
    for (var y = 0; y < H; y++) {
      for (var x = 0; x < W; x++) {
        var i = (y * W + x) * 4;
        var r = frameReadback.data[i], g = frameReadback.data[i + 1], b = frameReadback.data[i + 2], a = frameReadback.data[i + 3];
        var tc = Core.tileCoord(x, y, state.ox, state.oy);
        var selected = state.selected.x === x && state.selected.y === y ? ' is-selected' : '';
        var title = '(' + x + ',' + y + ') → 素材(' + tc.col + ',' + tc.row + ') RGBA(' + r + ',' + g + ',' + b + ',' + a + ')';
        html += '<button type="button" class="frame-cell' + selected + '" data-x="' + x + '" data-y="' + y + '" ' +
          'title="' + title + '" aria-label="' + title + '" style="background:' + rgbCss(r, g, b) + '"></button>';
      }
    }
    els.frameGrid.innerHTML = html;
  }

  function renderInspector() {
    var x = state.selected.x, y = state.selected.y;
    if (x < 0 || x >= state.width || y < 0 || y >= state.height || !frameReadback) {
      els.inspector.innerHTML = '<p class="hint">点击输出画布、逐像素卡片或整帧矩阵中的任一像素。</p>';
      return;
    }
    var i = (y * state.width + x) * 4;
    var read = [frameReadback.data[i], frameReadback.data[i + 1], frameReadback.data[i + 2], frameReadback.data[i + 3]];
    var tc = Core.tileCoord(x, y, state.ox, state.oy);
    var expected = Core.materialRGBA(state.reds, tc.row * Core.COLS + tc.col);
    var match = read.every(function (v, k) { return v === expected[k]; });
    els.inspector.innerHTML =
      '<div class="inspector-grid">' +
        '<div class="inspector-item"><div class="k">画布像素</div>' +
          '<div style="display:flex;align-items:center;gap:10px;margin-top:4px">' +
            '<span class="inspector-swatch" style="background:' + rgbCss(read[0], read[1], read[2]) + '"></span>' +
            '<span class="v">(' + x + ', ' + y + ')</span>' +
          '</div></div>' +
        '<div class="inspector-item"><div class="k">映射到素材格</div><div class="v">col=' + tc.col + ', row=' + tc.row +
          '（索引 ' + (tc.row * Core.COLS + tc.col) + '）</div></div>' +
        '<div class="inspector-item"><div class="k">画布读回 RGBA</div><div class="v">' + read.join(', ') + '</div></div>' +
        '<div class="inspector-item"><div class="k">相位模型期望 RGBA</div><div class="v">' + expected.join(', ') + '</div></div>' +
        '<div class="inspector-item"><div class="k">逐项比对</div><div class="v ' + (match ? 'match-yes' : 'match-no') + '">' +
          (match ? '✓ 完全一致' : '✗ 不一致') + '</div></div>' +
      '</div>';
  }

  function updateBadges() {
    if (lastSelfCheck.match) {
      els.badgeReadback.className = 'badge badge-ok';
      els.badgeReadback.textContent = '画布读回一致 · ' + lastSelfCheck.checkedPixels + ' 像素';
      els.badgePhase.className = 'badge badge-ok';
      els.badgePhase.textContent = '全帧相位校验通过（' + state.width + '×' + state.height + '）';
    } else {
      els.badgeReadback.className = 'badge badge-err';
      els.badgeReadback.textContent = '读回与模型不一致 · ' + lastSelfCheck.mismatches + ' 字节';
      els.badgePhase.className = 'badge badge-err';
      els.badgePhase.textContent = '相位校验失败';
    }

    var batch = spy.lastOriginBatchCalls;
    if (batch == null) {
      els.badgeDraw.className = 'badge badge-muted';
      els.badgeDraw.textContent = '初始渲染输出绘制 ' + state.lastRenderPaintCalls + ' 次';
    } else if (batch <= 1 && state.lastRenderPaintCalls <= 1) {
      els.badgeDraw.className = 'badge badge-ok';
      els.badgeDraw.textContent = '换原点后输出绘制 ' + batch + ' 次 / 上限 1';
    } else {
      els.badgeDraw.className = 'badge badge-err';
      els.badgeDraw.textContent = '输出绘制 ' + batch + ' 次，超过上限 1';
    }
    els.badgeDraw.title = '输出画布绘制方法计数：' + JSON.stringify(spy.counts) + '；累计 ' + spy.total + ' 次';

    els.perfLine.textContent = '提交+读回 ' + state.lastPaintMs.toFixed(2) + ' ms';
    els.appStatus.textContent = '就绪：origin=(' + state.ox + ',' + state.oy + ')，W=' + state.width +
      '，H=' + state.height + '，核验行 y=' + state.row + '；已对 #output-canvas 调用 getImageData 读回整行 ' +
      state.width + ' 个 RGBA。';
  }

  function renderAll() {
    var mark = spy.total;
    paintCanvas();
    state.lastRenderPaintCalls = spy.total - mark;
    renderOverlays();
    renderReadout();
    renderRowCards();
    renderFrameGrid();
    renderInspector();
    updateBadges();
  }

  /* ---------------- 控件同步与事件 ---------------- */
  function syncOriginInputs() {
    els.originX.value = String(state.ox);
    els.originY.value = String(state.oy);
    els.originXRange.value = String(clampInt(state.ox, -24, 24, -2));
    els.originYRange.value = String(clampInt(state.oy, -24, 24, 1));
  }

  function syncSizeInputs() {
    els.width.value = String(state.width);
    els.height.value = String(state.height);
    els.widthRange.value = String(state.width);
    els.heightRange.value = String(state.height);
  }

  function populateRowSelect() {
    var prev = state.row;
    els.rowSelect.innerHTML = Array.from({ length: state.height }, function (_, y) {
      return '<option value="' + y + '">y = ' + y + (y === 0 ? '（首行 / 样例行）' : '') + '</option>';
    }).join('');
    state.row = clampInt(prev, 0, state.height - 1, 0);
    els.rowSelect.value = String(state.row);
  }

  /** 换原点的统一提交点：恰好触发一次 renderAll（内部一次输出绘制）。 */
  function commitOrigin(ox, oy) {
    state.ox = Core.normalizeOriginX(ox);
    state.oy = Core.normalizeOriginY(oy);
    syncOriginInputs();
    state.selected = { x: Math.min(state.selected.x, state.width - 1), y: Math.min(state.selected.y, state.height - 1) };
    spy.batchStart = spy.total;
    renderAll();
    spy.lastOriginBatchCalls = spy.total - spy.batchStart;
    updateBadges();
    return getDrawBudget();
  }

  function setWidth(w) {
    state.width = Core.normalizeWidth(w);
    syncSizeInputs();
    populateRowSelect();
    renderAll();
    return getState();
  }

  function setHeight(h) {
    state.height = Core.normalizeHeight(h);
    syncSizeInputs();
    populateRowSelect();
    renderAll();
    return getState();
  }

  function changeRow(y) {
    state.row = clampInt(y, 0, state.height - 1, 0);
    els.rowSelect.value = String(state.row);
    rowPixels = readRowFromCanvas(state.row); // 只读，不产生绘制
    renderReadout();
    renderRowCards();
    renderInspector();
    updateBadges();
  }

  function setMaterialRed(index, value) {
    index = clampInt(index, 0, Core.CELL_COUNT - 1, 0);
    state.reds[index] = Core.normalizeRed(value);
    var input = els.materialEditor.querySelector('.red-input[data-i="' + index + '"]');
    if (input) input.value = String(state.reds[index]);
    var swatch = els.materialEditor.querySelector('.swatch[data-swatch="' + index + '"]');
    if (swatch) swatch.style.background = rgbCss(state.reds[index], 0, 0);
    paintMaterial();
    renderAll();
    return getState();
  }

  function resetSample() {
    state.ox = -2;
    state.oy = 1;
    state.width = 12;
    state.height = 4;
    state.row = 0;
    state.reds = Core.DEFAULT_REDS.slice();
    state.zoom = null;
    state.showGrid = true;
    state.showSeams = true;
    state.selected = { x: 0, y: 0 };
    els.toggleGrid.checked = true;
    els.toggleSeams.checked = true;
    $$('.zoom-btn').forEach(function (b) { b.classList.remove('is-active'); });
    renderMaterialEditor();
    paintMaterial();
    syncOriginInputs();
    syncSizeInputs();
    populateRowSelect();
    spy.batchStart = spy.total;
    renderAll();
    spy.lastOriginBatchCalls = spy.total - spy.batchStart;
    updateBadges();
    return getState();
  }

  function selectPixel(x, y) {
    state.selected = { x: x, y: y };
    $$('.pixel-card').forEach(function (card) {
      card.classList.toggle('is-selected', +card.dataset.x === x && +card.dataset.y === y);
    });
    $$('.frame-cell').forEach(function (cell) {
      cell.classList.toggle('is-selected', +cell.dataset.x === x && +cell.dataset.y === y);
    });
    renderInspector();
  }

  function setZoom(z) {
    if (z == null || z === 'fit' || z === '') {
      state.zoom = null;
    } else {
      state.zoom = clampInt(z, 1, 32, 8);
    }
    $$('.zoom-btn').forEach(function (b) {
      b.classList.toggle('is-active', state.zoom != null && +b.dataset.zoom === state.zoom);
    });
    renderOverlays();
    return getState();
  }

  function getState() {
    return {
      ox: state.ox, oy: state.oy, width: state.width, height: state.height,
      row: state.row, reds: state.reds.slice(), zoom: state.zoom,
      showGrid: state.showGrid, showSeams: state.showSeams,
      selected: { x: state.selected.x, y: state.selected.y }
    };
  }

  function getDrawBudget() {
    return {
      lastOriginChangeCalls: spy.lastOriginBatchCalls,
      lastRenderPaintCalls: state.lastRenderPaintCalls,
      totalOutputPaintCalls: spy.total,
      methodCounts: Object.assign({}, spy.counts)
    };
  }

  /* ---- 原点控件 ---- */
  // 一次“换原点”编辑的统一渲染点：恰好一次 renderAll（内部一次输出绘制），
  // 并记录该批次的绘制计数，供徽章与 TileRoller.getDrawBudget() 复核。
  function renderAfterOriginEdit() {
    spy.batchStart = spy.total;
    renderAll();
    spy.lastOriginBatchCalls = spy.total - spy.batchStart;
    updateBadges();
  }

  function bindOriginNumber(input, range, key) {
    input.addEventListener('input', function () {
      var parsed = parseInt(input.value, 10);
      if (!Number.isFinite(parsed)) return; // 输入过程中的临时空值/负号不打断
      var n = Core.normalizeOriginX(parsed);
      range.value = String(clampInt(n, -24, 24, 0));
      if (n === state[key]) return; // 规范化后原点未变（如重复事件/同值填充）：不提交绘制
      state[key] = n;
      renderAfterOriginEdit();
    });
    input.addEventListener('change', function () {
      var parsed = parseInt(input.value, 10);
      var n = Number.isFinite(parsed) ? Core.normalizeOriginX(parsed) : state[key];
      input.value = String(n);
      range.value = String(clampInt(n, -24, 24, 0));
      if (n === state[key]) return; // input 事件通常已渲染过，避免同值二次提交
      state[key] = n;
      renderAfterOriginEdit();
    });
    range.addEventListener('input', function () {
      var n = parseInt(range.value, 10);
      if (!Number.isFinite(n) || n === state[key]) return;
      state[key] = n;
      input.value = String(n);
      renderAfterOriginEdit();
    });
  }
  bindOriginNumber(els.originX, els.originXRange, 'ox');
  bindOriginNumber(els.originY, els.originYRange, 'oy');

  /* ---- 尺寸控件 ---- */
  function bindSizeNumber(input, range, key, min, max, after) {
    input.addEventListener('input', function () {
      var n = parseInt(input.value, 10);
      if (!Number.isFinite(n)) return;
      n = clampInt(n, min, max, state[key]);
      range.value = String(n);
      if (n === state[key]) return;
      state[key] = n;
      if (after) after();
      renderAll();
    });
    input.addEventListener('change', function () {
      var parsed = parseInt(input.value, 10);
      var n = Number.isFinite(parsed) ? clampInt(parsed, min, max, state[key]) : state[key];
      input.value = String(n);
      range.value = String(n);
      if (n === state[key]) return;
      state[key] = n;
      if (after) after();
      renderAll();
    });
    range.addEventListener('input', function () {
      var n = parseInt(range.value, 10);
      if (!Number.isFinite(n) || n === state[key]) return;
      state[key] = n;
      input.value = String(n);
      if (after) after();
      renderAll();
    });
  }
  bindSizeNumber(els.width, els.widthRange, 'width', Core.WIDTH_MIN, Core.WIDTH_MAX, populateRowSelect);
  bindSizeNumber(els.height, els.heightRange, 'height', Core.HEIGHT_MIN, Core.HEIGHT_MAX, populateRowSelect);

  els.rowSelect.addEventListener('change', function () {
    changeRow(parseInt(els.rowSelect.value, 10));
  });

  /* ---- 素材红度（事件委托，编辑器只构建一次） ---- */
  els.materialEditor.addEventListener('input', function (e) {
    var input = e.target.closest ? e.target.closest('.red-input') : null;
    if (!input) return;
    var i = +input.dataset.i;
    var n = parseInt(input.value, 10);
    if (!Number.isFinite(n)) return;
    state.reds[i] = Core.normalizeRed(n);
    var swatch = els.materialEditor.querySelector('.swatch[data-swatch="' + i + '"]');
    if (swatch) swatch.style.background = rgbCss(state.reds[i], 0, 0);
    paintMaterial();
    renderAll();
  });
  els.materialEditor.addEventListener('change', function (e) {
    var input = e.target.closest ? e.target.closest('.red-input') : null;
    if (!input) return;
    var i = +input.dataset.i;
    var n = clampInt(parseInt(input.value, 10), Core.RED_MIN, Core.RED_MAX, state.reds[i]);
    input.value = String(n);
    state.reds[i] = n;
    paintMaterial();
    renderAll();
  });

  /* ---- 预设 / 按钮 ---- */
  $$('.origin-preset').forEach(function (btn) {
    btn.addEventListener('click', function () {
      commitOrigin(btn.dataset.ox, btn.dataset.oy);
    });
  });
  $('width-max-btn').addEventListener('click', function () { setWidth(Core.WIDTH_MAX); });
  $('reset-sample').addEventListener('click', resetSample);

  $$('.zoom-btn').forEach(function (btn) {
    btn.addEventListener('click', function () { setZoom(parseInt(btn.dataset.zoom, 10)); });
  });
  $('zoom-fit').addEventListener('click', function () { setZoom(null); });
  els.toggleGrid.addEventListener('change', function () { state.showGrid = els.toggleGrid.checked; renderOverlays(); });
  els.toggleSeams.addEventListener('change', function () { state.showSeams = els.toggleSeams.checked; renderOverlays(); });

  els.downloadRow.addEventListener('click', function () {
    try {
      var payload = {
        source: 'document.getElementById("output-canvas").getImageData(0, y, W, 1)',
        origin: { x: state.ox, y: state.oy },
        width: state.width,
        rowY: state.row,
        materialReds: state.reds.slice(),
        rgba: rowPixels
      };
      var blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'tile-row-y' + state.row + '-origin' + state.ox + '_' + state.oy + '.json';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    } catch (err) {
      els.banner.hidden = false;
      els.banner.textContent = '导出失败：' + err.message;
    }
  });

  /* ---- 像素选择（画布坐标按显示矩形反算到后备像素） ---- */
  els.outputCanvas.addEventListener('click', function (e) {
    var rect = els.outputCanvas.getBoundingClientRect();
    var x = Math.floor((e.clientX - rect.left) / rect.width * state.width);
    var y = Math.floor((e.clientY - rect.top) / rect.height * state.height);
    if (x >= 0 && x < state.width && y >= 0 && y < state.height) selectPixel(x, y);
  });
  els.rowPixels.addEventListener('click', function (e) {
    var card = e.target.closest ? e.target.closest('.pixel-card') : null;
    if (!card) return;
    selectPixel(+card.dataset.x, +card.dataset.y);
  });
  els.frameGrid.addEventListener('click', function (e) {
    var cell = e.target.closest ? e.target.closest('.frame-cell') : null;
    if (!cell) return;
    selectPixel(+cell.dataset.x, +cell.dataset.y);
  });

  window.addEventListener('error', function (e) {
    els.banner.hidden = false;
    els.banner.textContent = '页面脚本错误：' + (e.message || '未知错误');
  });

  /* ---------------- 对外 API（供测试与外部核验使用） ---------------- */
  var api = {
    core: Core,
    state: state,
    outputCanvas: els.outputCanvas,
    outputCtx: outputCtx,
    materialCanvas: els.materialCanvas,
    materialCtx: materialCtx,
    getState: getState,
    setOrigin: function (x, y) { return commitOrigin(x, y); },
    setWidth: setWidth,
    setHeight: setHeight,
    setRow: changeRow,
    setMaterialRed: setMaterialRed,
    resetSample: resetSample,
    selectPixel: selectPixel,
    setZoom: setZoom,
    getRowRGBA: function (y) { return readRowFromCanvas(y == null ? state.row : y); },
    getFrameRGBA: function () {
      var im = outputCtx.getImageData(0, 0, state.width, state.height);
      return { width: state.width, height: state.height, data: Array.prototype.slice.call(im.data) };
    },
    getDrawBudget: getDrawBudget,
    getSelfCheck: function () { return Object.assign({}, lastSelfCheck); },
    /** 性能核验：只重复“提交一帧 + 读回”，不重建 DOM。 */
    benchmark: function (iterations) {
      iterations = clampInt(iterations, 1, 10000, 100);
      var t0 = performance.now();
      for (var i = 0; i < iterations; i++) { paintCanvas(); }
      var ms = performance.now() - t0;
      return { iterations: iterations, totalMs: ms, avgMs: ms / iterations, width: state.width, height: state.height };
    }
  };
  api.ready = new Promise(function (resolve) { api._resolveReady = resolve; });
  window.TileRoller = api;

  /* ---------------- 初始化（默认即公开样例） ---------------- */
  try {
    renderMaterialEditor();
    paintMaterial();
    syncOriginInputs();
    syncSizeInputs();
    populateRowSelect();
    renderAll();
    // 初始渲染不计入“换原点”批次；探针总数已为 1。
    spy.lastOriginBatchCalls = null;
    updateBadges();
    if (api._resolveReady) api._resolveReady(api);
    els.appStatus.textContent = '就绪：默认状态即公开样例 origin=(-2,1)，首行前三红度 [160, 100, 130]。';
  } catch (err) {
    els.banner.hidden = false;
    els.banner.textContent = '初始化失败：' + (err && err.message ? err.message : String(err));
    throw err;
  }
})();
