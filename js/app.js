// 页面装配层。所有来自输入的字符串都经过 model.js 的校验后才进入记录。
import {
  SEAT_IDS,
  SEAT_LABELS,
  buildSeat,
  signNote,
  verifyNote,
  seatExportProbe,
  normalizeNoteInput,
} from './model.js';
import {
  getSeat,
  putSeat,
  putNote,
  findNoteByKey,
  listNotes,
  closeDB,
  reopenDB,
  openDB,
  noteKeyOf,
} from './db.js';
import { keyFingerprint, probeExport } from './crypto.js';

const state = {
  seats: {},
  notes: [],
};

const dom = {
  seats: document.getElementById('seats'),
  log: document.getElementById('log'),
  btnClearCache: document.getElementById('btn-clear-cache'),
  btnSelfTest: document.getElementById('btn-selftest'),
};

function log(message, kind = 'info') {
  const li = document.createElement('li');
  const time = document.createElement('span');
  time.className = 't';
  time.textContent = new Date().toLocaleTimeString();
  li.append(time, document.createTextNode(message));
  if (kind === 'bad') li.style.color = 'var(--bad)';
  if (kind === 'ok') li.style.color = 'var(--ok)';
  dom.log.prepend(li);
  while (dom.log.children.length > 60) dom.log.lastElementChild.remove();
}

async function ensureSeat(seatId) {
  const existing = await getSeat(seatId);
  if (existing && existing.key) return existing;
  const record = await buildSeat(seatId);
  await putSeat(record);
  return record;
}

async function loadSeats() {
  state.seats = {};
  for (const seatId of SEAT_IDS) {
    state.seats[seatId] = await ensureSeat(seatId);
  }
  return state.seats;
}

async function refreshNotes() {
  state.notes = await listNotes();
  state.notes.sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  return state.notes;
}

function noteLabel(note) {
  const seat = SEAT_LABELS[note.seatId] || note.seatId;
  const body = note.text.slice(0, 24) + (note.text.length > 24 ? '…' : '');
  return `${note.id} · ${seat} · ${body}`;
}

function renderSeatPanel(seatId) {
  const seat = state.seats[seatId];
  const label = SEAT_LABELS[seatId];
  const panel = document.createElement('article');
  panel.className = 'seat';
  panel.dataset.seatId = seatId;

  const head = document.createElement('div');
  head.className = 'seat-head';
  const h2 = document.createElement('h2');
  h2.textContent = label;
  const badge = document.createElement('span');
  badge.className = 'badge ready';
  badge.textContent = seat ? '钥匙就绪（不可导出）' : '钥匙缺失';
  head.append(h2, badge);

  const fp = document.createElement('div');
  fp.className = 'fingerprint';
  fp.title = '钥匙指纹（单向，不含钥匙字节）';
  fp.textContent = seat ? `钥匙指纹 ${seat.fingerprint}` : '尚无本席钥匙';

  const idLabel = document.createElement('label');
  idLabel.textContent = '便笺编号';
  idLabel.htmlFor = `${seatId}-note-id`;
  const idInput = document.createElement('input');
  idInput.type = 'text';
  idInput.maxLength = 64;
  idInput.placeholder = '例如 NOTE-001';
  idInput.dataset.role = 'note-id';
  idInput.id = `${seatId}-note-id`;

  const textLabel = document.createElement('label');
  textLabel.textContent = '正文（UTF-8）';
  textLabel.htmlFor = `${seatId}-note-text`;
  const textArea = document.createElement('textarea');
  textArea.dataset.role = 'note-text';
  textArea.id = `${seatId}-note-text`;
  textArea.placeholder = '两席可对同一串正文签名，但跨席不能互验。';

  const actions = document.createElement('div');
  actions.className = 'row-actions';
  const signBtn = document.createElement('button');
  signBtn.type = 'button';
  signBtn.className = 'primary';
  signBtn.textContent = '本席签名并保存';
  signBtn.dataset.action = 'sign';
  const verifyBtn = document.createElement('button');
  verifyBtn.type = 'button';
  verifyBtn.textContent = '本席验签（表单内容）';
  verifyBtn.dataset.action = 'verify-form';
  const exportBtn = document.createElement('button');
  exportBtn.type = 'button';
  exportBtn.className = 'danger';
  exportBtn.textContent = '尝试导出裸钥匙';
  exportBtn.dataset.action = 'probe-export';
  actions.append(signBtn, verifyBtn, exportBtn);

  const selectLabel = document.createElement('label');
  selectLabel.textContent = '从本机记录读回便笺';
  selectLabel.htmlFor = `${seatId}-note-select`;
  const select = document.createElement('select');
  select.dataset.role = 'note-select';
  select.id = `${seatId}-note-select`;

  const recordActions = document.createElement('div');
  recordActions.className = 'row-actions';
  const verifyRecordBtn = document.createElement('button');
  verifyRecordBtn.type = 'button';
  verifyRecordBtn.textContent = '验签所选记录';
  verifyRecordBtn.dataset.action = 'verify-record';
  recordActions.append(verifyRecordBtn);

  const result = document.createElement('div');
  result.className = 'result';
  result.dataset.role = 'result';
  result.textContent = '尚未操作。';

  panel.append(head, fp, idLabel, idInput, textLabel, textArea, actions, selectLabel, select, recordActions, result);

  signBtn.addEventListener('click', () => handleSign(seatId, idInput, textArea, result));
  verifyBtn.addEventListener('click', () => handleVerifyForm(seatId, idInput, textArea, result));
  exportBtn.addEventListener('click', () => handleProbeExport(seatId, result));
  verifyRecordBtn.addEventListener('click', () => handleVerifyRecord(seatId, select, result));

  return panel;
}

function setResult(el, text, kind) {
  el.textContent = text;
  el.className = `result ${kind || ''}`.trim();
}

function findLocalNote(seatId, noteId) {
  return state.notes.find((n) => n.seatId === seatId && n.id === noteId) || null;
}

async function handleSign(seatId, idInput, textArea, resultEl) {
  const seat = state.seats[seatId];
  const input = normalizeNoteInput(idInput.value, textArea.value);
  if (!input.ok) {
    setResult(resultEl, input.error, 'bad');
    log(`${SEAT_LABELS[seatId]}签名失败：${input.error}`, 'bad');
    return;
  }
  const { noteId, text } = input.value;
  const otherSeat = SEAT_IDS.find((sid) => sid !== seatId);
  const collision = findLocalNote(otherSeat, noteId);
  try {
    const note = await signNote(seat, noteId, text);
    await putNote(note);
    await refreshNotes();
    refreshSelects();
    const hint = collision
      ? `（编号 ${noteId} 与${SEAT_LABELS[otherSeat]}同号，存为独立记录；他席记录不能因此票通过。）`
      : '';
    setResult(resultEl, `已保存：${note.id}，签名 ${note.signature.slice(0, 16)}…（${note.sigLength} 字节）${hint}`, 'ok');
    log(`${SEAT_LABELS[seatId]}签署便笺 ${note.id}`, 'ok');
  } catch (err) {
    setResult(resultEl, `签名失败：${err.message}`, 'bad');
    log(`${SEAT_LABELS[seatId]}签名失败：${err.message}`, 'bad');
  }
}

async function handleVerifyForm(seatId, idInput, textArea, resultEl) {
  const seat = state.seats[seatId];
  const input = normalizeNoteInput(idInput.value, textArea.value);
  if (!input.ok) {
    setResult(resultEl, input.error, 'bad');
    return;
  }
  const { noteId, text } = input.value;
  const record = findLocalNote(seatId, noteId);
  if (!record) {
    setResult(resultEl, `本机没有${SEAT_LABELS[seatId]}签署的 ${noteId} 记录；请先签名或从记录读回。`, 'bad');
    return;
  }
  if (record.text !== text) {
    setResult(resultEl, '表单正文与本席保存的正文不一致，不能验过。', 'bad');
    return;
  }
  const outcome = await verifyNote(seat, record);
  setResult(resultEl, outcome.ok ? `通过：${outcome.reason}` : `未通过：${outcome.reason}`, outcome.ok ? 'ok' : 'bad');
  log(`${SEAT_LABELS[seatId]}验签 ${noteId}：${outcome.ok ? '通过' : '未通过'}`, outcome.ok ? 'ok' : 'bad');
}

async function handleVerifyRecord(seatId, select, resultEl) {
  const seat = state.seats[seatId];
  const key = select.value;
  const record = key ? await findNoteByKey(key) : null;
  if (!record) {
    setResult(resultEl, '所选记录不存在或已被清除。', 'bad');
    return;
  }
  const recordSeat = SEAT_LABELS[record.seatId] || record.seatId;
  const outcome = await verifyNote(seat, record);
  const verdict = outcome.ok
    ? `通过｜记录署名：${recordSeat}｜${outcome.reason}`
    : `未通过｜记录署名：${recordSeat}｜${outcome.reason}`;
  setResult(resultEl, verdict, outcome.ok ? 'ok' : 'bad');
  log(`${SEAT_LABELS[seatId]}读回并验签 ${record.id}（署名${recordSeat}）：${outcome.ok ? '通过' : '未通过'}`, outcome.ok ? 'ok' : 'bad');
}

async function handleProbeExport(seatId, resultEl) {
  const seat = state.seats[seatId];
  const results = await seatExportProbe(seat);
  const refused = Object.values(results).every((v) => v !== 'EXPORTED');
  setResult(
    resultEl,
    refused
      ? `导出被拒：${Object.entries(results).map(([k, v]) => `${k}=${v}`).join('，')}；未取得任何裸字节。`
      : '警告：导出意外成功。',
    refused ? 'ok' : 'bad',
  );
  log(`${SEAT_LABELS[seatId]}导出尝试：${refused ? '全部被拒' : '意外成功'}`, refused ? 'ok' : 'bad');
}

function refreshSelects() {
  for (const seatId of SEAT_IDS) {
    const select = document.getElementById(`${seatId}-note-select`);
    if (!select) continue;
    const previous = select.value;
    select.innerHTML = '';
    if (state.notes.length === 0) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = '（本机暂无记录）';
      select.append(opt);
      continue;
    }
    for (const note of state.notes) {
      const opt = document.createElement('option');
      opt.value = noteKeyOf(note.seatId, note.id);
      opt.textContent = noteLabel(note);
      select.append(opt);
    }
    if (state.notes.some((n) => noteKeyOf(n.seatId, n.id) === previous)) select.value = previous;
  }
}

function renderAll() {
  dom.seats.innerHTML = '';
  for (const seatId of SEAT_IDS) dom.seats.append(renderSeatPanel(seatId));
  refreshSelects();
}

// 公共页面缓存：只清 Web Storage 与 Cache Storage，绝不触碰存钥匙的 IndexedDB。
async function clearPublicCache() {
  const removed = { local: localStorage.length, session: sessionStorage.length, caches: 0 };
  localStorage.clear();
  sessionStorage.clear();
  if ('caches' in window) {
    const keys = await caches.keys();
    removed.caches = keys.length;
    await Promise.all(keys.map((k) => caches.delete(k)));
  }
  return removed;
}

function storageSurvey() {
  const seats = state.seats;
  return {
    seats: SEAT_IDS.map((id) => ({
      seatId: id,
      hasKey: Boolean(seats[id]?.key),
      extractable: seats[id]?.extractable === true,
      fingerprint: seats[id]?.fingerprint || null,
    })),
    notes: state.notes.map((n) => ({
      recordKey: n.recordKey,
      id: n.id,
      seatId: n.seatId,
      signaturePrefix: n.signature.slice(0, 12),
      sigLength: n.sigLength,
    })),
  };
}

function noteView(n) {
  return { recordKey: n.recordKey, id: n.id, seatId: n.seatId, text: n.text, signature: n.signature, sigLength: n.sigLength };
}

// 供本页自检与浏览器端到端测试复用的脚本化接口（只在本机页面内可见）。
function exposeTestApi() {
  window.__desk = {
    async sign(seatId, noteId, text) {
      const input = normalizeNoteInput(noteId, text);
      if (!input.ok) throw new Error(input.error);
      const note = await signNote(state.seats[seatId], input.value.noteId, input.value.text);
      const stored = await putNote(note);
      await refreshNotes();
      refreshSelects();
      return noteView(stored);
    },
    async verify(seatId, note) {
      return verifyNote(state.seats[seatId], note);
    },
    async verifyRecord(seatId, noteId) {
      const record = await findNoteByKey(noteKeyOf(seatId, noteId));
      return { record: record ? noteView(record) : null, outcome: await verifyNote(state.seats[seatId], record) };
    },
    async listNotes() {
      return (await listNotes()).map(noteView);
    },
    async reloadSeats() {
      await loadSeats();
      return storageSurvey();
    },
    async closeDB() {
      await closeDB();
      return { isOpen: false };
    },
    async reopenDB() {
      const db = await reopenDB();
      return { isOpen: true, version: db.version };
    },
    async probeExport(seatId) {
      const seat = state.seats[seatId];
      const viaProbe = await probeExport(seat.key);
      return { seatId, viaProbe, recordExtractable: seat.extractable };
    },
    async fingerprint(seatId) {
      return keyFingerprint(state.seats[seatId].key);
    },
    async clearPublicCache() {
      const removed = await clearPublicCache();
      return { removed, seatsIntact: SEAT_IDS.every((id) => Boolean(state.seats[id]?.key)) };
    },
    async survey() {
      return storageSurvey();
    },
    async selfTest() {
      return runSelfTest();
    },
  };
}

async function signTextViaSeat(seatId, noteId, text) {
  const note = await signNote(state.seats[seatId], noteId, text);
  await putNote(note);
  await refreshNotes();
  refreshSelects();
  return note;
}

async function runSelfTest() {
  const checks = [];
  const add = (name, ok, detail) => checks.push({ name, ok, detail });

  const fpA = await keyFingerprint(state.seats['seat-alpha'].key);
  const fpB = await keyFingerprint(state.seats['seat-beta'].key);
  add('两席指纹不同', fpA !== fpB, `${fpA} / ${fpB}`);

  const probeA = await probeExport(state.seats['seat-alpha'].key);
  const probeB = await probeExport(state.seats['seat-beta'].key);
  add(
    '两席钥匙均不可导出',
    Object.values(probeA).every((v) => v !== 'EXPORTED') && Object.values(probeB).every((v) => v !== 'EXPORTED'),
    `alpha=${JSON.stringify(probeA)} beta=${JSON.stringify(probeB)}`,
  );

  const text = '同一串 UTF-8 正文：审签测试 ✓ 中文与符号';
  const id = `SELFTEST-${Date.now()}`;
  const noteA = await signTextViaSeat('seat-alpha', id, text);
  const noteB = await signTextViaSeat('seat-beta', id, text);
  const vAA = await verifyNote(state.seats['seat-alpha'], noteA);
  const vBA = await verifyNote(state.seats['seat-beta'], noteA);
  const vBB = await verifyNote(state.seats['seat-beta'], noteB);
  const vAB = await verifyNote(state.seats['seat-alpha'], noteB);
  add('同正文两席签名不同', noteA.signature !== noteB.signature, `${noteA.signature.slice(0, 12)}… / ${noteB.signature.slice(0, 12)}…`);
  add('甲签甲验通过', vAA.ok, vAA.reason);
  add('甲签乙验不通过', !vBA.ok, vBA.reason);
  add('乙签乙验通过', vBB.ok, vBB.reason);
  add('乙签甲验不通过', !vAB.ok, vAB.reason);

  await closeDB();
  const reopened = await reopenDB();
  await loadSeats();
  const after = await signTextViaSeat('seat-alpha', `${id}-reopen`, '重开数据库后的正文');
  const afterVerify = await verifyNote(state.seats['seat-alpha'], after);
  add('重开数据库后原文可签可验', afterVerify.ok, `db v${reopened.version} · ${afterVerify.reason}`);
  const recordProbe = await probeExport(state.seats['seat-alpha'].key);
  add('重开数据库读回的钥匙仍不可导出', Object.values(recordProbe).every((v) => v !== 'EXPORTED'), JSON.stringify(recordProbe));

  const removed = await clearPublicCache();
  const cacheCheck = await verifyNote(state.seats['seat-alpha'], after);
  add(
    '清空公共缓存后钥匙仍可用',
    cacheCheck.ok && SEAT_IDS.every((sid) => Boolean(state.seats[sid]?.key)),
    `清除 local=${removed.local} session=${removed.session} caches=${removed.caches}`,
  );

  const passed = checks.filter((c) => c.ok).length;
  for (const c of checks) {
    log(`${c.ok ? '✔' : '✘'} ${c.name} — ${c.detail}`, c.ok ? 'ok' : 'bad');
  }
  log(`本页自检：${passed}/${checks.length} 通过`, passed === checks.length ? 'ok' : 'bad');
  return { checks, passed, total: checks.length };
}

async function bootstrap() {
  try {
    await openDB();
    await loadSeats();
    await refreshNotes();
    renderAll();
    exposeTestApi();
    log('两席钥匙已就绪：仅存本机，创建时即锁定不可导出。', 'ok');
  } catch (err) {
    log(`初始化失败：${err.message}`, 'bad');
  }
}

dom.btnClearCache.addEventListener('click', async () => {
  const removed = await clearPublicCache();
  log(`公共页面缓存已清空（local=${removed.local}，session=${removed.session}，caches=${removed.caches}）；本席钥匙仍在本机 IndexedDB 中。`, 'ok');
});

dom.btnSelfTest.addEventListener('click', async () => {
  const result = await runSelfTest();
  log(`自检完成：${result.passed}/${result.total}。`, result.passed === result.total ? 'ok' : 'bad');
});

bootstrap();
