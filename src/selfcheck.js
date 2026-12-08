// src/selfcheck.js
// Runs the shared real test suite inside the actual browser entry, plus DOM
// smoke tests against a detached editor instance. Results are rendered into
// #selftest-mount and exposed on <html data-selftest-*> and window.FTU.

import { createHarness } from '../tests/harness.js';
import { registerCoreTests } from '../tests/core.tests.mjs';
import { createEditor } from './editor.js';
import { runScenario, STANDARD_SCENARIOS } from './benchmark.js';
import { h, clearNode } from './ui.js';

const mount = document.getElementById('selftest-mount');

function domSmokeTests(harness) {
  harness.test('DOM: editor renders R*C inputs and API edits update the grid', (a) => {
    const host = document.createElement('div');
    const editor = createEditor(host, { persist: false });
    a.eq(editor.getState().rows, 32);
    a.eq(host.querySelectorAll('input.cell-input').length, 32 * 4);

    const state = editor.loadScenario('s32');
    a.eq(state.rounds, 32);
    a.eq(state.withinBudget, true);
    a.eq(host.querySelectorAll('input.cell-input').length, 128);
    a.eq(host.querySelector('[data-meter-panel]').dataset.budgetOk, 'true');
    a.eq(host.querySelectorAll('.timeline-item').length, 33); // round 0 + 32

    editor.reset(2, 2);
    a.eq(host.querySelectorAll('input.cell-input').length, 4);
    editor.editCell(0, 0, 'DOM-A');
    let input = host.querySelector('input.cell-input[data-r="0"][data-c="0"]');
    a.eq(input.value, 'DOM-A');
    a.eq(host.querySelectorAll('.timeline-item').length, 2);

    editor.undo();
    a.eq(editor.getState().cursor, 0);
    input = host.querySelector('input.cell-input[data-r="0"][data-c="0"]');
    a.eq(input.value, '');
    editor.goTo(1);
    input = host.querySelector('input.cell-input[data-r="0"][data-c="0"]');
    a.eq(input.value, 'DOM-A');

    // 45x4 layout renders 180 cells and reports the budget.
    const s45 = editor.loadScenario('s45');
    a.eq(host.querySelectorAll('input.cell-input').length, 180);
    a.eq(s45.withinBudget, true);
  });

  harness.test('DOM: timeline jump reconstructs the complete table in the live editor', (a) => {
    const oracle = runScenario(STANDARD_SCENARIOS[0]);
    const host = document.createElement('div');
    const editor = createEditor(host, { persist: false });
    editor.loadScenario('s32');
    // Click the round-17 timeline button through the real DOM.
    const btn = host.querySelector('.timeline-btn[data-round="17"]');
    a.ok(btn, 'round 17 timeline button exists');
    btn.click();
    const after = editor.getState();
    a.eq(after.cursor, 17);
    a.deepEq(editor.history.stateAt(17), oracle.expected[17]);
    // Every rendered input matches the reconstructed round-17 table.
    const view = editor.history.stateAt(17);
    const inputs = host.querySelectorAll('input.cell-input');
    a.eq(inputs.length, 128);
    for (let i = 0; i < 128; i++) a.eq(inputs[i].value, view[i], 'input ' + i);
  });
}

async function runSelfTests() {
  const harness = createHarness();
  registerCoreTests(harness);
  domSmokeTests(harness);
  const summary = await harness.run();
  renderResults(summary, harness);
  document.documentElement.dataset.selftestDone = '1';
  document.documentElement.dataset.selftestPassed = String(summary.passed);
  document.documentElement.dataset.selftestFailed = String(summary.failed);
  document.documentElement.dataset.selftestTotal = String(summary.total);
  // eslint-disable-next-line no-console
  console.log(`[FTU self-test] ${summary.passed}/${summary.total} passed, ${summary.failed} failed`);
  if (summary.failed > 0) {
    for (const r of summary.results.filter((x) => !x.ok)) console.error('[FTU self-test FAIL]', r.name, r.error);
  }
  return summary;
}

function renderResults(summary) {
  if (!mount) return;
  clearNode(mount);
  const allOk = summary.failed === 0;
  const head = h('div', { class: 'selftest-head' },
    h('span', { class: 'selftest-badge ' + (allOk ? 'badge-pass' : 'badge-fail') },
      allOk ? '全部通过' : '存在失败'),
    h('span', { class: 'selftest-summary' }, `${summary.passed}/${summary.total} 通过`),
    h('button', { class: 'btn btn-small', id: 'selftest-rerun', onClick: () => { runSelfTests(); } }, '重新运行'),
  );
  const list = h('ul', { class: 'selftest-list' });
  for (const r of summary.results) {
    const li = h('li', { class: 'selftest-item ' + (r.ok ? 'st-pass' : 'st-fail') },
      h('span', { class: 'st-mark' }, r.ok ? '✓' : '✗'),
      h('span', { class: 'st-name' }, r.name),
      h('span', { class: 'st-ms' }, r.ms != null ? r.ms + ' ms' : ''),
    );
    if (!r.ok) {
      li.appendChild(h('pre', { class: 'st-error' }, r.error || 'unknown error'));
    }
    list.appendChild(li);
  }
  mount.appendChild(h('section', { class: 'card selftest-panel' },
    h('h2', {}, '浏览器内真实测试（与 Node 测试同一套用例 + DOM 冒烟）'),
    head, list));
}

if (mount) {
  // Auto-run shortly after boot so opening the entry gives immediate evidence.
  const kick = () => runSelfTests();
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', kick, { once: true });
  else kick();
}

if (window.FTU) {
  window.FTU.runSelfTests = runSelfTests;
} else {
  window.addEventListener('ftu-ready', () => { window.FTU.runSelfTests = runSelfTests; });
}
