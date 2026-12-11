import Reassembler, { STATUS } from '../src/reassembler.js';

const BATCH_SEED = ['A', 'B'];
const SPEED_LABELS = (value) => `${value} ms`;
const MAX_LOG_ROWS = 300;
const MAX_BODY_CELLS = 400;

/**
 * The page owns exactly one Reassembler. Published bodies go straight into a
 * downstream sink (a separate holder object), so the page buffer only keeps
 * bodies for distinct numbers still stuck behind a gap.
 */
const downstream = {
  log: [], // downstream-owned confirmed records; body kept by downstream
  received: 0,
  notify() {},
};

const engine = new Reassembler({
  sink(record) {
    downstream.log.push(record);
    downstream.received += 1;
    if (downstream.log.length > 500) downstream.log.splice(0, downstream.log.length - 500);
    downstream.notify();
  },
});

const state = {
  speed: 300,
  playing: false,
  queue: [],
  timer: null,
  receiptRows: [],
  receiptSeq: 0,
};

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */

function el(id) {
  return document.getElementById(id);
}

function text(value) {
  return String(value);
}

function makeButton(label, onClick, className) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = label;
  if (className) button.className = className;
  button.addEventListener('click', onClick);
  return button;
}

/* ------------------------------------------------------------------ */
/* Rendering                                                           */
/* ------------------------------------------------------------------ */

function renderGauges() {
  const snap = engine.snapshot();
  const retained = snap.totals.retainedFullBodies;
  const pendingDistinct = snap.totals.pendingDistinct;

  el('retained-value').textContent = text(retained);
  el('pending-value').textContent = text(pendingDistinct);
  el('downstream-value').textContent = text(snap.totals.downstreamCount);
  el('duplicate-value').textContent = text(snap.totals.duplicates);
  el('violation-value').textContent = text(snap.totals.violations);

  const budget = el('gauge-retained');
  budget.dataset.retained = String(retained);
  budget.dataset.pending = String(pendingDistinct);
  budget.classList.toggle('over-budget', retained > pendingDistinct);
}

function buildCell(kind, labelText, bodyText) {
  const cell = document.createElement('div');
  cell.className = `cell ${kind}`;
  const indexLine = document.createElement('div');
  indexLine.className = 'cell-index';
  indexLine.textContent = labelText;
  if (bodyText !== undefined) {
    const body = document.createElement('div');
    body.className = 'cell-body';
    body.textContent = bodyText;
    cell.append(indexLine, body);
  } else {
    cell.append(indexLine);
  }
  return cell;
}

function renderBatch(batchData) {
  const section = document.createElement('article');
  section.className = 'batch-card';
  section.dataset.batch = batchData.id;
  section.dataset.testid = `batch-${batchData.id}`;

  const head = document.createElement('header');
  head.className = 'batch-head';
  const name = document.createElement('h3');
  name.textContent = `批 ${batchData.id}`;
  const meta = document.createElement('span');
  meta.className = 'batch-meta';
  meta.textContent = `已公布前缀 0…${batchData.publishedCount - 1}（共 ${batchData.publishedCount}） · 缓冲 ${batchData.pendingCount}`;
  head.append(name, meta);

  section.append(head);

  const strip = document.createElement('div');
  strip.className = 'prefix-strip';
  strip.dataset.testid = `prefix-${batchData.id}`;

  const publishedCount = batchData.publishedCount;
  const pendingMap = new Map(batchData.pending.map((entry) => [entry.index, entry.body]));
  const gapIndex = publishedCount;
  const horizon = Math.max(
    gapIndex,
    batchData.maxSeen,
    ...batchData.pending.map((entry) => entry.index),
  );

  const cellCount = Math.min(horizon + 1, MAX_BODY_CELLS);
  for (let index = 0; index < cellCount; index += 1) {
    if (index < publishedCount) {
      strip.append(buildCell('published', text(index), '已交给下游'));
    } else if (pendingMap.has(index)) {
      strip.append(buildCell('waiting', text(index), pendingMap.get(index)));
    } else {
      const cell = buildCell('gap', text(index));
      cell.title = `缺口：编号 ${index} 尚未到达，编号 ${index + 1} 及之后不予公布`;
      strip.append(cell);
    }
  }
  if (horizon + 1 > cellCount) {
    const more = document.createElement('div');
    more.className = 'cell more';
    more.textContent = `… 另有 ${horizon + 1 - cellCount} 个编号未显示（上限 ${MAX_BODY_CELLS}）`;
    strip.append(more);
  }

  const draftInfo = document.createElement('div');
  draftInfo.className = 'batch-foot';
  if (batchData.pendingCount > 0) {
    const lowest = Math.min(...batchData.pending.map((entry) => entry.index));
    draftInfo.textContent = `最近等待最小的是编号 ${lowest}；该批公布停在 ${gapIndex}。`;
  } else {
    draftInfo.textContent = `无缓冲；下一编号为 ${gapIndex}。`;
  }

  section.append(strip, draftInfo);
  return section;
}

function renderBatches() {
  const snap = engine.snapshot();
  const container = el('batches');
  container.replaceChildren();
  if (snap.batches.length === 0) {
    const empty = document.createElement('p');
    empty.className = 'empty';
    empty.textContent = '尚未收到任何消息。';
    container.append(empty);
    return;
  }
  for (const batch of snap.batches) container.append(renderBatch(batch));
}

function formatReceipt(row) {
  const index = row.index === null || row.index === undefined ? '—' : String(row.index);
  return `${row.batch ?? '—'} · #${index} · ${row.status}`;
}

function renderLog() {
  const list = el('delivery-log');
  list.replaceChildren();
  const rows = state.receiptRows.slice(-MAX_LOG_ROWS).reverse();
  for (const row of rows) {
    const item = document.createElement('li');
    item.className = `log-row status-${row.status.replace(/[^a-z-]/g, '-')}`;
    item.dataset.testid = 'log-row';

    const head = document.createElement('span');
    head.className = 'log-head';
    head.textContent = formatReceipt(row);

    const detail = document.createElement('span');
    detail.className = 'log-detail';
    if (row.publishedIndexes && row.publishedIndexes.length) {
      detail.textContent = `随之公布：${row.publishedIndexes.map((i) => `#${i}`).join(' ')}`;
    } else if (row.reason) {
      detail.textContent = row.reason;
    } else if (row.status === STATUS.PUBLISHED) {
      detail.textContent = '已交给下游';
    } else if (row.status === STATUS.BUFFERED) {
      detail.textContent = '保留，等待缺口';
    } else if (row.status === STATUS.DUPLICATE) {
      detail.textContent = '重复投递，未新增保留';
    }

    item.append(head);
    if (detail.textContent) item.append(detail);
    list.append(item);
  }
}

function renderAll() {
  renderGauges();
  renderBatches();
  renderLog();
}

/* ------------------------------------------------------------------ */
/* Delivery                                                            */
/* ------------------------------------------------------------------ */

function deliver(batch, index, body) {
  const receipt = engine.deliver(batch, index, body);
  state.receiptRows.push({
    seq: state.receiptSeq,
    batch: receipt.batch,
    index: receipt.index,
    status: receipt.status,
    reason: receipt.reason,
    publishedIndexes: receipt.publishedIndexes,
  });
  state.receiptSeq += 1;
  if (state.receiptRows.length > 5000) {
    state.receiptRows.splice(0, state.receiptRows.length - 5000);
  }
  renderAll();
  renderBatchControls();
  return receipt;
}

/** Compose a deterministic body for a synthetic message. */
function bodyFor(batch, index, salt = '') {
  return `${batch}-#${index}${salt ? ` ${salt}` : ''}`;
}

/* ------------------------------------------------------------------ */
/* Controls                                                            */
/* ------------------------------------------------------------------ */

function renderBatchControls() {
  const container = el('batch-controls');
  container.replaceChildren();
  for (const batchId of BATCH_SEED) {
    const snap = engine.snapshot();
    const info = snap.batches.find((batch) => batch.id === batchId);
    const nextShow = info ? Math.max(info.maxSeen + 1, info.publishedCount) : 0;

    const card = document.createElement('div');
    card.className = 'batch-control';

    const title = document.createElement('div');
    title.className = 'batch-control-title';
    title.textContent = `批 ${batchId} · 下一可送编号 ${nextShow}`;

    const row = document.createElement('div');
    row.className = 'button-row';

    row.append(
      makeButton(`送 #${nextShow}`, () => {
        deliver(batchId, nextShow, bodyFor(batchId, nextShow));
      }),
      makeButton(`补最小缺口`, () => {
        const fresh = engine.snapshot().batches.find((batch) => batch.id === batchId);
        if (!fresh || fresh.pendingCount === 0) {
          deliver(batchId, nextShow, bodyFor(batchId, nextShow));
          return;
        }
        const lowest = Math.min(...fresh.pending.map((entry) => entry.index));
        const missing = fresh.publishedCount;
        const remaining = Array.from({ length: lowest - missing }, (_, k) => missing + k);
        for (const target of remaining) {
          deliver(batchId, target, bodyFor(batchId, target));
        }
      }),
      makeButton(`重送最后已公布`, () => {
        const fresh = engine.snapshot().batches.find((batch) => batch.id === batchId);
        if (!fresh || fresh.publishedCount === 0) return;
        const last = fresh.publishedCount - 1;
        deliver(batchId, last, bodyFor(batchId, last));
      }),
      makeButton(`重送同号异文`, () => {
        const fresh = engine.snapshot().batches.find((batch) => batch.id === batchId);
        if (!fresh || fresh.publishedCount === 0) return;
        const last = fresh.publishedCount - 1;
        deliver(batchId, last, `${bodyFor(batchId, last)} [篡改]`);
      }),
    );

    card.append(title, row);
    container.append(card);
  }
}

/* ------------------------------------------------------------------ */
/* Scripted scenarios (all synthetic; nothing leaves the browser)      */
/* ------------------------------------------------------------------ */

const SCENARIOS = {
  sample() {
    return [
      ['A', 2, bodyFor('A', 2)],
      ['A', 2, bodyFor('A', 2)],
      ['A', 0, bodyFor('A', 0)],
      ['B', 0, bodyFor('B', 0)],
      ['B', 1, bodyFor('B', 1)],
      ['A', 1, bodyFor('A', 1)],
    ];
  },
  replayStorm() {
    const queue = [];
    for (let round = 0; round < 4; round += 1) {
      queue.push(['A', 0, bodyFor('A', 0)]);
      queue.push(['B', 0, bodyFor('B', 0)]);
      queue.push(['B', 1, bodyFor('B', 1)]);
      queue.push(['A', 2, bodyFor('A', 2)]);
    }
    queue.push(['A', 1, bodyFor('A', 1)]);
    queue.push(['B', 2, bodyFor('B', 2)]);
    return queue;
  },
  gapDeep() {
    return [
      ['A', 0, bodyFor('A', 0)],
      ['B', 0, bodyFor('B', 0)],
      ['B', 2, bodyFor('B', 2)],
      ['B', 2, bodyFor('B', 2)],
      ['A', 3, bodyFor('A', 3)],
      ['A', 5, bodyFor('A', 5)],
      ['B', 1, bodyFor('B', 1)],
      ['A', 4, bodyFor('A', 4)],
      ['A', 1, bodyFor('A', 1)],
      ['A', 2, bodyFor('A', 2)],
    ];
  },
};

function startScenario(name) {
  stopPlayback();
  resetAll();
  state.queue = SCENARIOS[name]();
  state.playing = true;
  pumpQueue();
}

function pumpQueue() {
  if (!state.playing) return;
  const next = state.queue.shift();
  if (!next) {
    state.playing = false;
    state.timer = null;
    renderBatchControls();
    return;
  }
  deliver(next[0], next[1], next[2]);
  state.timer = setTimeout(pumpQueue, state.speed);
}

function stopPlayback() {
  if (state.timer !== null) {
    clearTimeout(state.timer);
    state.timer = null;
  }
  state.playing = false;
}

function resetAll() {
  stopPlayback();
  state.queue = [];
  engine.reset();
  downstream.log.length = 0;
  downstream.received = 0;
  state.receiptRows = [];
  state.receiptSeq = 0;
  renderAll();
  renderBatchControls();
}

/* ------------------------------------------------------------------ */
/* Wiring                                                              */
/* ------------------------------------------------------------------ */

function wire() {
  el('run-sample').addEventListener('click', () => startScenario('sample'));
  el('run-replay-storm').addEventListener('click', () => startScenario('replayStorm'));
  el('run-gap-deep').addEventListener('click', () => startScenario('gapDeep'));
  el('reset-all').addEventListener('click', resetAll);

  const speed = el('speed');
  speed.addEventListener('input', () => {
    state.speed = Number(speed.value);
    el('speed-label').textContent = SPEED_LABELS(state.speed);
  });

  el('manual-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const rawBatch = el('manual-batch').value.trim();
    const rawIndex = el('manual-index').value.trim();
    const rawBody = el('manual-body').value.trim();

    let index;
    if (/^\d+$/.test(rawIndex)) index = Number(rawIndex);
    else index = rawIndex; // pass through so the engine counts it as invalid

    const body = rawBody.length ? `${rawBody} · ${rawBatch}-#${rawIndex}` : rawBody;
    const receipt = deliver(rawBatch, index, body);
    if (receipt.status === STATUS.INVALID) {
      el('manual-hint').textContent = `被拒绝：${receipt.reason}`;
      el('manual-hint').classList.add('warn');
    } else {
      el('manual-hint').textContent = `已投递 ${rawBatch} · #${rawIndex} → ${receipt.status}`;
      el('manual-hint').classList.remove('warn');
    }
    renderBatchControls();
  });

  el('clear-log').addEventListener('click', () => {
    state.receiptRows = [];
    renderLog();
  });

  renderAll();
  renderBatchControls();
}

wire();

/** Expose a tiny read-only probe for automated verification. */
window.__receiptPage = {
  deliver,
  snapshot: () => engine.snapshot(),
  totals: () => engine.snapshot().totals,
  downstreamFingerprint: () => downstream.log.map((entry) => `${entry.batch}:${entry.index}:${entry.body}`),
  downstreamCount: () => downstream.received,
  reset: resetAll,
};
