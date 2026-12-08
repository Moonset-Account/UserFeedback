import { runFacetBatch, DEFAULT_CONCURRENCY } from './scheduler.js';
import { createMockBackend, defaultLatencyReplay } from './mockBackend.js';

const FACET_COUNT = 32;
const FILTERS = [
  { key: 'all', label: '全部商品' },
  { key: 'onsale', label: '仅在售' },
  { key: 'promo', label: '促销中' },
];

const FACETS = Array.from({ length: FACET_COUNT }, (_, i) => {
  const n = String(i + 1).padStart(2, '0');
  return { id: i, name: `分面 ${n}` };
});

// 模拟后端：按不等长延迟表重放响应；普通读通道 4 个槽
const backend = createMockBackend({
  latencies: defaultLatencyReplay(FACET_COUNT),
  normalSlots: DEFAULT_CONCURRENCY,
});

let generation = 0; // 批次号：筛选器切换时作废旧批次的结果

const facetGrid = document.getElementById('facet-grid');
const logEl = document.getElementById('event-log');
const statGeneration = document.getElementById('stat-generation');
const statInFlight = document.getElementById('stat-inflight');
const statPeak = document.getElementById('stat-peak');
const statEmergency = document.getElementById('stat-emergency');
const statDone = document.getElementById('stat-done');

function renderFacets() {
  facetGrid.innerHTML = '';
  for (const facet of FACETS) {
    const card = document.createElement('div');
    card.className = 'facet-card';
    card.id = `facet-${facet.id}`;
    card.innerHTML = `<span class="facet-name">${facet.name}</span><span class="facet-count">—</span>`;
    facetGrid.appendChild(card);
  }
}

function setFacetCount(id, text, state) {
  const card = document.getElementById(`facet-${id}`);
  if (!card) return;
  card.querySelector('.facet-count').textContent = text;
  card.dataset.state = state;
}

function logEvent(text) {
  const li = document.createElement('li');
  li.textContent = text;
  logEl.appendChild(li);
  logEl.scrollTop = logEl.scrollHeight;
}

function refreshStats(done) {
  const s = backend.stats();
  statGeneration.textContent = String(generation);
  statInFlight.textContent = String(s.inFlight);
  statPeak.textContent = String(s.peak);
  statEmergency.textContent = String(s.emergencyUses);
  statDone.textContent = `${done}/${FACET_COUNT}`;
}

async function switchFilter(filterKey) {
  generation += 1;
  const myGeneration = generation;
  logEl.innerHTML = '';
  renderFacets();
  refreshStats(0);
  logEvent(`批次 #${myGeneration}：筛选器切换为「${filterKey}」，派发 ${FACET_COUNT} 个分面计数请求（并发上限 ${DEFAULT_CONCURRENCY}）`);

  let done = 0;
  const tasks = FACETS.map((facet) => () => backend.fetchCount(facet.id, filterKey));

  const { results, maxInFlight } = await runFacetBatch(tasks, DEFAULT_CONCURRENCY, {
    onStart: (index, inFlight) => {
      if (myGeneration !== generation) return;
      setFacetCount(index, '…', 'loading');
      refreshStats(done);
      logEvent(`开始 分面 ${index + 1}（在途 ${inFlight}）`);
    },
    onSettle: (index, inFlight) => {
      done += 1;
      if (myGeneration !== generation) return;
      refreshStats(done);
      logEvent(`完成 分面 ${index + 1}（剩余在途 ${inFlight}）`);
    },
  });

  // 只落位当前批次的结果；过期批次直接丢弃
  if (myGeneration !== generation) {
    logEvent(`批次 #${myGeneration} 已被新批次取代，结果丢弃`);
    return;
  }
  results.forEach((r, i) => {
    if (r.status === 'fulfilled') {
      setFacetCount(i, String(r.value), 'done');
    } else {
      setFacetCount(i, '失败', 'error');
    }
  });
  refreshStats(FACET_COUNT);
  logEvent(`批次 #${myGeneration} 完成：32 个计数按原分面顺序齐全，峰值在途 ${maxInFlight}`);
}

function init() {
  renderFacets();
  const bar = document.getElementById('filter-bar');
  for (const f of FILTERS) {
    const btn = document.createElement('button');
    btn.textContent = f.label;
    btn.dataset.filter = f.key;
    btn.addEventListener('click', () => {
      for (const b of bar.querySelectorAll('button')) b.classList.remove('active');
      btn.classList.add('active');
      switchFilter(f.key);
    });
    bar.appendChild(btn);
  }
  // 首次进入等价于一次筛选器切换
  bar.querySelector('button').click();
}

init();
