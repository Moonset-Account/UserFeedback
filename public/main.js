import { Projector } from './projector.js';

const stage = document.querySelector('#stage');
const captionFirst = document.querySelector('#caption-first');
const captionLast = document.querySelector('#caption-last');
const captionStatus = document.querySelector('#caption-status');
const captionBytes = document.querySelector('#caption-bytes');
const body = document.querySelector('#body');
const serverStats = document.querySelector('#server-stats');

const metaResponse = await fetch('/api/annotations', { cache: 'no-store' });
const meta = await metaResponse.json();

const projector = new Projector({
  stage,
  captionFirst,
  captionLast,
  captionStatus,
  body,
  meta,
});

function renderBytes(snapshot) {
  const active = snapshot.active;
  if (!captionBytes) return;
  captionBytes.textContent = active
    ? `${active.deliveredBytes} 字节（首段 ${active.headBytes}，全长 ${active.totalBytes}）`
    : '—';
}

projector.onChange((snapshot) => {
  window.__projectorSnapshot = snapshot;
  document.body.dataset.epoch = String(snapshot.epoch);
  document.body.dataset.currentSlide = snapshot.current ?? '';
  renderBytes(snapshot);
});

async function refreshServerStats() {
  if (!serverStats) return;
  try {
    const stats = await (await fetch('/api/stats', { cache: 'no-store' })).json();
    window.__serverStats = stats;
    const lines = stats.requests.map(
      (r) =>
        `${r.slide} ${r.id}: 首段 ${r.headBytes}B / 尾段 ${r.tailBytes}B / ` +
        `${r.completed ? '完成' : r.closed ? '连接已断' : '进行中'}`,
    );
    serverStats.textContent = lines.length ? lines.join('\n') : '（尚无请求）';
  } catch (error) {
    serverStats.textContent = `无法读取观测：${error}`;
  }
}

window.__projector = projector;
window.__refreshServerStats = refreshServerStats;

async function resetSource() {
  await fetch('/api/reset', { method: 'POST' });
  await refreshServerStats();
  projector.goTo('new-slide');
}

document.querySelector('#to-old').addEventListener('click', () => projector.goTo('old-slide'));
document.querySelector('#to-new').addEventListener('click', () => projector.goTo('new-slide'));
document.querySelector('#reset').addEventListener('click', resetSource);
document.querySelector('#release-old').addEventListener('click', async () => {
  await fetch('/api/gate/old-slide/release', { method: 'POST' });
  await refreshServerStats();
});
document.querySelector('#release-new').addEventListener('click', async () => {
  await fetch('/api/gate/new-slide/release', { method: 'POST' });
  await refreshServerStats();
});

setInterval(refreshServerStats, 250);
projector.goTo('new-slide');
refreshServerStats();
