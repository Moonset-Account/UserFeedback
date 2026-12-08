import { createSuggestController } from './suggest-controller.js';

const resultsEl = document.getElementById('results');
const summaryEl = document.getElementById('summary');
const input = document.getElementById('t-q');
const list = document.getElementById('t-list');
const statusEl = document.getElementById('t-status');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];

function check(name, cond, detail = '') {
  results.push({ name, pass: !!cond, detail });
  const li = document.createElement('li');
  li.className = cond ? 'pass' : 'fail';
  li.textContent = `${cond ? '✓' : '✗'} ${name}${detail ? ` —— ${detail}` : ''}`;
  resultsEl.appendChild(li);
}

function visibleItems() {
  return Array.from(list.querySelectorAll('li')).map((li) => li.textContent);
}

// 与 app.js 相同的接线方式：真实 DOM 事件 + 真实 fetch
let forcedDelays = null; // 测试钩子：{ query: delayMs }
const controller = createSuggestController({
  debounceMs: 100,
  fetchSuggestions: (q) => {
    const d = forcedDelays && q in forcedDelays ? `&delay=${forcedDelays[q]}` : '';
    return fetch(`/api/suggest?q=${encodeURIComponent(q)}${d}`).then((r) =>
      r.json().then((body) => body.suggestions)
    );
  },
  onRender: ({ query, committedQuery, suggestions, status }) => {
    statusEl.textContent = `状态: ${status}｜输入: "${query}"｜展示属于: "${committedQuery ?? '无'}"`;
    list.innerHTML = '';
    for (const s of suggestions) {
      const li = document.createElement('li');
      li.textContent = s;
      list.appendChild(li);
    }
  },
});
input.addEventListener('input', () => controller.onInput(input.value));

function typeBurst(prefix, segments = 32) {
  // 同一帧内同步触发一串 input 事件
  for (let i = 1; i <= segments; i++) {
    input.value = `${prefix}-${String(i).padStart(2, '0')}`;
    input.dispatchEvent(new Event('input', { bubbles: true }));
  }
}

async function phaseA() {
  await fetch('/api/reset', { method: 'POST' });

  // 窗口 1：同帧 32 段输入
  typeBurst('alpha');
  await sleep(250);
  // 窗口 2：同帧 32 段输入
  typeBurst('bravo');
  await sleep(250);
  // 窗口 3：31 段输入 → 清空 → 重新输入
  typeBurst('charlie', 31);
  input.value = '';
  input.dispatchEvent(new Event('input', { bubbles: true }));
  check('清空后候选列表立即为空', visibleItems().length === 0);
  input.value = 'charlie-final';
  input.dispatchEvent(new Event('input', { bubbles: true }));

  await sleep(800); // 等待所有在途响应落地

  const stats = await fetch('/api/stats').then((r) => r.json());
  check(
    '三个窗口（96 段输入）远端最多收到 3 次查询',
    stats.count <= 3,
    `实际 ${stats.count} 次：${stats.log.map((e) => `"${e.query}"`).join(', ')}`
  );
  check(
    '每个窗口恰好派发最终值',
    JSON.stringify(stats.log.map((e) => e.query)) ===
      JSON.stringify(['alpha-32', 'bravo-32', 'charlie-final'])
  );
  const items = visibleItems();
  check(
    '仅当前输入的结果可见',
    items.length === 5 && items.every((s) => s.startsWith('charlie-final ·')),
    items[0] || '(空)'
  );
  check(
    '旧窗口候选未复现',
    !items.some((s) => /alpha|bravo|charlie-31/.test(s))
  );
}

async function phaseB() {
  await fetch('/api/reset', { method: 'POST' });

  // 乱序：slow 先派发但延迟 400ms，fast 后派发延迟 10ms，fast 先返回
  // （typeBurst(prefix, 1) 产生的最终查询为 `${prefix}-01`）
  forcedDelays = { 'slow-01': 400, 'fast-01': 10, 'again-01': 10 };
  typeBurst('slow', 1); // 单段输入即一个窗口
  await sleep(150); // slow-01 已派发且在途
  typeBurst('fast', 1);
  await sleep(200); // fast-01 已返回
  check(
    '后发出的请求先返回时展示新结果',
    visibleItems().every((s) => s.startsWith('fast-01 ·')) && visibleItems().length === 5
  );
  await sleep(400); // slow-01 迟到返回
  check(
    '乱序迟到的旧响应不覆盖新结果',
    visibleItems().every((s) => s.startsWith('fast-01 ·')) && visibleItems().length === 5
  );

  // 跨窗口：清空后迟到的响应不得复现旧候选；重新输入正常工作
  input.value = '';
  input.dispatchEvent(new Event('input', { bubbles: true }));
  check('清空后列表为空', visibleItems().length === 0);
  await sleep(300);
  check('清空后旧候选未复现', visibleItems().length === 0);

  typeBurst('again', 1);
  await sleep(300);
  check(
    '清空后重新输入可正常展示',
    visibleItems().length === 5 && visibleItems().every((s) => s.startsWith('again-01 ·'))
  );
  forcedDelays = null;
}

(async () => {
  try {
    await phaseA();
    await phaseB();
  } catch (err) {
    check('测试执行无异常', false, String(err));
  }
  const failed = results.filter((r) => !r.pass);
  summaryEl.textContent =
    failed.length === 0
      ? `全部通过（${results.length}/${results.length}）`
      : `失败 ${failed.length}/${results.length}`;
  summaryEl.className = failed.length === 0 ? 'pass' : 'fail';
  window.__testResult = { total: results.length, failed: failed.length, results };
})();
