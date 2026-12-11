import { test } from 'node:test';
import assert from 'node:assert/strict';

import { Projector, firstSentenceOf, lastSentenceOf } from '../public/projector.js';
import { buildAnnotations, HEAD_BYTES, TAIL_BYTES } from '../server.mjs';
import { makeHarness, controllableFetch, tick } from './fake-dom.mjs';

const ANNOTATIONS = buildAnnotations();
const HEAD = HEAD_BYTES;
const TAIL = TAIL_BYTES;

const FIRST = {
  'old-slide': ANNOTATIONS['old-slide'].firstSentence,
  'new-slide': ANNOTATIONS['new-slide'].firstSentence,
};
const LAST = {
  'old-slide': ANNOTATIONS['old-slide'].lastSentence,
  'new-slide': ANNOTATIONS['new-slide'].lastSentence,
};

const META = {
  'old-slide': { headBytes: HEAD, totalBytes: HEAD + TAIL },
  'new-slide': { headBytes: HEAD, totalBytes: HEAD + TAIL },
};

function setup({ honorAbort = false } = {}) {
  const fetchImpl = controllableFetch({ honorAbort });
  const harness = makeHarness(Projector, { meta: META, fetchImpl });
  return { ...harness, fetchImpl };
}

/** Push the 512-byte first segment of `slide` into its live request. */
async function pushHead(fetchImpl, slide) {
  const call = fetchImpl.callFor(slide);
  assert.ok(call, `a live request exists for ${slide}`);
  assert.equal(call.pushText(ANNOTATIONS[slide].head), true, 'head chunk accepted');
  await tick(5);
  return call;
}

test('fixture is 512 + 32 KiB and sentence splitters find real sentences', () => {
  for (const slide of ['old-slide', 'new-slide']) {
    const a = ANNOTATIONS[slide];
    assert.equal(Buffer.byteLength(a.head), 512, `${slide} head is 512 bytes`);
    assert.equal(Buffer.byteLength(a.tail), 32 * 1024, `${slide} tail is 32 KiB`);
    assert.equal(firstSentenceOf(a.head), a.firstSentence);
    assert.equal(lastSentenceOf(a.tail), a.lastSentence);
    // The head's own last sentence is the context line, never the slide's last sentence.
    assert.equal(lastSentenceOf(a.head), `${a.tag} head context.`);
  }
});

test('new slide is usable before the old tail is released, and shows only new sentences', async () => {
  const { projector, fetchImpl, captionFirst, captionLast, stage } = setup();

  // Old slide: only the 512-byte head arrives; its tail is held by the source.
  projector.goTo('old-slide');
  await pushHead(fetchImpl, 'old-slide');
  await projector.whenUsable(1);
  const oldSession = projector.sessions.find((s) => s.epoch === 1);
  assert.equal(oldSession.chunkCount, 1);
  assert.equal(oldSession.deliveredBytes, HEAD);
  assert.equal(oldSession.usable, true);
  assert.equal(oldSession.last, '', 'no tail yet, so no last sentence');
  assert.equal(captionFirst.textContent, FIRST['old-slide']);

  // Flip while the old annotation is still open on the connection.
  projector.goTo('new-slide');
  const newEpoch = projector.epoch;
  assert.ok(newEpoch > 1);
  assert.equal(fetchImpl.callFor('old-slide').aborted, true, 'old reader aborted on navigation');

  // New slide has an independent, complete annotation.
  const newCall = fetchImpl.callFor('new-slide');
  newCall.pushText(ANNOTATIONS['new-slide'].head);
  await tick(5);
  await projector.whenUsable(newEpoch);
  const newSession = projector.sessions.find((s) => s.epoch === newEpoch);
  assert.equal(newSession.deliveredBytes, HEAD);
  assert.equal(captionFirst.textContent, FIRST['new-slide']);
  assert.equal(stage.dataset.slide, 'new-slide');

  // New picture is usable while the old tail is still undelivered.
  assert.equal(
    projector.sessions.find((s) => s.epoch === 1).deliveredBytes,
    HEAD,
    'old data read at most 512 bytes so far',
  );

  // Release the old tail after the new slide is usable.
  const oldCall = fetchImpl.callFor('old-slide');
  assert.equal(oldCall.pushText(ANNOTATIONS['old-slide'].tail), true);
  await tick(5);

  // The stale chunk must be discarded without being counted.
  const staleSession = projector.sessions.find((s) => s.epoch === 1);
  assert.equal(staleSession.status, 'aborted');
  assert.equal(staleSession.deliveredBytes, HEAD, 'old reader never read beyond 512 bytes');
  assert.equal(captionFirst.textContent, FIRST['new-slide'], 'first sentence still from new slide');
  assert.notEqual(captionLast.textContent, LAST['old-slide'], 'old last sentence never rendered');
  assert.equal(stage.dataset.slide, 'new-slide', 'picture still the new slide');

  // Complete the new annotation; only new sentences may appear.
  newCall.pushText(ANNOTATIONS['new-slide'].tail);
  await tick(5);
  newCall.close();
  await projector.whenComplete(newEpoch);
  assert.equal(captionFirst.textContent, FIRST['new-slide']);
  assert.equal(captionLast.textContent, LAST['new-slide']);
});

test('flipping back to the original slide re-opens it independently', async () => {
  const { projector, fetchImpl, captionFirst, captionLast } = setup();

  projector.goTo('old-slide');
  await pushHead(fetchImpl, 'old-slide');
  await projector.whenUsable(1);

  projector.goTo('new-slide');
  const mid = projector.epoch;
  const newCall = fetchImpl.callFor('new-slide');
  newCall.pushText(ANNOTATIONS['new-slide'].head);
  newCall.pushText(ANNOTATIONS['new-slide'].tail);
  await tick(5);
  newCall.close();
  await projector.whenComplete(mid);

  // Back to the original slide: a brand new request, not the aborted reader.
  projector.goTo('old-slide');
  const backEpoch = projector.epoch;
  const oldCalls = fetchImpl.calls.filter((c) => c.url.includes('/api/commentary/old-slide'));
  assert.equal(oldCalls.length, 2, 'original slide was requested a second time');
  const backCall = oldCalls[1];
  assert.equal(backCall.aborted, false, 'the fresh request is live');
  assert.equal(oldCalls[0].aborted, true, 'the earlier reader stays aborted');

  backCall.pushText(ANNOTATIONS['old-slide'].head);
  await tick(5);
  await projector.whenUsable(backEpoch);
  assert.equal(captionFirst.textContent, FIRST['old-slide']);
  assert.equal(captionLast.textContent, '尾段未到位');

  backCall.pushText(ANNOTATIONS['old-slide'].tail);
  await tick(5);
  backCall.close();
  await projector.whenComplete(backEpoch);
  assert.equal(captionFirst.textContent, FIRST['old-slide']);
  assert.equal(captionLast.textContent, LAST['old-slide']);
  assert.equal(projector.sessions.at(-1).status, 'complete');
});

test('a chunk delivered after abort is never counted or rendered', async () => {
  const { projector, fetchImpl, captionFirst } = setup();

  projector.goTo('old-slide');
  await pushHead(fetchImpl, 'old-slide');
  await projector.whenUsable(1);

  projector.goTo('new-slide');
  const oldCall = fetchImpl.callFor('old-slide');
  oldCall.pushText(ANNOTATIONS['old-slide'].tail);
  await tick(5);

  const oldSession = projector.sessions.find((s) => s.epoch === 1);
  assert.equal(oldSession.deliveredBytes, HEAD);
  assert.equal(oldSession.chunkCount, 1);
  assert.equal(oldSession.aborted, true);
  assert.ok(['navigated', 'stale-chunk'].includes(oldSession.abortReason));
  assert.equal(
    captionFirst.textContent,
    '等待首段…',
    'stale chunk did not fill the new slide caption',
  );
});

test('aborting a pending read when the fetch honours abort', async () => {
  const { projector, fetchImpl, captionFirst, captionLast, stage } = setup({ honorAbort: true });

  projector.goTo('old-slide');
  await pushHead(fetchImpl, 'old-slide');
  await projector.whenUsable(1);
  assert.equal(captionFirst.textContent, FIRST['old-slide']);

  projector.goTo('new-slide');
  await tick(5);
  const oldSession = projector.sessions.find((s) => s.epoch === 1);
  assert.equal(oldSession.deliveredBytes, HEAD);
  assert.equal(oldSession.aborted, true);
  assert.equal(captionLast.textContent, '');
  assert.equal(stage.dataset.slide, 'new-slide');
});

test('a rapid double flip leaves only the final slide live', async () => {
  const { projector, fetchImpl, captionFirst } = setup();

  projector.goTo('old-slide');
  await pushHead(fetchImpl, 'old-slide');
  projector.goTo('new-slide');
  const newEpoch = projector.epoch;
  projector.goTo('old-slide');
  const finalEpoch = projector.epoch;

  // The middle new-slide request was aborted too, even though it never read.
  assert.equal(fetchImpl.callFor('new-slide').aborted, true);
  const liveCall = fetchImpl.calls.at(-1);
  assert.ok(liveCall.url.includes('/api/commentary/old-slide'));
  assert.equal(liveCall.aborted, false);

  liveCall.pushText(ANNOTATIONS['old-slide'].head);
  await tick(5);
  await projector.whenUsable(finalEpoch);
  assert.equal(captionFirst.textContent, FIRST['old-slide']);
  assert.equal(projector.activeSession().epoch, finalEpoch);
  assert.equal(newEpoch < finalEpoch, true);
});
