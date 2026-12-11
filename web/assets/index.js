/**
 * index.js —— 核验控制台的实时状态与回执摘要（只访问同源 /__* 本地端点）。
 */
import { countMarkers } from '/shared/share-core.mjs';
import { CANONICAL_HISTORY_URL, secretMarkers } from '/shared/fixtures.mjs';

const $ = (id) => document.getElementById(id);

$('open-history').href = CANONICAL_HISTORY_URL;

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}

async function refresh() {
  const status = $('console-status');
  try {
    const healthRes = await fetch('/__health', { cache: 'no-store' });
    const health = await healthRes.json();
    $('health').innerHTML = `<span class="badge ok">在线</span> <span class="muted">${escapeHtml(health.service)}</span>`;
  } catch {
    $('health').innerHTML = '<span class="badge bad">未连接</span> <span class="muted">请先运行 npm run serve</span>';
    return;
  }

  let data;
  try {
    const res = await fetch('/__receipts', { cache: 'no-store' });
    data = await res.json();
  } catch (err) {
    status.className = 'status-line bad';
    status.textContent = `读取回执失败：${err.message}`;
    return;
  }

  $('region-count').textContent = `${data.region.length} 条`;
  $('deck-count').textContent = `${data.deck.length} 条`;

  const blob = JSON.stringify(data.all ?? []);
  const counts = countMarkers(blob, secretMarkers());
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  $('privacy-total').innerHTML = total === 0
    ? '<span class="badge ok">0 次 ✓</span>'
    : `<span class="badge bad">${total} 次 ✗</span>`;

  const rows = (data.all ?? []).slice(-12).reverse();
  if (rows.length === 0) {
    $('receipt-table').innerHTML = '<p class="muted">暂无回执：点击上方“直接走完整两跳”，或运行 npm test / npm run test:e2e。</p>';
  } else {
    $('receipt-table').innerHTML = `
      <table class="receipts">
        <thead><tr><th>回执</th><th>跳/服务</th><th>查询（仅许可项）</th><th>状态</th><th>剔除键名</th></tr></thead>
        <tbody>
          ${rows.map((r) => `<tr>
            <td class="mono">${escapeHtml(r.id)}</td>
            <td>${r.hop} · ${escapeHtml(r.service)}</td>
            <td class="mono">${escapeHtml(r.query || '（空）')}</td>
            <td>${r.status}</td>
            <td class="mono">${escapeHtml((r.droppedKeys ?? []).join(', ') || '—')}</td>
          </tr>`).join('')}
        </tbody>
      </table>`;
  }
  status.className = 'status-line ok';
  status.textContent = `已刷新 ${new Date().toLocaleTimeString()}；回执中的私有标记合计 ${total} 次。`;
}

$('btn-refresh').addEventListener('click', refresh);
$('btn-reset').addEventListener('click', async () => {
  await fetch('/__reset', { method: 'POST' });
  await refresh();
});

refresh();
setInterval(refresh, 5000);
