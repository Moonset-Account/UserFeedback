// 两席资源计时核验台核心逻辑（零依赖、无构建）。
//
// 关键纪律：
// 1. 每个席位每次核验只使用卡片中同一个 <img>，且只赋一次 src —— 这是该席该版唯一的素材请求；
// 2. 不使用 fetch/XHR 再拉一次图片去“量长度”（那会构成探针、突破每席每版一次配额）；
// 3. 所有计时数字直接来自浏览器在图片加载后生成的 PerformanceResourceTiming。
(function () {
  'use strict';

  const qs = new URLSearchParams(window.location.search);
  const DEFAULT_URLS = {
    studio: 'http://127.0.0.1:9202/frame.png',
    reader: 'http://127.0.0.1:9203/frame.png',
  };

  const config = {
    studioUrl: qs.get('studio') || DEFAULT_URLS.studio,
    readerUrl: qs.get('reader') || DEFAULT_URLS.reader,
    order: qs.get('order') === 'reader-first' ? 'reader-first' : 'studio-first',
    revisionLabel: qs.get('revision') || 'server-current',
    autorun: qs.has('autorun') ? qs.get('autorun') !== '0' : true,
  };

  const ROLE_META = {
    studio: { name: '制作席', url: config.studioUrl },
    reader: { name: '普通读者席', url: config.readerUrl },
  };

  const els = {
    orderRadios: Array.from(document.querySelectorAll('input[name="order"]')),
    revisionInput: document.getElementById('revision-label'),
    rerun: document.getElementById('rerun'),
    runState: document.getElementById('run-state'),
    overall: document.getElementById('overall'),
    checkList: document.getElementById('check-list'),
    jsonReport: document.getElementById('json-report'),
  };
  els.revisionInput.value = config.revisionLabel;
  els.orderRadios.forEach((radio) => {
    radio.checked = radio.value === config.order;
    radio.addEventListener('change', () => {
      config.order = document.querySelector('input[name="order"]:checked').value;
    });
  });
  els.rerun.addEventListener('click', () => {
    config.order = document.querySelector('input[name="order"]:checked').value;
    config.revisionLabel = els.revisionInput.value.trim() || 'manual';
    window.__matrixPromise = runMatrix();
  });

  function setRunState(text, kind) {
    els.runState.textContent = text;
    els.runState.className = 'run-state' + (kind ? ' run-state-' + kind : '');
  }

  function fmtNumber(n) {
    if (n === null || n === undefined || Number.isNaN(n)) return '—';
    return Number(n).toLocaleString('en-US', { maximumFractionDigits: 3 });
  }

  function fmtMs(n) {
    if (n === 0) return '0（跨源未授权，字段被裁剪）';
    return `${fmtNumber(n)} ms`;
  }

  function fmtBytes(n) {
    if (n === 0) return '0 B（跨源未授权，字段被裁剪）';
    return `${fmtNumber(n)} B`;
  }

  // 只取本次运行之后产生的同名资源条目，避免手动重跑时混入上一次运行的条目。
  function entriesForRun(url, runStart) {
    return performance
      .getEntriesByType('resource')
      .filter((e) => e.name === url && e.startTime >= runStart - 1);
  }

  function waitForTiming(url, runStart, timeoutMs = 3000) {
    const deadline = performance.now() + timeoutMs;
    return new Promise((resolve) => {
      const tick = () => {
        const entries = entriesForRun(url, runStart);
        if (entries.length) return resolve(entries[entries.length - 1]);
        if (performance.now() >= deadline) return resolve(null);
        setTimeout(tick, 20);
      };
      tick();
    });
  }

  function renderMetrics(role, result) {
    const dl = document.getElementById(`metrics-${role}`);
    const t = result.timing;
    const widthOk = result.decoded && result.naturalWidth === 2;
    const rows = [
      ['请求 URL', result.url, 'mono'],
      ['本次资源条目数', String(result.entryCount), result.entryCount === 1 ? 'ok' : 'bad'],
      ['解码尺寸', result.decoded ? `${result.naturalWidth} × ${result.naturalHeight} px` : '解码失败',
        widthOk ? 'ok' : 'bad'],
      ['responseStart（响应起点）', t ? fmtMs(t.responseStart) : '无计时条目',
        role === 'studio'
          ? (t && t.responseStart > 0 ? 'ok' : 'bad')
          : (t && t.responseStart === 0 ? 'ok' : 'bad')],
      ['encodedBodySize（响应正文长度）', t ? fmtBytes(t.encodedBodySize) : '—',
        role === 'studio'
          ? (t && t.encodedBodySize > 0 ? 'ok' : 'bad')
          : (t && t.encodedBodySize === 0 ? 'ok' : 'bad')],
      ['decodedBodySize（解码后正文）', t ? fmtBytes(t.decodedBodySize) : '—',
        role === 'studio'
          ? (t && t.decodedBodySize > 0 ? 'ok' : 'bad')
          : (t && t.decodedBodySize === 0 ? 'ok' : 'bad')],
      ['transferSize（在线传输字节）', t ? fmtBytes(t.transferSize) : '—',
        role === 'studio'
          ? (t && t.transferSize > 0 ? 'ok' : 'muted')
          : (t && t.transferSize === 0 ? 'ok' : 'bad')],
      ['startTime / duration', t ? `${fmtMs(t.startTime)} / ${fmtNumber(t.duration)} ms` : '—', 'muted'],
      ['initiatorType', t ? t.initiatorType : '—', 'muted'],
    ];
    dl.innerHTML = '';
    for (const [label, value, cls] of rows) {
      const dt = document.createElement('dt');
      dt.textContent = label;
      const dd = document.createElement('dd');
      dd.textContent = value;
      if (cls) dd.className = `metric-${cls}`;
      dl.appendChild(dt);
      dl.appendChild(dd);
    }

    const verdict = document.getElementById(`verdict-${role}`);
    if (result.error) {
      verdict.className = 'verdict verdict-bad';
      verdict.textContent = `✗ 加载失败：${result.error}`;
    } else if (role === 'studio') {
      const ok = widthOk && t && t.responseStart > 0 && t.encodedBodySize > 0;
      verdict.className = 'verdict ' + (ok ? 'verdict-ok' : 'verdict-bad');
      verdict.textContent = ok
        ? '✓ 2px 解码成功，且从资源计时读到真实响应起点与正文长度（TAO 放行）'
        : '✗ 制作席约定未满足（需要 2px 且 responseStart/正文长度均 > 0）';
    } else {
      const ok = widthOk && t && t.responseStart === 0 && t.encodedBodySize === 0;
      verdict.className = 'verdict ' + (ok ? 'verdict-ok' : 'verdict-bad');
      verdict.textContent = ok
        ? '✓ 仍可解码为 2px；responseStart 与正文长度按约定为 0（无 TAO 裁剪）'
        : '✗ 普通席约定未满足（需要 2px 且两项计时均为 0）';
    }
  }

  // 加载一个席位的同名素材：使用卡片中唯一的 <img>，src 只赋值一次。
  function loadSeat(role, runStart) {
    const meta = ROLE_META[role];
    const img = document.getElementById(`img-${role}`);
    const ph = document.getElementById(`ph-${role}`);

    img.hidden = true;
    ph.hidden = false;
    ph.textContent = `${meta.name}：请求中…`;

    return new Promise((resolve) => {
      let settled = false;
      let timer = null;

      const finish = async (loaded, error) => {
        if (settled) return;
        settled = true;
        if (timer) clearTimeout(timer);

        let decodeOk = false;
        if (loaded) {
          img.hidden = false;
          ph.hidden = true;
          try {
            await img.decode();
            decodeOk = true;
          } catch {
            decodeOk = false;
          }
        } else {
          ph.textContent = `${meta.name}：加载失败`;
        }

        const timing = await waitForTiming(meta.url, runStart);
        const entries = entriesForRun(meta.url, runStart);
        const result = {
          role,
          roleName: meta.name,
          url: meta.url,
          orderIndex: 0,
          loaded: Boolean(loaded),
          error: error || null,
          decoded: decodeOk && img.naturalWidth > 0,
          naturalWidth: img.naturalWidth || 0,
          naturalHeight: img.naturalHeight || 0,
          entryCount: entries.length,
          timing: timing ? {
            name: timing.name,
            initiatorType: timing.initiatorType,
            startTime: timing.startTime,
            responseStart: timing.responseStart,
            responseEnd: timing.responseEnd,
            duration: timing.duration,
            encodedBodySize: timing.encodedBodySize,
            decodedBodySize: timing.decodedBodySize,
            transferSize: timing.transferSize,
          } : null,
        };
        try {
          renderMetrics(role, result);
        } catch (renderErr) {
          result.renderError = String(renderErr && renderErr.message || renderErr);
        }
        resolve(result);
      };

      img.addEventListener('load', () => { finish(true); }, { once: true });
      img.addEventListener('error', () => { finish(false, '图片 error 事件（网络或解码失败）'); }, { once: true });
      timer = setTimeout(() => finish(false, '加载超时（10s）'), 10000);

      // 唯一一次 src 赋值：该席该版的唯一网络请求。
      img.src = meta.url;
    });
  }

  async function runMatrixOnce() {
    const runStart = performance.now();
    setRunState('正在交错请求两席同名素材…', 'running');
    els.overall.className = 'overall overall-pending';
    els.overall.textContent = '执行中…';
    els.checkList.innerHTML = '';
    els.jsonReport.textContent = '（执行中…）';

    // 次序交换：先赋值的席位先发起请求；两个 src 在同一同步段内连续设置，浏览器侧交错。
    const orderedRoles = config.order === 'reader-first'
      ? ['reader', 'studio']
      : ['studio', 'reader'];

    const pending = orderedRoles.map((role, idx) =>
      loadSeat(role, runStart).then((r) => {
        r.orderIndex = idx + 1;
        return r;
      }));
    const [studio, reader] = await Promise.all(pending);

    const checks = [];
    const addCheck = (id, label, passed, detail) => checks.push({ id, label, passed: Boolean(passed), detail });

    addCheck(
      'both-decode-2',
      '两席图片均解码为 2 像素宽',
      studio.decoded && studio.naturalWidth === 2 && reader.decoded && reader.naturalWidth === 2,
      `制作席 ${studio.naturalWidth}×${studio.naturalHeight}；普通席 ${reader.naturalWidth}×${reader.naturalHeight}`,
    );
    addCheck(
      'studio-response-start',
      '制作席 responseStart > 0（真实响应起点可见）',
      !!studio.timing && studio.timing.responseStart > 0,
      studio.timing ? `responseStart=${studio.timing.responseStart}` : '无计时条目',
    );
    addCheck(
      'studio-body-length',
      '制作席 encodedBodySize / decodedBodySize 均 > 0（真实正文长度）',
      !!studio.timing && studio.timing.encodedBodySize > 0 && studio.timing.decodedBodySize > 0,
      studio.timing
        ? `encodedBodySize=${studio.timing.encodedBodySize}，decodedBodySize=${studio.timing.decodedBodySize}`
        : '无计时条目',
    );
    addCheck(
      'reader-response-start-zero',
      '普通席 responseStart === 0',
      !!reader.timing && reader.timing.responseStart === 0,
      reader.timing ? `responseStart=${reader.timing.responseStart}` : '无计时条目',
    );
    addCheck(
      'reader-body-zero',
      '普通席 encodedBodySize / decodedBodySize / transferSize 均为 0',
      !!reader.timing
        && reader.timing.encodedBodySize === 0
        && reader.timing.decodedBodySize === 0
        && reader.timing.transferSize === 0,
      reader.timing
        ? `encoded=${reader.timing.encodedBodySize}，decoded=${reader.timing.decodedBodySize}，transfer=${reader.timing.transferSize}`
        : '无计时条目',
    );
    addCheck(
      'one-request-per-seat',
      '每席本次仅 1 条同名资源计时条目（无重复/探针请求）',
      studio.entryCount === 1 && reader.entryCount === 1,
      `制作席条目数=${studio.entryCount}；普通席条目数=${reader.entryCount}`,
    );
    addCheck(
      'order',
      `本次访问次序：${orderedRoles.map((r) => ROLE_META[r].name).join(' → ')}`,
      true,
      `order=${config.order}，修订标记=${config.revisionLabel}`,
    );

    const pass = checks.every((c) => c.passed);
    const report = {
      generatedAt: new Date().toISOString(),
      userAgent: navigator.userAgent,
      origin: window.location.origin,
      config: { ...config, orderedRoles },
      pass,
      checks,
      seats: { studio, reader },
    };
    window.__MATRIX_RESULT__ = report;
    els.jsonReport.textContent = JSON.stringify(report, null, 2);
    els.checkList.innerHTML = '';
    for (const c of checks) {
      const li = document.createElement('li');
      li.className = c.passed ? 'check-pass' : 'check-fail';
      const mark = document.createElement('span');
      mark.className = 'check-mark';
      mark.textContent = c.passed ? '✓' : '✗';
      const text = document.createElement('span');
      text.textContent = `${c.label} —— ${c.detail}`;
      li.appendChild(mark);
      li.appendChild(text);
      els.checkList.appendChild(li);
    }
    els.overall.className = 'overall ' + (pass ? 'overall-pass' : 'overall-fail');
    els.overall.textContent = pass
      ? 'PASS：公开样例约定全部满足（两席 2px 解码；制作席计时真实可见；普通席两项为零）'
      : 'FAIL：存在未满足项，见下方清单与 JSON';
    setRunState(pass ? '核验通过' : '核验未通过', pass ? 'ok' : 'bad');
    return report;
  }

  // 顶层兜底：任何意外都落定为 pass=false 的报告，保证 CDP awaitPromise 一定返回。
  async function runMatrix() {
    try {
      return await runMatrixOnce();
    } catch (err) {
      const report = {
        generatedAt: new Date().toISOString(),
        origin: window.location.origin,
        config: { ...config },
        pass: false,
        fatal: true,
        checks: [{ id: 'fatal', label: '核验流程异常', passed: false, detail: String(err && err.stack || err) }],
        seats: { studio: null, reader: null },
      };
      window.__MATRIX_RESULT__ = report;
      try { els.jsonReport.textContent = JSON.stringify(report, null, 2); } catch { /* ignore */ }
      els.overall.className = 'overall overall-fail';
      els.overall.textContent = `FAIL：核验流程异常：${err && err.message || err}`;
      setRunState('核验异常', 'bad');
      return report;
    }
  }

  window.runMatrix = runMatrix;
  window.__MATRIX_RESULT__ = null;
  if (config.autorun) {
    window.__matrixPromise = runMatrix();
  } else {
    window.__matrixPromise = Promise.resolve(null);
  }
})();
