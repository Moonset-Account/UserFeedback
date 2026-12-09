/*!
 * web/selftest.js —— 浏览器内真实断言（由 web/selftest.html 加载）。
 * 与 tests/run-tests.js 使用同一个 src/mapping/mapper.js；在真实 Chrome 中：
 *   - 跑 VLQ/解析/边界断言；
 *   - 用 fetch 检查真实 HTTP 响应（公开摘要 ≤2KiB、无校准原文；7057 样例阳性）；
 *   - 读取两个隐藏 iframe 中 capture 页产生的真实 Chrome 堆栈，双包映射并做列 token 预言机；
 *   - 验证 buildId 旧摘要拒绝与缓存行为。
 */
(function () {
  'use strict';
  var M = window.StackLocation;
  var checks = [];
  var failures = [];

  function check(name, cond, detail) {
    var ok = !!cond;
    checks.push({ name: name, ok: ok, detail: detail === undefined || detail === null ? '' : String(detail) });
    if (!ok) failures.push({ name: name, detail: detail === undefined ? '' : String(detail) });
  }

  function group(name, fn) {
    try { return fn(); }
    catch (e) { check(name + '（组异常）', false, e && e.stack ? e.stack : String(e)); }
  }

  function fetchText(url) {
    return fetch(url, { cache: 'no-store' }).then(function (r) {
      return r.text().then(function (text) { return { status: r.status, ok: r.ok, text: text }; });
    });
  }
  function fetchJson(url) { return fetchText(url).then(function (r) { return { status: r.status, ok: r.ok, json: JSON.parse(r.text), text: r.text }; }); }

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

  function waitIframePayload(frameId, timeoutMs) {
    return new Promise(function (resolve, reject) {
      var frame = document.getElementById(frameId);
      var start = Date.now();
      function read() {
        try {
          var p = frame.contentWindow && frame.contentWindow.__CAPTURE_PAYLOAD__;
          if (p) return resolve(p);
        } catch (e) { /* same-origin should hold */ }
        if (Date.now() - start > timeoutMs) return reject(new Error('iframe ' + frameId + ' 载荷超时'));
        setTimeout(read, 100);
      }
      frame.addEventListener('load', function () { setTimeout(read, 0); });
      read();
    });
  }

  function sourceLines(sourceMap, unit) {
    var i = sourceMap.sources.indexOf(unit);
    return sourceMap.sourcesContent[i].replace(/\r\n/g, '\n').split('\n');
  }
  function findLine1(lines, needle) {
    for (var i = 0; i < lines.length; i++) if (lines[i].indexOf(needle) !== -1) return i + 1;
    return null;
  }

  function renderText(payload) {
    var lines = [];
    lines.push('LocationLab 浏览器自测 — ' + (failures.length ? 'FAIL' : 'PASS'));
    lines.push('通过 ' + payload.passes + ' / 失败 ' + failures.length);
    lines.push('');
    checks.forEach(function (c) { lines.push((c.ok ? 'PASS  ' : 'FAIL  ') + c.name + (c.detail ? ' — ' + c.detail : '')); });
    return lines.join('\n');
  }

  function finish() {
    var payload = { done: true, passes: checks.filter(function (c) { return c.ok; }).length, failures: failures, checks: checks };
    var tag = document.getElementById('selftest-json');
    tag.textContent = JSON.stringify(payload);
    window.__SELFTEST_RESULT__ = payload;
    var pre = document.getElementById('selftest-results');
    if (pre) pre.textContent = renderText(payload);
    document.title = 'SELFTEST_' + (failures.length ? 'FAIL' : 'PASS') + '_' + payload.passes;
  }

  async function main() {
    // ---- 纯逻辑断言 ----
    group('映射核心已加载', function () {
      check('window.StackLocation 存在且 API 完整', !!M && typeof M.mapStackWithSummary === 'function' && typeof M.decodeMappings === 'function');
    });

    group('VLQ 与解析', function () {
      var vals = [0, 1, -1, 31, 32, 64, 12345, -12345];
      var roundOk = true;
      vals.forEach(function (v) { var d = M.decodeVLQ(M.encodeVLQ(v) + ';', 0); if (d.value !== v) roundOk = false; });
      check('VLQ 往返', roundOk);
      var z = M.decodeMappings('AAAA')[0][0];
      check('已知零段 AAAA', z.gCol === 0 && z.s === 0 && z.oLine === 0 && z.oCol === 0, JSON.stringify(z));
      var fr = M.parseStack('    at f (http://127.0.0.1:8123/dist/app.buildA.js:42:25)');
      check('V8 帧解析', fr.length === 1 && fr[0].fn === 'f' && fr[0].line === 42 && fr[0].col === 25);
      check('垃圾堆栈返回空', M.parseStack('nope').length === 0 && M.parseStack('').length === 0);
      var conv = M.detectColumnConvention();
      check('Chrome 列约定可实测', conv.convention === 'v8-1based' || conv.convention === 'zero-based',
        conv.convention + ' printedCol=' + conv.printedCol);
      window.__COLUMN_ZERO_BASED__ = conv.convention === 'zero-based';
    });
    var columnZeroBased = !!window.__COLUMN_ZERO_BASED__;

    // ---- HTTP 真实响应核验 ----
    var index;
    var pkgs = {};
    var tokens = [];
    await groupAsync('HTTP 包与泄密扫描', async function () {
      var idxResp = await fetchJson('/dist/packages.json');
      check('GET /dist/packages.json', idxResp.ok && idxResp.json.format === 'location-packages-index/1', idxResp.status);
      index = idxResp.json;

      var srcA = await fetchText('/src/build-a/units/calibration-core.js');
      var srcB = await fetchText('/src/build-b/units/calibration-core.js');
      check('可经 HTTP 读取合成校准源（扫描词表来源）', srcA.ok && srcB.ok);
      tokens = sensitiveTokens(srcA.text).concat(sensitiveTokens(srcB.text));
      check('敏感词表含校准标记', tokens.some(function (t) { return t.indexOf('CALIB_ORIGINAL_TEXT_MARKER') !== -1; }), tokens.length + ' tokens');

      for (var key of ['A', 'B']) {
        var meta = index.packages[key];
        var pub = await fetchText(meta.publicSummary);
        var internalResp = await fetchText(meta.internalPackage);
        var pubBytes = M.byteLength(pub.text);
        check('公开摘要 build' + key + ' HTTP 200', pub.status === 200);
        check('公开摘要 build' + key + ' 响应体 <=2048B', pubBytes <= 2048, pubBytes + 'B');
        check('公开摘要 build' + key + ' 响应无校准原文', hitToken(pub.text, tokens) === null, hitToken(pub.text, tokens) || 'clean');
        check('公开摘要 build' + key + ' 无 sourcesContent', pub.text.indexOf('sourcesContent') === -1);
        check('内部包 build' + key + ' 含校准原文（内部边界）',
          internalResp.text.indexOf('CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057') !== -1);
        pkgs[key] = { summary: JSON.parse(pub.text), sourceMap: JSON.parse(internalResp.text) };
      }

      var sample = await fetchText('/fixtures/customer-sample-7057.json');
      check('7057 样例 HTTP 响应恰为 7057B', M.byteLength(sample.text) === 7057, M.byteLength(sample.text) + 'B');
      check('7057 样例响应含校准原文（阳性）', sample.text.indexOf('【内部校准原文·第2段】') !== -1);
      check('扫描器命中 7057 样例', hitToken(sample.text, tokens) !== null);
    });

    // ---- 真实 Chrome 堆栈（隐藏 iframe 捕获页）----
    var capA = await waitIframePayload('frame-a', 15000);
    var capB = await waitIframePayload('frame-b', 15000);
    check('iframe 捕获 buildA/B 真实堆栈', !!(capA.demo && capB.demo),
      'A frames=' + M.parseStack(capA.demo && capA.demo.stack).length + ' B frames=' + M.parseStack(capB.demo && capB.demo.stack).length);
    check('Chrome 列约定与本页探针一致',
      capA.columnConvention && capA.columnConvention.convention === (window.__COLUMN_ZERO_BASED__ ? 'zero-based' : 'v8-1based'),
      capA.columnConvention && capA.columnConvention.convention);

    function assertChannel(key, cap) {
      var pkg = pkgs[key];
      var expected = { buildId: cap.buildId, channel: key, fileChannel: key };
      check('build' + key + ' 捕获 buildId 与包索引一致', cap.buildId === index.packages[key].buildId, cap.buildId);
      var opts = { columnZeroBased: columnZeroBased };
      var ri = M.mapAllBundleFrames(cap.demo.stack, pkg.sourceMap, 'internal', expected, opts);
      var rp = M.mapAllBundleFrames(cap.demo.stack, pkg.summary, 'summary', expected, opts);
      check('build' + key + ' 双包映射帧数一致且>=5', ri.length >= 5 && ri.length === rp.length, ri.length + ' frames');
      var parity = ri.length === rp.length;
      for (var i = 0; parity && i < ri.length; i++) {
        if (ri[i].status === 'error' || rp[i].status === 'error' ||
          ri[i].unit !== rp[i].unit || ri[i].line !== rp[i].line || ri[i].column !== rp[i].column) parity = false;
      }
      check('build' + key + ' 内部包与公开摘要坐标完全一致', parity,
        ri.map(function (r) { return r.unit.split('/').pop() + ':' + r.line + ':' + r.column; }).join(' | '));

      // 列级 token 预言机（真实 Chrome 列）
      var frames = M.parseStack(cap.columnProbeStack);
      var idx = frames.findIndex(function (f) { return f.fn === 'columnProbeCall'; });
      var pr = M.mapStackWithSummary(cap.columnProbeStack, pkg.summary, expected,
        { frameIndex: idx, columnZeroBased: columnZeroBased });
      var probeLines = sourceLines(pkg.sourceMap, 'src/shared/column-probe.js');
      var token = 'COLUMN_PROBE_TARGET_XYZ';
      var tokenLine1 = findLine1(probeLines, token);
      var tokenCol1 = probeLines[tokenLine1 - 1].indexOf(token) + 1;
      check('build' + key + ' Chrome 列映射精确命中源码 token',
        pr.ok && pr.result.line === tokenLine1 && pr.result.column === tokenCol1 &&
        probeLines[tokenLine1 - 1].slice(pr.result.column - 1, pr.result.column - 1 + token.length) === token,
        pr.ok ? pr.result.unit + ':' + pr.result.line + ':' + pr.result.column + ' expect ' + tokenLine1 + ':' + tokenCol1 : pr.code);

      // 锚点行
      var throwNeedle = "throw new CalibrationFault('CALIB_OUT_OF_RANGE'";
      var throwLine = findLine1(sourceLines(pkg.sourceMap, 'src/units/calibration-core.js'), throwNeedle);
      check('build' + key + ' 校准越界帧命中真实行 ' + throwLine,
        rp.some(function (r) { return r.unit === 'src/units/calibration-core.js' && r.line === throwLine; }));
      return { ri: ri, rp: rp };
    }

    group('Chrome buildA 映射', function () { assertChannel('A', capA); });
    group('Chrome buildB 映射', function () { assertChannel('B', capB); });

    // ---- 构建切换 / 旧摘要失效 ----
    group('构建指纹与缓存', function () {
      var expB = { buildId: capB.buildId, channel: 'B', fileChannel: 'B' };
      var stale = M.mapStackWithSummary(capB.demo.stack, pkgs.A.summary, expB, { columnZeroBased: columnZeroBased });
      check('buildA 旧摘要映射 buildB Chrome 堆栈被拒绝', !stale.ok && stale.code === 'BUILD_MISMATCH', stale.code);
      var staleInt = M.mapStackWithSourceMap(capB.demo.stack, pkgs.A.sourceMap, expB, { columnZeroBased: columnZeroBased });
      check('buildA 内部包同样拒绝 buildB 堆栈', !staleInt.ok && staleInt.code === 'BUILD_MISMATCH', staleInt.code);
      var cache = M.createSummaryCache();
      cache.put(pkgs.A.summary);
      var noSum = cache.mapStack(capB.demo.stack, expB, { columnZeroBased: columnZeroBased });
      check('缓存仅含 A 时不得服务 B', !noSum.ok && noSum.code === 'NO_SUMMARY', noSum.code);
      cache.put(pkgs.B.summary);
      var okB = cache.mapStack(capB.demo.stack, expB, { columnZeroBased: columnZeroBased });
      check('装入 B 摘要后缓存正确映射 B', okB.ok && okB.result.buildId === capB.buildId);
      check('A/B buildId 不同', pkgs.A.summary.buildId !== pkgs.B.summary.buildId);
    });

    // ---- 边界 ----
    group('边界输入', function () {
      var expA = { buildId: pkgs.A.summary.buildId };
      check('空堆栈 NO_FRAMES', M.mapStackWithSummary('', pkgs.A.summary, expA).code === 'NO_FRAMES');
      check('坏摘要 BAD_SUMMARY', M.mapStackWithSummary('at x (http://x/1.js:1:1)', { format: 'x' }, expA).code === 'BAD_SUMMARY');
      check('帧序号越界', M.mapStackWithSummary('at x (http://x/1.js:1:1)', pkgs.A.summary, expA, { frameIndex: 5 }).code === 'FRAME_INDEX_OOR');
      check('未知生成行 NO_GENERATED_LINE',
        M.mapStackWithSummary('at x (http://127.0.0.1/dist/app.buildA.js:2:1)', pkgs.A.summary,
          { buildId: pkgs.A.summary.buildId, channel: 'A' }).code === 'NO_GENERATED_LINE');
    });

    finish();
  }

  // groupAsync 是 async 版 group（上面在 await 中使用）
  function groupAsync(name, fn) {
    return fn().catch(function (e) {
      check(name + '（组异常）', false, e && e.stack ? e.stack : String(e));
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { main().catch(fatal); });
  else main().catch(fatal);

  function fatal(e) {
    check('main 致命异常', false, e && e.stack ? e.stack : String(e));
    finish();
  }
})();
