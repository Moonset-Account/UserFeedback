import { PreviewSession, PublicPreview } from './core.mjs';

const $ = (id) => document.getElementById(id);

const nextTick = () => new Promise((resolve) => setTimeout(resolve, 0));

// --- Left pane: the 校样窗 that rotates drafts -------------------------------
// Each draft gets a fresh dedicated channel. Every switch first enqueues a few
// annotations on the *previous* port ("旧端口在排队") and only then commits.
const left = new PreviewSession({ label: 'left' });
const leftPublic = new PublicPreview(left);

let draftCounter = 0;
let leftProducer = null;
let lastSwitch = null;

function newDraftId() {
  draftCounter += 1;
  return { draftId: `left-draft-${draftCounter}`, publicNumber: `pub-${String(draftCounter).padStart(2, '0')}` };
}

function enqueueStale(producer, publicNumber, count = 3) {
  if (!producer) return;
  for (let i = 0; i < count; i += 1) {
    // These sit in the old port's queue and must never reach the new handler.
    try {
      producer.postMessage({
        publicNumber: 'STALE:' + publicNumber,
        seq: i,
        kind: 'card',
        text: `旧端口排队批注 ${i + 1}（${publicNumber}）`,
      });
    } catch {
      /* the platform may reject a closed port; that is also acceptable */
    }
  }
}

async function switchDraft({ enqueue = 3 } = {}) {
  const previous = lastSwitch;
  if (leftProducer) {
    enqueueStale(leftProducer, previous?.publicNumber ?? '?', enqueue);
  }

  const draft = newDraftId();
  leftProducer = left.commit(draft);
  lastSwitch = draft;

  const before = left.stats.staleRejected;
  await nextTick();
  const staleAfterSwitch = left.stats.staleRejected - before;

  // The new draft itself sends its real annotations, in order.
  leftProducer.postMessage({ publicNumber: draft.publicNumber, seq: 0, kind: 'intro', text: '新稿开场批注' });
  leftProducer.postMessage({ publicNumber: draft.publicNumber, seq: 1, kind: 'card', text: '新稿正文批注' });
  await nextTick();

  render({
    staleAfterSwitch,
    switchPublicNumber: draft.publicNumber,
    ...(previous ? { previousPublicRead: leftPublic.readByPublicNumber(previous.publicNumber) } : {}),
  });
}

// --- Right pane: a fixed channel that must receive 0..16 exactly once ---------
const rightChannel = new MessageChannel();
const rightReceived = [];
rightChannel.port1.onmessage = (event) => {
  rightReceived.push(event.data);
  render();
};

function sendRightBatch() {
  // The right window signs for exactly one ordered run of 0..16; a second batch
  // would break the "received 0..16 in order" contract.
  if (rightReceived.length > 0) return;
  for (let i = 0; i <= 16; i += 1) {
    rightChannel.port2.postMessage(i);
  }
}

// --- Stress run: 17..37 switches, zero stale arrivals, final full in order ----
async function runStress(switches) {
  const stress = new PreviewSession({ label: 'stress' });
  const report = { switches, staleRejectedDeltas: [], finalPublic: null, finalFailed: false };

  let producer = null;
  let live = null;
  for (let i = 0; i < switches; i += 1) {
    if (producer) enqueueStale(producer, live.publicNumber, 2);
    live = { draftId: `stress-${i}`, publicNumber: `stress-pub-${i}` };
    producer = stress.commit(live);

    const before = stress.stats.staleRejected;
    await nextTick();
    report.staleRejectedDeltas.push(stress.stats.staleRejected - before);

    producer.postMessage({ publicNumber: live.publicNumber, seq: 0, kind: 'note', text: 'final-0' });
    producer.postMessage({ publicNumber: live.publicNumber, seq: 1, kind: 'note', text: 'final-1' });
    await nextTick();
  }

  report.finalPublic = stress.publicNumber;
  const finalNotes = stress.annotations;
  report.finalFailed =
    finalNotes.length !== 2 ||
    finalNotes[0].seq !== 0 ||
    finalNotes[1].seq !== 1 ||
    stress.stats.staleArrivals !== 0 ||
    stress.stats.orderErrors !== 0;
  report.stats = stress.stats;
  stress.close();
  return report;
}

// --- Rendering ---------------------------------------------------------------
const logEntries = [];
function log(line) {
  logEntries.unshift(`${new Date().toLocaleTimeString()}  ${line}`);
  logEntries.length = Math.min(logEntries.length, 14);
}

function render(extra = {}) {
  const pub = leftPublic.read();
  $('public-number').textContent = pub.publicNumber ?? '（无公开展示）';
  $('left-public').textContent = left.publicNumber ?? '—';
  $('left-draft').textContent = left.draftId ?? '—';

  const notes = left.annotations;
  $('left-count').textContent = String(notes.length);
  $('left-notes').innerHTML = notes
    .map((n) => `<li><span class="seq">#${n.seq}</span> <span class="kind">${escapeHtml(n.kind)}</span> ${escapeHtml(n.excerpt)}</li>`)
    .join('') || '<li class="empty">尚无批注</li>';

  $('right-count').textContent = String(rightReceived.length);
  $('right-order').textContent = rightReceived.length ? rightReceived.join(', ') : '—';
  const rightOk =
    rightReceived.length === 17 && rightReceived.every((v, i) => v === i);
  $('right-status').textContent = rightOk ? '顺序完整 ✓' : '未收齐';

  const stats = left.stats;
  $('stat-stale').textContent = String(stats.staleRejected);
  $('stat-delivered').textContent = String(stats.delivered);
  $('stat-retired').textContent = String(stats.retired);
  $('stat-commits').textContent = String(stats.commits);

  if (extra.switchPublicNumber) {
    log(`换稿 → ${extra.switchPublicNumber}（旧端口排队批注被新处理器收到：${extra.staleAfterSwitch}）`);
  }
  if (extra.previousPublicRead !== undefined) {
    log(`旧公开号读取结果：${extra.previousPublicRead === null ? 'null（已撤销）' : JSON.stringify(extra.previousPublicRead)}`);
  }
  if (extra.stressReport) {
    const r = extra.stressReport;
    log(
      `压力测试 ${r.switches} 次换稿：旧批注进入新处理器 ${r.stats.staleArrivals}，` +
        `最终稿批注 ${r.finalFailed ? '异常' : '按序完整'}，遗留草稿 ${r.stats.retainedDrafts}`,
    );
    $('stress-result').textContent = r.finalFailed
      ? '未通过'
      : `通过：${r.switches} 次换稿，切换点后旧批注 0 条，最终消息按序 ${r.stats.delivered} 条`;
    $('stress-result').className = r.finalFailed ? 'bad' : 'good';
  }

  $('log').innerHTML = logEntries.map((l) => `<li>${escapeHtml(l)}</li>`).join('');
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

$('switch').addEventListener('click', () => switchDraft());
$('send-right').addEventListener('click', () => sendRightBatch());
$('run-stress').addEventListener('click', async () => {
  const raw = Number.parseInt($('switch-count').value, 10);
  const n = Number.isFinite(raw) ? Math.min(37, Math.max(17, raw)) : 17;
  const report = await runStress(n);
  render({ stressReport: report });
});

// Boot: first draft, then render.
switchDraft({ enqueue: 0 });

// Exposed only so the headless test can release the live ports; a browser tab
// simply lets them go when it closes.
export function dispose() {
  left.close();
  rightChannel.port1.close();
  rightChannel.port2.close();
}
