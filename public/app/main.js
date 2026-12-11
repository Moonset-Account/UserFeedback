import { KeyRegistry } from './registry.js';
import { verifyNote } from './verify.js';

const registry = new KeyRegistry();

const els = {
  form: document.getElementById('verify-form'),
  dataset: document.getElementById('dataset'),
  run: document.getElementById('run'),
  stats: document.getElementById('stats'),
  panes: {
    outgoing: {
      root: document.getElementById('pane-outgoing'),
      meta: document.getElementById('outgoing-meta'),
      list: document.getElementById('outgoing-results'),
    },
    incoming: {
      root: document.getElementById('pane-incoming'),
      meta: document.getElementById('incoming-meta'),
      list: document.getElementById('incoming-results'),
    },
  },
  auditRows: document.getElementById('audit-rows'),
  auditTotal: document.getElementById('audit-total'),
};

let runToken = 0;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function paneFor(note, manifest) {
  const key = manifest.keys.find((k) => k.fingerprint === note.keyFingerprint);
  if (key?.role === 'incoming') return 'incoming';
  if (key?.role === 'outgoing') return 'outgoing';
  // 未知指纹：按指纹字典序落到稳定的一栏，避免任意抖动；绝不默认归入受信窗口。
  return note.keyFingerprint < manifest.keys[0].fingerprint ? 'outgoing' : 'incoming';
}

function renderOutcome(item) {
  const li = el('li', `result ${item.status}`);
  const head = el('div', 'result-head');
  head.append(
    el('span', 'badge', item.status === 'accepted' ? '接纳' : '拒绝'),
    el('span', 'msgno', `消息 ${item.note.messageNo}`),
    el('span', 'institution', item.note.institution),
    el('span', 'edition', item.note.edition),
  );
  const fingerprint = el('code', 'fingerprint', item.note.keyFingerprint);
  fingerprint.title = '签名钥指纹';
  const body = el('p', 'body', item.note.body);
  const detail = el('p', 'detail', item.status === 'accepted' ? '签名与正文一致' : `原因：${item.reason}`);
  li.append(head, fingerprint, body, detail);
  return li;
}

async function loadNotes(dataset) {
  if (dataset === 'cold37') {
    const base = await (await fetch('/data/notes.json', { cache: 'no-store' })).json();
    const seed = base.notes.filter((n) => n.id !== 'note-tampered');
    const out = [];
    for (let i = 0; i < 37; i += 1) {
      const src = seed[i % seed.length];
      out.push({ ...src, id: `cold-${String(i + 1).padStart(2, '0')}-${src.id}` });
    }
    return { notes: out, cold: true };
  }
  return { notes: (await (await fetch('/data/notes.json', { cache: 'no-store' })).json()).notes, cold: false };
}

async function verifyOne(note) {
  const keyPackage = await registry.request(note.institution, note.keyFingerprint);
  await verifyNote(note, keyPackage);
  return { note, status: 'accepted' };
}

async function verifyAll(notes) {
  // 全部并发发起；每份便笺的结果只写入它自己的槽位，互不覆盖。
  const outcomes = await Promise.allSettled(notes.map((note) => verifyOne(note)));
  return outcomes.map((outcome, index) => {
    const note = notes[index];
    if (outcome.status === 'fulfilled') return outcome.value;
    return { note, status: 'rejected', reason: outcome.reason?.message ?? '核验异常' };
  });
}

function clearPane(pane) {
  pane.list.replaceChildren();
  pane.meta.textContent = '等待核验…';
  pane.root.dataset.state = 'idle';
}

function render(items, manifest, token) {
  if (token !== runToken) return;
  const buckets = { outgoing: [], incoming: [] };
  for (const item of items) buckets[paneFor(item.note, manifest)].push(item);

  for (const [name, pane] of Object.entries(els.panes)) {
    const list = buckets[name];
    clearPane(pane);
    if (!list.length) {
      pane.meta.textContent = '本次没有落到该窗口的便笺';
      pane.root.dataset.state = 'empty';
      continue;
    }
    const accepted = list.filter((i) => i.status === 'accepted').length;
    const rejected = list.length - accepted;
    pane.meta.textContent = `${list.length} 份 · 接纳 ${accepted} · 拒绝 ${rejected}`;
    pane.root.dataset.state = rejected ? 'mixed' : 'accepted';
    pane.list.append(...list.map(renderOutcome));
  }
}

function renderAudit(token) {
  if (token !== runToken) return;
  const ledger = registry.ledger;
  const rows = ledger.map((entry) => {
    const tr = el('tr');
    tr.append(el('td', null, entry.url), el('td', null, String(entry.status)), el('td', null, String(entry.certBytes)));
    return tr;
  });
  if (rows.length) {
    els.auditRows.replaceChildren(...rows);
  } else {
    const tr = el('tr');
    const td = el('td', null, '—');
    td.colSpan = 3;
    tr.append(td);
    els.auditRows.replaceChildren(tr);
  }
  const total = registry.totalCertificateBytes();
  els.auditTotal.textContent = `证书正文合计：${total} 字节（上限 4096）`;
  els.auditTotal.dataset.over = String(total > 4096);
}

async function run() {
  runToken += 1;
  const token = runToken;
  els.run.disabled = true;
  for (const pane of Object.values(els.panes)) clearPane(pane);
  els.stats.textContent = '核验中…';

  try {
    const manifest = await (await fetch('/data/manifest.json', { cache: 'no-store' })).json();
    const { notes } = await loadNotes(els.dataset.value);
    const started = performance.now();
    const items = await verifyAll(notes);
    if (token !== runToken) return;
    const elapsed = Math.round(performance.now() - started);
    render(items, manifest, token);
    renderAudit(token);
    const accepted = items.filter((i) => i.status === 'accepted').length;
    const rejected = items.length - accepted;
    els.stats.textContent = `核验 ${items.length} 份：接纳 ${accepted}，拒绝 ${rejected}；用时 ${elapsed} ms；下载 ${registry.ledger.length} 份验证资料，证书正文 ${registry.totalCertificateBytes()} 字节。`;
  } catch (err) {
    if (token !== runToken) return;
    els.stats.textContent = `运行失败：${err?.message ?? '未知错误'}`;
  } finally {
    if (token === runToken) els.run.disabled = false;
  }
}

els.form.addEventListener('submit', (event) => {
  event.preventDefault();
  run();
});

run();
