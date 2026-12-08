// src/app.js — page bootstrap and the stable window.FTU automation API.
import { createEditor } from './editor.js';
import { runStandardChecks } from './benchmark.js';
import { BUDGET_BYTES, utf8Bytes } from './codec.js';
import { TableHistory } from './core.js';

const mount = document.getElementById('editor-mount');
if (!mount) throw new Error('missing #editor-mount');

const editor = createEditor(mount, { persist: true });

// Boot policy:
//  1. If persisted archive + current table exist (returning after close), restore.
//  2. Otherwise load the headline 32x4/32 synthetic acceptance scenario so the
//     page immediately demonstrates the 85206 B -> <=16 KiB result.
const restored = editor.loadFromStorage();
if (!restored) {
  editor.loadScenario('s32');
}

const api = {
  version: '1.0.0',
  budgetBytes: BUDGET_BYTES,
  editor,
  // Convenience surface for scripted browser verification.
  loadScenario: (id) => editor.loadScenario(id),
  reset: (rows, cols) => editor.reset(rows, cols),
  editCell: (row, col, value) => editor.editCell(row, col, value),
  undo: () => editor.undo(),
  redo: () => editor.redo(),
  goTo: (round) => editor.goTo(round),
  getState: () => editor.getState(),
  runBenchmarks: () => runStandardChecks(),
  createHistory: (opts) => new TableHistory(opts),
  utf8Bytes,
  save: () => editor.persist(true),
};

window.FTU = api;
window.FeishuTableUndo = api;
window.UndoTableEditor = api;
document.documentElement.dataset.ftuReady = '1';
document.documentElement.dataset.ftuRestored = restored ? '1' : '0';

// Small console banner for anyone verifying via devtools.
// eslint-disable-next-line no-console
console.info(
  `[FTU] 表格撤销档案演示已就绪。预算 ${BUDGET_BYTES} B；当前档案 ${editor.getState().archiveBytes} B。` +
    ` 自动化入口：window.FTU.getState() / loadScenario('s45') / editCell(r,c,v) / goTo(k)`,
);
