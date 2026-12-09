/*!
 * web/app.js —— 浏览器实验入口交互（零依赖，使用共享 src/mapping/mapper.js）。
 * 所有动态文本均通过 textContent / DOM API 渲染，避免注入。
 */
(function () {
  'use strict';
  var M = window.StackLocation;
  var state = {
    index: null,
    pkgs: {}, // A/B -> { summary, internal, summaryText, internalText }
    channel: 'A',
    demo: null,
    columnZeroBased: false,
    loadedChannel: null
  };

  function h(tag, className, text) {
    var el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined && text !== null) el.textContent = text;
    return el;
  }
  function fetchText(url) {
    return fetch(url, { cache: 'no-store' }).then(function (r) {
      return r.text().then(function (text) { return { status: r.status, ok: r.ok, text: text }; });
    });
  }
  function fetchJson(url) {
    return fetchText(url).then(function (r) { return { status: r.status, ok: r.ok, json: JSON.parse(r.text) }; });
  }
  function setBadge(id, text, cls) {
    var el = document.getElementById(id);
    el.textContent = text;
    el.className = 'badge ' + (cls || 'info');
  }

  function sensitiveTokens(content) {
    var tokens = {};
    var marker = content.match(/CALIB_ORIGINAL_TEXT_MARKER\s*=\s*'([^']+)'/);
    if (marker) tokens[marker[1]] = true;
    var lit = /'([^'\n]{6,})'/g, m;
    while ((m = lit.exec(content)) !== null) {
      var t = m[1];
      if (/[一-鿿]/.test(t) || t.indexOf('CALIB_') !== -1 || t.indexOf('MARKER') !== -1) tokens[t] = true;
    }
    return Object.keys(tokens);
  }
  function hitToken(text, tokens) {
    for (var i = 0; i < tokens.length; i++) if (text.indexOf(tokens[i]) !== -1) return tokens[i];
    return null;
  }
  function unitLineMap(sourceMap) {
    var map = {};
    sourceMap.sources.forEach(function (name, i) {
      map[name] = sourceMap.sourcesContent[i].replace(/\r\n/g, '\n').split('\n');
    });
    return map;
  }
  function findLine1(lines, needle) {
    for (var i = 0; i < lines.length; i++) if (lines[i].indexOf(needle) !== -1) return i + 1;
    return null;
  }

  // ------------------------------------------------------------ bundle 加载
  function loadBundle(channel) {
    if (state.loadedChannel === channel && window.LocationLab && window.LocationLab.channel === channel) {
      return Promise.resolve();
    }
    return new Promise(function (resolve, reject) {
      var old = document.querySelector('script[data-lab-bundle]');
      if (old) old.remove();
      var s = document.createElement('script');
      s.src = '/dist/app.build' + channel + '.js';
      s.setAttribute('data-lab-bundle', '1');
      s.onload = function () { state.loadedChannel = channel; resolve(); };
      s.onerror = function () { reject(new Error('bundle 加载失败: ' + s.src + '（请先运行 node tools/build.js）')); };
      document.body.appendChild(s);
    });
  }

  // ------------------------------------------------------------ 渲染
  function renderMeta(channel) {
    var meta = state.index.packages[channel];
    var pkg = state.pkgs[channel];
    var bytes = M.byteLength(pkg.summaryText);
    var grid = document.getElementById('package-meta');
    grid.innerHTML = '';
    var items = [
      ['构建通道', 'build' + channel],
      ['buildId 指纹', meta.buildId],
      ['公开摘要字节', bytes + ' / ' + M.PUBLIC_SUMMARY_MAX_BYTES + ' B'],
      ['摘要行表记录', pkg.summary.lines.length + ' 条'],
      ['单元数量', pkg.summary.units.length + ' 个'],
      ['bundle', meta.bundle]
    ];
    items.forEach(function (kv) {
      var item = h('div', 'meta-item');
      item.appendChild(h('div', 'k', kv[0]));
      item.appendChild(h('div', 'v', kv[1]));
      grid.appendChild(item);
    });
  }

  function renderFrames() {
    var tbody = document.getElementById('frames-tbody');
    tbody.innerHTML = '';
    var demo = state.demo;
    var channel = state.channel;
    var pkg = state.pkgs[channel];
    var lineMaps = unitLineMap(pkg.internal);
    var frames = M.parseStack(demo.stack);
    var expected = { buildId: demo.buildId, channel: channel, fileChannel: channel };
    var opts = { columnZeroBased: state.columnZeroBased };

    frames.forEach(function (frame, i) {
      var tr = h('tr');
      tr.appendChild(h('td', 'mono muted', String(i)));

      var locTd = h('td');
      locTd.appendChild(h('div', 'mono', frame.fn || '（匿名）'));
      locTd.appendChild(h('div', 'muted mono', frame.file));
      locTd.appendChild(h('div', 'mono', frame.line + ':' + frame.col));
      tr.appendChild(locTd);

      var isBundle = M.channelOfFile(frame.file) === channel;
      if (!isBundle) {
        var dim = h('td', 'loc-cell muted', '非本构建 bundle 帧（不参与双包映射）');
        tr.appendChild(dim);
        tr.appendChild(h('td', 'loc-cell muted', '—'));
        tr.appendChild(h('td', '', h('span', 'badge info', '跳过')));
        tbody.appendChild(tr);
        return;
      }

      var ri = M.mapStackWithSourceMap(demo.stack, pkg.internal, expected,
        Object.assign({ frameIndex: i }, opts));
      var rp = M.mapStackWithSummary(demo.stack, pkg.summary, expected,
        Object.assign({ frameIndex: i }, opts));

      var internalTd = h('td');
      if (ri.ok) {
        internalTd.appendChild(h('div', 'loc-cell', ri.result.unit + ':' + ri.result.line + ':' + ri.result.column));
        var lines = lineMaps[ri.result.unit] || [];
        var srcLine = lines[ri.result.line - 1] || '';
        var excerpt = h('div', 'src-excerpt', '原文 L' + ri.result.line + '  ' + srcLine.trim().slice(0, 120));
        internalTd.appendChild(excerpt);
        internalTd.appendChild(h('span', 'badge lock', '内部包可见校准原文'));
      } else {
        internalTd.appendChild(h('div', 'loc-cell', '映射失败: ' + ri.code));
        internalTd.appendChild(h('div', 'muted', ri.reason || ''));
      }
      tr.appendChild(internalTd);

      var publicTd = h('td');
      if (rp.ok) {
        publicTd.appendChild(h('div', 'loc-cell', rp.result.unit + ':' + rp.result.line + ':' + rp.result.column));
        publicTd.appendChild(h('div', 'lock-note', '🔒 仅单元名称与原始行列；响应中无原文'));
      } else {
        publicTd.appendChild(h('div', 'loc-cell', '映射失败: ' + rp.code));
        publicTd.appendChild(h('div', 'muted', rp.reason || ''));
      }
      tr.appendChild(publicTd);

      var parityTd = h('td');
      if (ri.ok && rp.ok && ri.result.unit === rp.result.unit &&
        ri.result.line === rp.result.line && ri.result.column === rp.result.column) {
        parityTd.appendChild(h('span', 'badge ok', '✓ 一致'));
      } else {
        parityTd.appendChild(h('span', 'badge bad', '✗ 不一致'));
      }
      tr.appendChild(parityTd);
      tbody.appendChild(tr);
    });
  }

  function renderStaleDemo() {
    var box = document.getElementById('stale-verdict');
    box.innerHTML = '';
    var current = state.channel;
    var other = current === 'A' ? 'B' : 'A';
    var demo = state.demo;
    var otherPkg = state.pkgs[other];
    var r = M.mapStackWithSummary(demo.stack, otherPkg.summary,
      { buildId: demo.buildId, channel: current, fileChannel: current },
      { columnZeroBased: state.columnZeroBased });

    var verdict = h('div', 'verdict ' + (r.ok ? 'bad' : 'bad'));
    if (!r.ok && r.code === 'BUILD_MISMATCH') {
      verdict.className = 'verdict ok';
      verdict.appendChild(h('strong', '', '✓ 旧摘要被拒绝：'));
      verdict.appendChild(document.createTextNode('当前堆栈属于构建 ' + current + '（buildId=' + demo.buildId +
        '），而手头摘要属于构建 ' + other + '（buildId=' + otherPkg.summary.buildId + '）。映射核心返回 BUILD_MISMATCH，旧摘要不可沿用。'));
    } else {
      verdict.appendChild(h('strong', '', '意外：旧摘要映射结果 ' + r.code + '（' + (r.reason || '') + '）'));
    }
    box.appendChild(verdict);

    // 行号漂移量化对照（从两个内部包的源码原文独立计算锚点行）
    var linesA = unitLineMap(state.pkgs.A.internal)['src/units/calibration-core.js'];
    var linesB = unitLineMap(state.pkgs.B.internal)['src/units/calibration-core.js'];
    var la = findLine1(linesA, "throw new CalibrationFault('CALIB_OUT_OF_RANGE'");
    var lb = findLine1(linesB, "throw new CalibrationFault('CALIB_OUT_OF_RANGE'");
    var info = h('div', 'verdict warn');
    info.appendChild(h('strong', '', '行号漂移证据：'));
    info.appendChild(document.createTextNode('同一逻辑抛出点在构建 A 位于 calibration-core.js 第 ' + la +
      ' 行，在构建 B 因校准原文扩写下移到第 ' + lb + ' 行（+ ' + (lb - la) + ' 行）。即使忽略指纹，A 的行表也会把 B 堆栈映射到错误行。'));
    box.appendChild(info);
  }

  function renderCacheDemo() {
    var box = document.getElementById('cache-verdict');
    box.innerHTML = '';
    var current = state.channel;
    var other = current === 'A' ? 'B' : 'A';
    var cache = M.createSummaryCache();
    cache.put(state.pkgs[other].summary);
    var r1 = cache.mapStack(state.demo.stack, { buildId: state.demo.buildId },
      { columnZeroBased: state.columnZeroBased });
    cache.put(state.pkgs[current].summary);
    var r2 = cache.mapStack(state.demo.stack, { buildId: state.demo.buildId },
      { columnZeroBased: state.columnZeroBased });
    var v = h('div', 'verdict ' + (r1.ok === false && r1.code === 'NO_SUMMARY' && r2.ok ? 'ok' : 'bad'));
    v.appendChild(h('strong', '', '缓存隔离结果：'));
    v.appendChild(document.createTextNode('缓存只装入 ' + other + ' 摘要时映射 ' + current + ' 堆栈 → ' +
      r1.code + '（' + (r1.reason || '') + '）；装入匹配的 ' + current + ' 摘要后 → ' +
      (r2.ok ? '成功定位 ' + r2.result.unit + ':' + r2.result.line + ':' + r2.result.column : r2.code)));
    box.appendChild(v);
  }

  // ------------------------------------------------------------ 安全核验面板
  function addCheck(ul, name, ok, detail) {
    var li = h('li');
    li.appendChild(h('span', 'check-icon ' + (ok ? 'ok' : 'bad'), ok ? '✓' : '✗'));
    var span = h('span', '', name + (detail ? ' — ' + detail : ''));
    li.appendChild(span);
    ul.appendChild(li);
  }

  function runSecurityChecks() {
    var ul = document.getElementById('security-checks');
    ul.innerHTML = '';
    var tokensPromise = Promise.all([
      fetchText('/src/build-a/units/calibration-core.js'),
      fetchText('/src/build-b/units/calibration-core.js')
    ]).then(function (rs) {
      return sensitiveTokens(rs[0].text).concat(sensitiveTokens(rs[1].text));
    });

    return tokensPromise.then(function (tokens) {
      addCheck(ul, '敏感词表来自随题合成校准源（标记 + 中文校准段落）',
        tokens.some(function (t) { return t.indexOf('CALIB_ORIGINAL_TEXT_MARKER') !== -1; }), tokens.length + ' 个片段');

      Object.keys(state.pkgs).forEach(function (ch) {
        var pkg = state.pkgs[ch];
        var bytes = M.byteLength(pkg.summaryText);
        addCheck(ul, '公开摘要 build' + ch + ' 的 HTTP 响应体 ≤ 2KiB', bytes <= 2048, bytes + ' B');
        var hit = hitToken(pkg.summaryText, tokens);
        addCheck(ul, '公开摘要 build' + ch + ' 响应体不含校准原文', hit === null, hit ? '命中 ' + hit : 'clean');
        addCheck(ul, '公开摘要 build' + ch + ' 不含 sourcesContent 字段', pkg.summaryText.indexOf('sourcesContent') === -1);
        var internalHit = pkg.internalText.indexOf('CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057') !== -1;
        addCheck(ul, '内部包 build' + ch + ' 按设计持有校准原文（边界对照）', internalHit);
      });

      return fetchText('/fixtures/customer-sample-7057.json').then(function (s) {
        var bytes = M.byteLength(s.text);
        addCheck(ul, '题面客户样例恰好 7057 字节', bytes === 7057, bytes + ' B');
        addCheck(ul, '7057 样例中可读出国标校准原文（阳性证据，证明泄漏真实存在）',
          s.text.indexOf('【内部校准原文·第2段】') !== -1 && s.text.indexOf('sourcesContent') !== -1);
        addCheck(ul, '同一扫描规则能命中 7057 样例但对公开摘要零命中',
          hitToken(s.text, tokens) !== null);
      });
    }).catch(function (e) {
      addCheck(ul, '安全核验执行异常', false, e && e.message ? e.message : String(e));
    });
  }

  // ------------------------------------------------------------ 主流程
  function captureAndRender(channel) {
    setBadge('lab-status', '捕获中…', 'warn');
    return loadBundle(channel).then(function () {
      var lab = window.LocationLab;
      if (!lab || lab.channel !== channel) throw new Error('LocationLab 通道不匹配');
      var demo = lab.captureStack();
      state.demo = demo;
      state.channel = channel;
      document.getElementById('raw-stack').textContent = demo.stack || '(无堆栈)';
      renderMeta(channel);
      renderFrames();
      renderStaleDemo();
      setBadge('lab-status', '已捕获 build' + channel + ' · ' + demo.name + '(' + (demo.code || 'n/a') + ')', 'ok');
      document.getElementById('btn-build-a').classList.toggle('active', channel === 'A');
      document.getElementById('btn-build-b').classList.toggle('active', channel === 'B');
    }).catch(function (e) {
      setBadge('lab-status', '错误: ' + (e.message || e), 'bad');
      var pre = document.getElementById('raw-stack');
      pre.textContent = '捕获失败: ' + (e && e.stack ? e.stack : e);
    });
  }

  function bindEvents() {
    document.getElementById('btn-build-a').addEventListener('click', function () { captureAndRender('A'); });
    document.getElementById('btn-build-b').addEventListener('click', function () { captureAndRender('B'); });
    document.getElementById('btn-recapture').addEventListener('click', function () { captureAndRender(state.channel); });
    document.getElementById('btn-stale').addEventListener('click', renderStaleDemo);
    document.getElementById('btn-cache-demo').addEventListener('click', renderCacheDemo);
  }

  function boot() {
    if (location.protocol === 'file:') {
      var warn = document.createElement('section');
      warn.className = 'card';
      warn.innerHTML = '<h2>请通过本地 HTTP 静态服务打开</h2><p>直接双击 file:// 打开时 fetch 与脚本加载会被浏览器限制。请在工作区运行：</p>' +
        '<pre class="stack">node tools/serve.js --port 8123\n# 然后打开 http://127.0.0.1:8123/web/index.html</pre>';
      document.querySelector('.layout').insertBefore(warn, document.querySelector('.layout').firstChild);
      return;
    }
    var conv = M.detectColumnConvention();
    state.columnZeroBased = conv.convention === 'zero-based';
    setBadge('convention-badge', 'V8 列约定: ' + conv.convention + '（探针列=' + conv.printedCol + '）',
      conv.convention === 'unknown' ? 'warn' : 'info');

    bindEvents();

    fetchJson('/dist/packages.json').then(function (r) {
      if (!r.ok) throw new Error('packages.json 加载失败');
      state.index = r.json;
      var keys = ['A', 'B'];
      return Promise.all(keys.map(function (k) {
        var meta = state.index.packages[k];
        return Promise.all([
          fetchText(meta.publicSummary),
          fetchText(meta.internalPackage)
        ]).then(function (rs) {
          state.pkgs[k] = {
            summaryText: rs[0].text,
            summary: JSON.parse(rs[0].text),
            internalText: rs[1].text,
            internal: JSON.parse(rs[1].text)
          };
        });
      }));
    }).then(function () {
      return runSecurityChecks();
    }).then(function () {
      return captureAndRender('A');
    }).catch(function (e) {
      var ul = document.getElementById('security-checks');
      ul.innerHTML = '';
      addCheck(ul, '初始化失败（请先运行 node tools/build.js 与 node tools/make-leaky-sample.js）', false,
        e && e.message ? e.message : String(e));
      setBadge('lab-status', '初始化失败', 'bad');
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
