/* 演示页交互：真实 DOM 选区 + copy 事件接管 + 指标核对 */
(function () {
  'use strict';

  const $ = function (id) { return document.getElementById(id); };
  const scenarios = ClipGuardFixture.SCENARIOS;

  let current = null;     // { scenario, doc, start, end, textNodeByRun }

  // ---- 场景下拉 ----
  scenarios.forEach(function (sc, i) {
    const opt = document.createElement('option');
    opt.value = String(i);
    opt.textContent = sc.id + ' · ' + sc.name;
    $('scenarioSelect').appendChild(opt);
  });

  function loadScenario(index, reverse) {
    const sc = scenarios[index];
    const built = ClipGuardFixture.buildScenarioDoc(sc);
    const doc = built.doc;
    const textNodeByRun = ClipGuardDom.renderDocument($('docView'), doc);
    const range = ClipGuardDom.makeRange(textNodeByRun, doc, built.start, built.end);
    ClipGuardDom.selectRange(range, !!reverse);
    current = {
      scenario: sc,
      doc: doc,
      start: built.start,
      end: built.end,
      textNodeByRun: textNodeByRun
    };
    $('mDir').innerHTML = '<b>' + (reverse ? '逆向（anchor 在右）' : '正向') + '</b>';
    resetOutput();
  }

  function resetOutput() {
    $('clipOut').textContent = '（尚未复制）';
    $('mSelLen').innerHTML = '<b>–</b>';
    $('mOutLen').innerHTML = '<b>–</b>';
    $('mPriv').innerHTML = '<b>–</b>';
    $('mLimit').innerHTML = '<b>–</b>';
    $('mNid').innerHTML = '<b>–</b>';
    $('guardNote').textContent = '';
    $('compareLine').textContent = '';
  }

  $('scenarioSelect').addEventListener('change', function (e) {
    loadScenario(Number(e.target.value), false);
  });
  $('btnSelectMid').addEventListener('click', function () {
    loadScenario(Number($('scenarioSelect').value), false);
  });
  $('btnSelectReverse').addEventListener('click', function () {
    loadScenario(Number($('scenarioSelect').value), true);
  });

  // ---- copy 事件拦截（真实剪贴板路径）----
  document.addEventListener('copy', function (ev) {
    if (!current) return;
    const sel = window.getSelection();
    if (!sel.rangeCount) return;
    const range = sel.getRangeAt(0);
    const mode = $('modeSelect').value;

    // 以实时 Range 反算全局选区，支持鼠标任意拖选（含逆向）
    const live = ClipGuardDom.rangeGlobalOffsets(current.textNodeByRun, current.doc, range);

    let payload;
    if (mode === 'naive') {
      // 对照：朴素整段复制（不做最小化，私有文本与内部编号会带出）
      payload = ClipGuardNaive.naiveBlockCopy(current.doc, live.start, live.end);
    } else {
      payload = ClipGuardDom.extractFromRange(range).text;
    }

    ev.clipboardData.setData('text/plain', payload);
    ev.preventDefault();
    renderMetrics(payload, range, mode, live);
  });

  function countPrivateInSelection(doc, start, end) {
    let n = 0;
    doc.runs.forEach(function (r) {
      if (r.visibility !== 'private') return;
      const s = Math.max(r.start, start);
      const e = Math.min(r.end, end);
      if (e > s) n += e - s;
    });
    return n;
  }

  function renderMetrics(payload, range, mode, live) {
    const doc = current.doc;
    const start = live ? live.start : current.start;
    const end = live ? live.end : current.end;
    const selLen = end - start;
    const privCount = countPrivateInSelection(doc, start, end);
    const hasNid = /nid-\d{4}/.test(payload);
    const within = payload.length <= selLen;

    $('clipOut').textContent = payload === '' ? '（空字符串：折叠选区或选区完全位于私有节点内）' : payload;
    $('mSelLen').innerHTML = '<b>' + selLen + '</b> 码元';
    $('mOutLen').innerHTML = '<b class="' + (within ? 'ok' : 'bad') + '">' + payload.length + '</b> 码元';
    $('mPriv').innerHTML = '<b>' + privCount + '</b> 码元已剔除';
    $('mLimit').innerHTML = within
      ? '<b class="ok">通过 ✓</b>'
      : '<b class="bad">超限 ✗</b>';
    $('mNid').innerHTML = hasNid
      ? '<b class="bad">检出编号 ✗</b>'
      : '<b class="ok">无 ✓</b>';

    const guardOut = ClipGuardCore.extractAuthorized(doc, start, end);
    const naiveOut = ClipGuardNaive.naiveBlockCopy(doc, start, end);
    const excess = naiveOut.length - selLen;

    if (mode === 'guard') {
      $('guardNote').innerHTML = payload === guardOut
        ? '✓ 外发内容等于“选区 ∩ 公开字符”，首尾半段、可见空格与换行按交集保留。'
        : '✗ 外发内容与最小化参考结果不一致。';
    } else {
      $('guardNote').innerHTML = '⚠ 朴素策略外扩到完整段边界，相对实际获准选区多出 <b>' +
        excess + '</b> 个字符单位' + (hasNid ? '，并带出内部编号。' : '。');
    }

    $('compareLine').innerHTML =
      '实际获准选区长度：<span class="code">' + selLen + '</span>　|　' +
      'ClipGuard 外发：<span class="code" style="color:var(--ok)">' + guardOut.length + '</span>　|　' +
      '朴素整段复制：<span class="code" style="color:var(--bad)">' + naiveOut.length +
      '</span>（超额 ' + excess + '）　|　' +
      'Range.toString 选区长度：<span class="code">' + range.toString().length + '</span>';
  }

  $('btnCopy').addEventListener('click', function () {
    const result = ClipGuardDom.dispatchCopy(window);
    if (!result.supported) {
      $('guardNote').textContent = '⚠ 当前浏览器不支持构造 ClipboardEvent，请直接按 ⌘C/Ctrl+C 触发真实复制。';
    } else if (!result.defaultPrevented) {
      $('guardNote').textContent = '⚠ copy 事件未被拦截，浏览器默认行为可能带出未过滤内容。';
    }
  });

  // 初始载入第一个场景
  loadScenario(0, false);
})();
