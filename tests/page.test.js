import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createDom, idsFromHtml, installGlobals } from './dom-stub.js';

const html = await readFile(new URL('../index.html', import.meta.url), 'utf8');
let caseId = 0;

// Each case needs a fresh execution of src/app.js, so import it with a
// unique query string to bypass the module cache.
async function boot() {
  const dom = createDom(idsFromHtml(html));
  installGlobals(dom);
  await import(`../src/app.js?case=${caseId += 1}`);
  return { dom, ...window.__meter };
}

test('index.html wires every element src/app.js expects', async () => {
  const { dom } = await boot();
  assert.deepEqual(dom.missingIds(), [], `app.js asked for unknown ids: ${dom.missingIds().join(', ')}`);
});

test('smoke: pause → 3 backlog frames → resume paints newest seq only', async () => {
  const { dom, store, pushFrame, decodePacket } = await boot();
  assert.equal(store.snapshot().visible.seq, 1);

  dom.getElementById('pause').dispatch('click');
  assert.equal(store.snapshot().suspended, true);

  pushFrame({ spike: true }); // seq 2
  pushFrame({}); // seq 3
  pushFrame({ spike: true }); // seq 4
  assert.equal(store.snapshot().pendingCount, 3);

  dom.getElementById('resume').dispatch('click');
  assert.equal(store.snapshot().visible.seq, 4);
  assert.equal(store.snapshot().pendingCount, 0);
  assert.equal(store.droppedBacklog, 2);
  assert.match(dom.getElementById('frame-log').firstElementChild?.textContent ?? '', /seq/);

  // Packet shown in the DOM must be within budget.
  const packet = dom.getElementById('last-packet').textContent;
  assert.ok(packet.startsWith('M1|L:'), packet);
  assert.equal(decodePacket(packet).byteLength, packet.length);
  assert.ok(packet.length <= 64, `packet ${packet.length} bytes: ${packet}`);
});

test('smoke: incomplete frame is rejected in the page path', async () => {
  const { dom, store, pushFrame } = await boot();
  const before = store.snapshot().visible.seq;
  pushFrame({ complete: false });
  assert.equal(store.snapshot().visible.seq, before);
  assert.equal(dom.getElementById('frame-log').firstElementChild.className, 'rejected');
});

test('smoke: collapse toggle keeps peak chip populated', async () => {
  const { dom } = await boot();
  const btn = dom.getElementById('collapse');
  const body = dom.getElementById('collapse-body');
  assert.equal(body.hasAttribute('hidden'), false);
  btn.dispatch('click');
  assert.equal(body.hasAttribute('hidden'), true);
  // Peak chips remain present and numeric while collapsed.
  const left = dom.getElementById('collapse-left').textContent;
  const right = dom.getElementById('collapse-right').textContent;
  assert.match(left, /^L peak -?\d+$/);
  assert.match(right, /^R peak -?\d+$/);
  btn.dispatch('click');
  assert.equal(body.hasAttribute('hidden'), false);
});

test('smoke: three live frames each show their own min/max/last', async () => {
  const { dom, store, pushFrame } = await boot();
  // Load-time frame is seq 1; three more arrive live (never suspended).
  const seen = [];
  for (let i = 0; i < 3; i += 1) {
    const { accepted } = pushFrame({ spike: true });
    seen.push(accepted);
  }
  assert.equal(store.snapshot().visible.seq, 4);
  assert.equal(store.snapshot().history.length, 3);

  // Each painted frame keeps its own three values; they are not merged.
  for (const s of store.snapshot().history) {
    assert.ok(Number.isInteger(s.left.min) && Number.isInteger(s.left.max) && Number.isInteger(s.left.last));
    assert.ok(Number.isInteger(s.right.min) && Number.isInteger(s.right.max) && Number.isInteger(s.right.last));
    assert.equal(s.left.last, 0, `seq ${s.seq} left last`);
    assert.equal(s.right.last, 0, `seq ${s.seq} right last`);
    assert.ok(s.left.max >= 60, `seq ${s.seq} left peak`);
    assert.ok(s.right.min <= -60, `seq ${s.seq} right trough`);
  }
  // Distinct seqs across the three retained frames.
  assert.deepEqual(store.snapshot().history.map((h) => h.seq), [4, 3, 2]);

  // The displayed stat lines come from the newest frame only.
  const leftLine = dom.getElementById('left-stat').textContent;
  const rightLine = dom.getElementById('right-stat').textContent;
  const newest = seen[seen.length - 1];
  assert.ok(leftLine.includes(`min ${newest.left.min}`));
  assert.ok(leftLine.includes(`max ${newest.left.max}`));
  assert.ok(leftLine.includes(`last ${newest.left.last}`));
  assert.ok(rightLine.includes(`min ${newest.right.min}`));
  assert.ok(rightLine.includes(`max ${newest.right.max}`));
  assert.ok(rightLine.includes(`last ${newest.right.last}`));
});

test('smoke: frame log is trimmed to the newest 8 rows', async () => {
  const { dom, pushFrame } = await boot();
  const log = dom.getElementById('frame-log');
  assert.equal(log.children.length, 1); // load-time frame
  for (let i = 0; i < 12; i += 1) pushFrame({ spike: i % 4 === 0 });
  assert.equal(log.children.length, 8);
  // The head row is the most recent seq (load frame is seq 1, then 13 more).
  assert.match(log.firstElementChild.textContent, /seq 13/);
});

test('smoke: auto toggle starts and stops without leaving a timer', async () => {
  const { dom } = await boot();
  const auto = dom.getElementById('auto');
  auto.dispatch('click');
  assert.equal(auto.textContent, 'Auto: on');
  await new Promise((resolve) => setTimeout(resolve, 950));
  auto.dispatch('click');
  assert.equal(auto.textContent, 'Auto: off');
  const log = dom.getElementById('frame-log');
  assert.ok(log.children.length >= 2, 'auto should have produced frames');
});
