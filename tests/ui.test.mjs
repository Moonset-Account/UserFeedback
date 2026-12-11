// Headless smoke test for the real browser entry point (src/app.mjs).
// Provides a minimal synthetic DOM so the module can boot under Node without
// any install or browser. It asserts on observable DOM state only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

const ids = [
  'public-number', 'left-public', 'left-draft', 'left-count', 'left-notes',
  'right-count', 'right-order', 'right-status', 'stat-stale', 'stat-delivered',
  'stat-retired', 'stat-commits', 'log', 'switch', 'send-right', 'run-stress',
  'switch-count', 'stress-result',
];

function makeElement(id) {
  const listeners = new Map();
  return {
    id,
    innerHTML: '',
    textContent: '',
    className: '',
    value: id === 'switch-count' ? '17' : '',
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    async click() {
      for (const fn of listeners.get('click') ?? []) await fn();
    },
  };
}

const elements = new Map(ids.map((id) => [id, makeElement(id)]));
globalThis.document = {
  getElementById: (id) => elements.get(id) ?? null,
};

const wait = (ms) => new Promise((r) => setTimeout(r, ms));

// Importing boots the app and commits the first draft.
const app = await import('../src/app.mjs');
await wait(20);
test.after(() => app.dispose());

test('boot renders a live public number and the first draft', () => {
  assert.match(elements.get('public-number').textContent, /^pub-01$/);
  assert.equal(elements.get('left-draft').textContent, 'left-draft-1');
});

test('switching drafts changes the public number and keeps zero stale arrivals', async () => {
  await elements.get('switch').click();
  await wait(20);
  assert.equal(elements.get('public-number').textContent, 'pub-02');
  assert.equal(elements.get('stat-stale').textContent, '0');
  const notesHtml = elements.get('left-notes').innerHTML;
  assert.match(notesHtml, /新稿开场批注/);
  assert.doesNotMatch(notesHtml, /旧端口排队批注/);
});

test('right window collects 0..16 in order after a batch', async () => {
  await elements.get('send-right').click();
  await wait(20);
  assert.equal(elements.get('right-count').textContent, '17');
  assert.equal(elements.get('right-order').textContent, Array.from({ length: 17 }, (_, i) => i).join(', '));
  assert.equal(elements.get('right-status').textContent, '顺序完整 ✓');
});

test('stress run over 17 and 37 switches passes with zero stale arrivals', async () => {
  const run = elements.get('run-stress');
  for (const count of [17, 37, 5, 99]) {
    elements.get('switch-count').value = String(count);
    await run.click();
    await wait(40);
    assert.match(elements.get('stress-result').textContent, /通过/, `count=${count}`);
    const clamped = Math.min(37, Math.max(17, count));
    assert.match(elements.get('stress-result').textContent, new RegExp(`${clamped} 次换稿`));
  }
});
