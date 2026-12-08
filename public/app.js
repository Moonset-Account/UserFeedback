import { createSuggestController } from './suggest-controller.js';

const input = document.getElementById('q');
const list = document.getElementById('suggestions');
const statusEl = document.getElementById('status');
const statsEl = document.getElementById('stats');

const controller = createSuggestController({
  debounceMs: 100,
  fetchSuggestions: (q) =>
    fetch(`/api/suggest?q=${encodeURIComponent(q)}`).then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json().then((d) => d.suggestions);
    }),
  onRender: ({ query, committedQuery, suggestions, status }) => {
    statusEl.textContent =
      `状态: ${status}｜当前输入: "${query}"｜展示结果属于: "${committedQuery ?? '无'}"`;
    list.innerHTML = '';
    for (const s of suggestions) {
      const li = document.createElement('li');
      li.textContent = s;
      list.appendChild(li);
    }
  },
});

input.addEventListener('input', () => controller.onInput(input.value));

async function refreshStats() {
  try {
    const d = await fetch('/api/stats').then((r) => r.json());
    const lines = d.log.map((e) => `#${e.seq} "${e.query}"`).join('\n');
    statsEl.textContent = `远端实际收到查询次数: ${d.count}\n${lines}`;
  } catch {
    statsEl.textContent = '统计不可用';
  }
}
setInterval(refreshStats, 500);
refreshStats();
