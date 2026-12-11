// 入口页 index.html 的装配代码：样例自动核验、两轮帧界演示、交互实验台、真实时间线台账。
// 全部使用原生 DOM API 与本仓库 ESM 模块；不请求任何外部资源。

import {
  formatMs,
  mergeIntervals,
  parseIntervalText,
  summarizeIntervals,
} from './core/interval.js';
import {
  SAMPLE_INTERVALS,
  DEFAULT_CUSTOM_TEXT,
  FOREIGN_RECORD,
  ROUND_ONE_EVENTS,
  ROUND_TWO_EVENTS,
} from './core/scenarios.js';
import {
  executeRound,
  ensureForeignRecord,
  timelineLedger,
  OUR_CHANNEL,
  FOREIGN_NAME,
} from './timeline/recorder.js';

const perf = globalThis.performance;

/* ───────────────────────── DOM 小工具 ───────────────────────── */

function h(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key === 'html') node.innerHTML = value;
    else if (key.startsWith('on') && typeof value === 'function') {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value !== null && value !== undefined && value !== false) {
      node.setAttribute(key, String(value));
    }
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === null || child === undefined || child === false) continue;
    node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function pct(value, min, max) {
  if (max === min) return 50;
  return ((value - min) / (max - min)) * 100;
}

function niceStep(range, targetTicks = 8) {
  if (range <= 0) return 1;
  const raw = range / targetTicks;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const norm = raw / mag;
  const step = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10;
  return step * mag;
}

/**
 * 渲染区间轨道。
 * @param {HTMLElement} trackEl 轨道容器
 * @param {HTMLElement} [axisEl] 刻度容器
 * @param {Array<{start:number,end:number,label?:string,cls?:string,zero?:boolean}>} segments
 * @param {{min:number,max:number}} domain
 */
function renderTrack(trackEl, axisEl, segments, domain) {
  clearNode(trackEl);
  if (axisEl) clearNode(axisEl);
  const { min, max } = domain;

  for (const seg of segments) {
    const left = pct(seg.start, min, max);
    const width = Math.max(0, pct(seg.end, min, max) - left);
    const isZero = seg.end <= seg.start || seg.zero;
    const bar = h('div', {
      class: `seg ${seg.cls || 'c1'}${isZero ? ' zero' : ''}`,
      title: `${seg.label || ''} [${formatMs(seg.start)}, ${formatMs(seg.end)})`,
      'data-start': seg.start,
      'data-end': seg.end,
    });
    if (isZero) {
      bar.style.left = `calc(${left}% - 5px)`;
      bar.style.width = '10px';
      bar.textContent = '0';
    } else {
      bar.style.left = `${left}%`;
      bar.style.width = `${width}%`;
      bar.textContent = seg.label ? seg.label : `[${formatMs(seg.start)},${formatMs(seg.end)})`;
      // 过窄的条不显示文字，靠 title 与图例说明
      if (width < 7) bar.textContent = '';
    }
    trackEl.appendChild(bar);
  }

  if (axisEl) {
    const step = niceStep(max - min);
    const first = Math.ceil(min / step) * step;
    for (let t = first; t <= max + 1e-9; t += step) {
      const tick = h('span', { class: 'axis-tick', style: `left:${pct(t, min, max)}%`, text: formatMs(t) });
      axisEl.appendChild(tick);
    }
  }
}

function domainOf(intervalLists, padRatio = 0.06) {
  let min = Infinity;
  let max = -Infinity;
  for (const list of intervalLists) {
    for (const iv of list) {
      min = Math.min(min, iv.start);
      max = Math.max(max, iv.end);
    }
  }
  if (!Number.isFinite(min)) return { min: 0, max: 1 };
  if (max === min) {
    min -= 1;
    max += 1;
  }
  const pad = (max - min) * padRatio;
  return { min: Math.max(0, min - pad), max: max + pad };
}

function eventChip(ev) {
  const isOpen = ev.kind === 'open' || ev.kind === 'start';
  return h('span', {
    class: `event-chip ${isOpen ? 'open' : 'close'}`,
    title: isOpen ? '标签打开（曝光开始）' : '标签关闭（曝光结束）',
    text: `${isOpen ? '开' : '关'} ${ev.label} @${formatMs(ev.t)}`,
  });
}

function renderEventStream(container, events) {
  clearNode(container);
  for (const ev of events) container.appendChild(eventChip(ev));
}

function pill(text, tone = 'gray') {
  return h('span', { class: `pill ${tone}`, text });
}

function kvTable(rows) {
  const tbody = h('tbody');
  for (const [k, v, tone] of rows) {
    tbody.appendChild(h('tr', {}, [
      h('td', { class: 'result-meta', text: k }),
      h('td', { class: 'num' }, [pill(String(v), tone || 'gray')]),
    ]));
  }
  return h('table', { class: 'data' }, [h('thead', {}, [h('tr', {}, [h('th', { text: '项目' }), h('th', { class: 'num', text: '值' })])]), tbody]);
}

/* ───────────────────────── 1. 题面样例核验 ───────────────────────── */

const els = {
  sampleTotal: document.getElementById('sample-total'),
  sampleMeta: document.getElementById('sample-meta'),
  sampleVerdict: document.getElementById('sample-verdict'),
  sampleVerdictText: document.getElementById('sample-verdict-text'),
  sampleRawTrack: document.getElementById('sample-raw-track'),
  sampleAxis: document.getElementById('sample-axis'),
  sampleMergedTrack: document.getElementById('sample-merged-track'),
  sampleMergedAxis: document.getElementById('sample-merged-axis'),
  sampleMergedLabel: document.getElementById('sample-merged-label'),
  mBefore: document.getElementById('m-before'),
  mAfter: document.getElementById('m-after'),
  mMarks: document.getElementById('m-marks'),
  mForeign: document.getElementById('m-foreign'),
  mergedTbody: document.querySelector('#sample-merged-table tbody'),
  snapshotTbody: document.querySelector('#sample-snapshot-table tbody'),
  btnRerun: document.getElementById('btn-rerun-sample'),
  btnRefreshLedger: document.getElementById('btn-refresh-ledger'),
  roundCard1: document.getElementById('round-card-1'),
  roundCard2: document.getElementById('round-card-2'),
  round1Status: document.getElementById('round-1-status'),
  round2Status: document.getElementById('round-2-status'),
  round1Body: document.getElementById('round-1-body'),
  round2Body: document.getElementById('round-2-body'),
  roundLog: document.getElementById('round-log'),
  roundVerdict: document.getElementById('round-verdict'),
  btnRunRounds: document.getElementById('btn-run-rounds'),
  roundsHint: document.getElementById('rounds-hint'),
  liveTbody: document.querySelector('#live-ledger-table tbody'),
  liveOur: document.getElementById('live-our-residual'),
  liveForeign: document.getElementById('live-foreign-count'),
  customInput: document.getElementById('custom-input'),
  customTimeline: document.getElementById('custom-timeline'),
  customResult: document.getElementById('custom-result'),
  btnCustomRun: document.getElementById('btn-custom-run'),
  btnCustomReset: document.getElementById('btn-custom-reset'),
};

let sampleSummary = null;

function renderSample(summary) {
  sampleSummary = summary;
  window.__SAMPLE_RESULT__ = summary;

  els.sampleTotal.textContent = formatMs(summary.totalMs);
  els.sampleTotal.dataset.totalMs = String(summary.totalMs);
  const mergedText = summary.merged.map((m) => `[${formatMs(m.start)}, ${formatMs(m.end)})`).join('、');
  els.sampleMeta.innerHTML = '';
  els.sampleMeta.append(
    document.createTextNode(`并集段：`),
    h('b', { text: mergedText }),
    document.createTextNode(`　合计 `),
    h('b', { text: `${formatMs(summary.totalMs)} ms` }),
    document.createTextNode(`；零长度记录已丢弃 ${summary.emptyCount} 条。`),
  );

  els.sampleVerdict.classList.remove('pending', 'pass', 'fail');
  if (summary.ok) {
    els.sampleVerdict.classList.add('pass');
    els.sampleVerdictText.textContent = '核验通过：本轮残留 0，other/window 保留';
  } else {
    els.sampleVerdict.classList.add('fail');
    els.sampleVerdictText.textContent = '核验未通过，请查看计数';
  }

  const tl = summary.timeline;
  els.mBefore.textContent = String(tl.beforeMeasureCount);
  els.mAfter.textContent = String(tl.afterMeasureResidual);
  els.mMarks.textContent = String(tl.afterMarkResidual);
  els.mForeign.textContent = String(tl.foreignAfter);
  els.mForeign.className = `v ${tl.foreignAfter === 1 ? 'keep' : ''}`;

  // 轨道：固定使用题面 0..14ms 轴，便于与题面数字对照
  const domain = { min: 0, max: 14 };
  const rawSegs = SAMPLE_INTERVALS.map((iv, i) => ({
    start: iv.start,
    end: iv.end,
    label: `[${formatMs(iv.start)},${formatMs(iv.end)})`,
    cls: `c${(i % 4) + 1}`,
  }));
  renderTrack(els.sampleRawTrack, els.sampleAxis, rawSegs, domain);
  renderTrack(
    els.sampleMergedTrack,
    els.sampleMergedAxis,
    summary.merged.map((m) => ({ start: m.start, end: m.end, label: `[${formatMs(m.start)},${formatMs(m.end)})`, cls: 'merged' })),
    domain,
  );
  els.sampleMergedLabel.textContent = `[0,10) · 共 ${formatMs(summary.totalMs)} ms`;

  // 合并段表格（含被丢弃的零长度记录）
  clearNode(els.mergedTbody);
  for (const m of summary.merged) {
    els.mergedTbody.appendChild(h('tr', {}, [
      h('td', { class: 'mono', text: `[${formatMs(m.start)}, ${formatMs(m.end)})` }),
      h('td', { class: 'num', text: formatMs(m.length) }),
      h('td', {}, [pill('并集保留', 'green')]),
    ]));
  }
  const empty = SAMPLE_INTERVALS.filter((iv) => iv.end <= iv.start);
  for (const iv of empty) {
    els.mergedTbody.appendChild(h('tr', {}, [
      h('td', { class: 'mono', text: `[${formatMs(iv.start)}, ${formatMs(iv.end)})` }),
      h('td', { class: 'num', text: '0' }),
      h('td', {}, [pill('零长度丢弃', 'amber')]),
    ]));
  }

  // 清理前快照表
  clearNode(els.snapshotTbody);
  if (tl.snapshot.length === 0) {
    els.snapshotTbody.appendChild(h('tr', {}, [h('td', { colspan: '3', class: 'result-meta', text: '无快照' })]));
  }
  for (const row of tl.snapshot) {
    els.snapshotTbody.appendChild(h('tr', {}, [
      h('td', { class: 'mono', text: row.name }),
      h('td', { class: 'num', text: formatMs(row.startTime) }),
      h('td', { class: 'num' }, [h('b', { text: formatMs(row.duration) }), document.createTextNode(' ms')]),
    ]));
  }
}

function runSampleVerification() {
  // 先由“其他业务”写入同名后缀记录（幂等）；本实验的清理永远不按后缀通配。
  ensureForeignRecord(perf, FOREIGN_RECORD);
  const summary = executeRound({ perf, round: 1, intervals: SAMPLE_INTERVALS });
  renderSample(summary);
  refreshLedger();
  return summary;
}

/* ───────────────────────── 2. 真实时间线台账 ───────────────────────── */

function refreshLedger() {
  const ledger = timelineLedger(perf);
  clearNode(els.liveTbody);
  const rows = [
    ...ledger.measures.map((e) => ['measure', e.name, e.duration, e.startTime]),
    ...ledger.marks.map((e) => ['mark', e.name, null, e.startTime]),
  ];
  if (rows.length === 0) {
    els.liveTbody.appendChild(h('tr', {}, [
      h('td', { colspan: '4', class: 'result-meta', text: '当前时间线没有 mark/measure 条目：本轮条目已全部精确清除。' }),
    ]));
  }
  for (const [type, name, duration, startTime] of rows) {
    const isOurs = name === OUR_CHANNEL;
    const isForeign = name === FOREIGN_NAME;
    els.liveTbody.appendChild(h('tr', {}, [
      h('td', {}, [pill(type, type === 'measure' ? 'blue' : 'gray')]),
      h('td', { class: 'mono' }, [
        document.createTextNode(name),
        isForeign ? h('span', { style: 'margin-left:8px' }, [pill('他业务保留', 'green')]) : null,
        isOurs ? h('span', { style: 'margin-left:8px' }, [pill('本轮', 'blue')]) : null,
      ]),
      h('td', { class: 'num', text: duration === null ? '—' : formatMs(duration) }),
      h('td', { class: 'num', text: formatMs(startTime) }),
    ]));
  }
  els.liveOur.textContent = String(ledger.ourChannelResidual);
  els.liveOur.className = `v ${ledger.ourChannelResidual === 0 ? 'zero-ok' : ''}`;
  els.liveForeign.textContent = String(ledger.foreignCount);
  els.liveForeign.className = `v ${ledger.foreignCount >= 1 ? 'keep' : ''}`;
  return ledger;
}

/* ───────────────────────── 3. 两轮帧界演示 ───────────────────────── */

const nextFrame = () => new Promise((resolve) => requestAnimationFrame(() => resolve()));

function logLine(text, tone = '') {
  const line = h('div', { class: tone ? `t-${tone}` : '', text });
  els.roundLog.appendChild(line);
  els.roundLog.scrollTop = els.roundLog.scrollHeight;
}

function setRoundCardState(n, state) {
  const card = n === 1 ? els.roundCard1 : els.roundCard2;
  const status = n === 1 ? els.round1Status : els.round2Status;
  card.classList.remove('running', 'done');
  if (state === 'running') {
    card.classList.add('running');
    status.className = 'pill blue';
    status.textContent = '帧内记录中…';
  } else if (state === 'done') {
    card.classList.add('done');
    status.className = 'pill green';
    status.textContent = '汇总并清理完成';
  } else {
    status.className = 'pill gray';
    status.textContent = '待运行';
  }
}

function renderRoundBody(n, summary) {
  const body = n === 1 ? els.round1Body : els.round2Body;
  clearNode(body);
  const tl = summary.timeline;
  body.append(
    h('div', { style: 'margin:6px 0 8px' }, [
      document.createTextNode('整场实际曝光：'),
      h('b', { style: 'font-size:18px;color:var(--brand-deep);font-family:var(--mono)', text: `${formatMs(summary.totalMs)} ms` }),
      document.createTextNode(`　合并段 ${summary.merged.length} 段（空记录 ${summary.emptyCount}）`),
    ]),
    kvTable([
      ['原始逐段记录数', `${summary.rawCount} 条`, 'blue'],
      ['清理前度量 / 标记', `${tl.beforeMeasureCount} / ${tl.beforeMarkCount}`, 'gray'],
      ['本轮度量残留', String(tl.afterMeasureResidual), tl.afterMeasureResidual === 0 ? 'green' : 'red'],
      ['本轮短标签残留', String(tl.afterMarkResidual), tl.afterMarkResidual === 0 ? 'green' : 'red'],
      ['other/window 留存', String(tl.foreignAfter), tl.foreignAfter === 1 ? 'green' : 'red'],
      ['时间戳模式', tl.timestampMode === 'synthetic-timestamps' ? '合成毫秒映射' : '标记对真实时钟', 'gray'],
    ]),
  );
  if (summary.warnings.length) {
    body.appendChild(h('div', { class: 'notice warn', text: `配对告警：${summary.warnings.join('；')}` }));
  }
}

let roundsRunning = false;

async function runTwoRounds() {
  if (roundsRunning) return;
  roundsRunning = true;
  els.btnRunRounds.disabled = true;
  els.roundsHint.textContent = '正在按帧调度…';
  clearNode(els.roundLog);
  els.roundVerdict.innerHTML = '';
  setRoundCardState(1, 'idle');
  setRoundCardState(2, 'idle');
  clearNode(els.round1Body);
  clearNode(els.round2Body);
  els.round1Body.textContent = '等待帧回调…';
  els.round2Body.textContent = '等待第一轮帧界完成。';

  try {
    ensureForeignRecord(perf, FOREIGN_RECORD);
    logLine('▸ 已确认他业务记录 other/window 存在；本演示不会对它执行任何清理。', 't-info');

    logLine('▸ 等待第 1 个 requestAnimationFrame 帧边界…', 't-dim');
    await nextFrame();

    setRoundCardState(1, 'running');
    logLine('[FRAME 1] 第一轮：按事件流配对区间 → 并集汇总 → 写入短标签 s0/e0… 与 exposure/window', 't-info');
    const r1 = executeRound({ perf, round: 1, events: ROUND_ONE_EVENTS });
    renderRoundBody(1, r1);
    setRoundCardState(1, 'done');
    logLine(
      `[FRAME 1] 结果：并集 [0,10) = ${r1.totalMs}ms；清理前 ${r1.timeline.beforeMeasureCount} 条度量，` +
        `清理后度量残留 ${r1.timeline.afterMeasureResidual}、标记残留 ${r1.timeline.afterMarkResidual}；other/window=${r1.timeline.foreignAfter}。`,
      r1.ok ? 't-ok' : 't-warn',
    );
    logLine('[FRAME 1 末] clearMeasures("exposure/window") + clearMarks("s0"…"e3")；内部明细台账随函数返回释放，可回收。', 't-dim');

    await nextFrame();
    await nextFrame();
    logLine('[帧界] 第二轮开始：短标签名与通道名原样复用（第一轮残留已为 0，无同名旧条目干扰）。', 't-info');

    setRoundCardState(2, 'running');
    logLine('[FRAME 2] 第二轮：W1/W2 嵌套且关闭顺序相反（W2 先关、W1 后关）…', 't-info');
    const r2 = executeRound({ perf, round: 2, events: ROUND_TWO_EVENTS });
    renderRoundBody(2, r2);
    setRoundCardState(2, 'done');
    logLine(
      `[FRAME 2] 结果：并集 [0,13) = ${r2.totalMs}ms；清理后度量残留 ${r2.timeline.afterMeasureResidual}、` +
        `标记残留 ${r2.timeline.afterMarkResidual}；other/window=${r2.timeline.foreignAfter}。`,
      r2.ok ? 't-ok' : 't-warn',
    );

    const ledger = refreshLedger();
    const allOk = r1.ok && r2.ok && ledger.foreignCount === 1 && ledger.ourChannelResidual === 0;
    window.__TWO_ROUNDS_RESULT__ = { r1, r2, ledger, allOk };

    els.roundVerdict.innerHTML = '';
    els.roundVerdict.appendChild(
      h('div', { class: `notice ${allOk ? 'good' : 'warn'}` }, [
        h('b', { text: allOk ? '✔ 两轮核验全部通过：' : '✘ 存在异常：' }),
        document.createTextNode(
          '两轮本轮曝光条目残留均为 0；短标签名跨轮复用成功；他业务 other/window 记录全程保留 1 条。',
        ),
      ]),
    );
    els.roundsHint.textContent = '演示完成，可再次运行';
    logLine(allOk ? '✔ 两轮演示完成，全部契约满足。' : '✘ 存在未满足契约，请查看上方计数。', allOk ? 't-ok' : 't-warn');
  } catch (err) {
    logLine(`✘ 演示异常：${err?.message ?? err}`, 't-warn');
    els.roundVerdict.appendChild(h('div', { class: 'notice warn', text: `异常：${err?.message ?? err}` }));
  } finally {
    roundsRunning = false;
    els.btnRunRounds.disabled = false;
  }
}

/* ───────────────────────── 4. 交互实验台 ───────────────────────── */

let customRoundSeq = 100;

function runCustom() {
  clearNode(els.customResult);
  const { intervals, errors } = parseIntervalText(els.customInput.value);

  if (errors.length) {
    els.customResult.appendChild(
      h('div', { class: 'notice warn', text: `存在无法解析的行：${errors.join('；')}` }),
    );
  }
  if (intervals.length === 0) {
    els.customResult.appendChild(h('div', { class: 'notice info', text: '没有可计算的区间，请至少输入一行，例如 [0,7)。' }));
    return;
  }

  const summary = summarizeIntervals(intervals);
  let tlSummary = null;
  if (els.customTimeline.checked) {
    ensureForeignRecord(perf, FOREIGN_RECORD);
    tlSummary = executeRound({ perf, round: (customRoundSeq += 1), intervals });
    refreshLedger();
  }

  const domain = domainOf([summary.merged.length ? summary.merged : intervals]);
  const trackWrap = h('div', { class: 'track-block' }, [
    h('div', { class: 'track-label' }, [h('span', { text: '自定义区间轨道' }), h('span', { text: `轴 ${formatMs(domain.min)}–${formatMs(domain.max)} ms` })]),
    h('div', { class: 'track', 'data-testid': 'custom-track' }),
    h('div', { class: 'axis' }),
  ]);
  renderTrack(trackWrap.querySelector('.track'), trackWrap.querySelector('.axis'), [
    ...intervals.map((iv, i) => ({ start: iv.start, end: iv.end, cls: `c${(i % 4) + 1}`, label: `[${formatMs(iv.start)},${formatMs(iv.end)})` })),
    ...summary.merged.map((m) => ({ start: m.start, end: m.end, cls: 'merged' })),
  ], domain);

  const verdict = h('div', {
    class: `notice ${tlSummary ? (tlSummary.ok ? 'good' : 'warn') : 'info'}`,
  }, [
    h('b', { text: `并集总时长：${formatMs(summary.totalMs)} ms` }),
    document.createTextNode(`　输入 ${summary.rawCount} 条，空区间 ${summary.emptyCount} 条，合并为 ${summary.merged.length} 段：`),
    h('code', { text: summary.merged.map((m) => `[${formatMs(m.start)},${formatMs(m.end)})`).join('、') || '∅' }),
    tlSummary
      ? document.createTextNode(
          `　时间线核验：清理前 ${tlSummary.timeline.beforeMeasureCount} 条 → 本轮残留 ${tlSummary.timeline.afterMeasureResidual}，` +
            `短标签残留 ${tlSummary.timeline.afterMarkResidual}，other/window=${tlSummary.timeline.foreignAfter}。`,
        )
      : document.createTextNode('　（未写入时间线）'),
  ]);

  els.customResult.append(verdict, trackWrap);
  window.__CUSTOM_RESULT__ = { summary, timeline: tlSummary };
}

/* ───────────────────────── 初始化与对外 API ───────────────────────── */

function init() {
  els.customInput.value = DEFAULT_CUSTOM_TEXT;
  renderEventStream(document.getElementById('round-1-events'), ROUND_ONE_EVENTS);
  renderEventStream(document.getElementById('round-2-events'), ROUND_TWO_EVENTS);

  els.btnRerun.addEventListener('click', () => {
    els.btnRerun.disabled = true;
    try {
      runSampleVerification();
    } finally {
      els.btnRerun.disabled = false;
    }
  });
  els.btnRefreshLedger.addEventListener('click', refreshLedger);
  els.btnRunRounds.addEventListener('click', runTwoRounds);
  els.btnCustomRun.addEventListener('click', runCustom);
  els.btnCustomReset.addEventListener('click', () => {
    els.customInput.value = DEFAULT_CUSTOM_TEXT;
    runCustom();
  });

  // 页面加载即执行公开样例核验（无头浏览器抓取 index.html 时即可看到 10ms 与零残留）。
  try {
    runSampleVerification();
  } catch (err) {
    els.sampleVerdict.classList.add('fail');
    els.sampleVerdictText.textContent = `样例核验执行异常：${err?.message ?? err}`;
    console.error('[ExposureLab] sample verification failed', err);
  }

  // 便于控制台与自动化脚本驱动
  window.ExposureLab = {
    version: '1.0.0',
    runSampleVerification,
    runTwoRounds,
    runCustom,
    compute: (input) => summarizeIntervals(input),
    merge: mergeIntervals,
    timeline: () => timelineLedger(perf),
    constants: { OUR_CHANNEL, FOREIGN_NAME, SAMPLE_INTERVALS, ROUND_ONE_EVENTS, ROUND_TWO_EVENTS },
  };

  // 方便无头核验：index.html?autorounds=1 时自动跑两轮演示。
  if (new URLSearchParams(window.location.search).has('autorounds')) {
    setTimeout(() => runTwoRounds(), 50);
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init, { once: true });
} else {
  init();
}
