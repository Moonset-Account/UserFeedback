import test from 'node:test';
import assert from 'node:assert/strict';

import CaptionRedactor, { DEFAULT_MASK } from '../src/index.js';

// A deliberately simple, offline renderer used as an oracle:
// collect every complete phrase match as an [start,end) interval, then merge
// only intervals that actually overlap (share at least one word) into one
// mask. Adjacent-but-disjoint matches stay separate masks.
function offlineRender(words, phrases, mask = DEFAULT_MASK) {
  const hits = [];
  for (let start = 0; start < words.length; start += 1) {
    for (const phrase of phrases) {
      forEachAcceptingEnd(phrase, words, start, (end) => {
        if (end > start) hits.push([start, end]);
      });
    }
  }

  // Merge overlapping intervals only; touching intervals stay apart.
  hits.sort((a, b) => a[0] - b[0] || b[1] - a[1]);
  const merged = [];
  for (const [start, end] of hits) {
    const last = merged[merged.length - 1];
    if (last && start < last[1]) {
      last[1] = Math.max(last[1], end);
    } else {
      merged.push([start, end]);
    }
  }

  let text = '';
  let masks = 0;
  let pos = 0;
  for (const [start, end] of merged) {
    text += words.slice(pos, start).join('');
    text += mask;
    masks += 1;
    pos = end;
  }
  text += words.slice(pos).join('');
  return { text, masks };
}

// Enumerate every end position reachable by a phrase starting at `start`,
// applying optional positions as epsilon transitions. Calls cb(end) for each
// accepting end (end is exclusive).
function forEachAcceptingEnd(phrase, words, start, cb) {
  const entries = phrase.map((entry) =>
    typeof entry === 'string'
      ? { text: entry, optional: false }
      : typeof entry.optional === 'string'
        ? { text: entry.optional, optional: true }
        : { text: entry.word ?? entry.text, optional: entry.optional === true },
  );

  const closure = (states) => {
    const set = new Set(states);
    let changed = true;
    while (changed) {
      changed = false;
      for (const s of [...set]) {
        if (s < entries.length && entries[s].optional && !set.has(s + 1)) {
          set.add(s + 1);
          changed = true;
        }
      }
    }
    return set;
  };

  let states = closure([0]);
  if (states.has(entries.length)) cb(start);
  for (let k = start; k < words.length; k += 1) {
    const next = new Set();
    for (const s of states) {
      if (s < entries.length && entries[s].text === words[k]) next.add(s + 1);
    }
    states = closure(next);
    if (states.size === 0) break;
    if (states.has(entries.length)) cb(k + 1);
  }
}

// Deterministic PRNG so failures are reproducible.
function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a += 0x6d2b79f5;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function pick(rng, list) {
  return list[Math.floor(rng() * list.length)];
}

function randomInt(rng, maxExclusive) {
  return Math.floor(rng() * maxExclusive);
}

function randomPhrase(rng, alphabet) {
  const length = 1 + randomInt(rng, 3);
  const entries = [];
  for (let i = 0; i < length; i += 1) {
    const word = pick(rng, alphabet);
    entries.push(rng() < 0.25 ? { optional: word } : word);
  }
  return entries;
}

test('streaming output equals an offline render of all finalized words', () => {
  const alphabet = ['甲', '乙', '丙', '丁', '戊', '青港'];

  for (let seed = 1; seed <= 120; seed += 1) {
    const rng = mulberry32(seed);
    const phrases = Array.from({ length: 1 + randomInt(rng, 5) }, () =>
      randomPhrase(rng, alphabet),
    );
    phrases.push(['青港', '二组']); // keep the running example in the mix
    const total = randomInt(rng, 13);
    const words = Array.from({ length: total }, () => pick(rng, alphabet));

    const redactor = new CaptionRedactor({ phrases });
    const drains = [];
    let finalized = 0;
    let fed = 0;
    const garbage = [];

    while (finalized < total) {
      // Sometimes grow the snapshot by unfinalized (garbage) tail words.
      const tailCount = rng() < 0.5 ? randomInt(rng, 3) : 0;
      const tail = Array.from({ length: tailCount }, () => {
        const token = `Z${garbage.length}`;
        garbage.push(token);
        return token;
      });
      // Only finalized words and arbitrary provisional tail are supplied.
      const snapshot = words.slice(0, finalized).concat(tail);
      const advance = randomInt(rng, total - finalized) + 1;
      const nextFinalized = finalized + advance;
      // Finalizing requires the snapshot to contain the real words; to model
      // a transcriber that publishes real words as they finalize, supply the
      // true prefix when advancing.
      const wordsForEvent = words.slice(0, nextFinalized).concat(tail);
      redactor.ingest({
        segmentId: 's',
        words: wordsForEvent,
        finalizedCount: nextFinalized,
      });
      drains.push(redactor.drain());
      finalized = nextFinalized;
      fed += 1;

      // Repeated whole-segment resend of the same state must not duplicate.
      if (rng() < 0.3) {
        redactor.ingest({ segmentId: 's', words: wordsForEvent, finalizedCount: nextFinalized });
        drains.push(redactor.drain());
      }
    }

    redactor.finish();
    drains.push(redactor.drain());

    const oracle = offlineRender(words, phrases);
    assert.equal(redactor.emittedText, oracle.text, `seed ${seed} text`);
    assert.equal(redactor.maskCount, oracle.masks, `seed ${seed} masks`);
    assert.equal(drains.join(''), oracle.text, `seed ${seed} drain concat`);

    for (const token of garbage) {
      assert.ok(
        !redactor.emittedText.includes(token),
        `seed ${seed} leaked provisional token ${token}`,
      );
    }
    assert.ok(fed > 0 || total === 0);
  }
});

test('word-at-a-time batching matches snapshot batching across random streams', () => {
  const alphabet = ['一', '二', '三', '青港'];

  for (let seed = 1; seed <= 60; seed += 1) {
    const rng = mulberry32(10_000 + seed);
    const phrases = Array.from({ length: 1 + randomInt(rng, 4) }, () =>
      randomPhrase(rng, alphabet),
    );
    const total = randomInt(rng, 10);
    const words = Array.from({ length: total }, () => pick(rng, alphabet));

    const byWord = new CaptionRedactor({ phrases });
    const bySnapshot = new CaptionRedactor({ phrases });

    for (const word of words) {
      byWord.appendFinalWord({ segmentId: 's', word });
      byWord.drain();
    }
    // Feed the same stream as expanding snapshots, all finalized.
    for (let n = 1; n <= words.length; n += 1) {
      bySnapshot.ingest({
        segmentId: 's',
        words: words.slice(0, n),
        finalizedCount: n,
      });
      bySnapshot.drain();
    }

    byWord.finish();
    bySnapshot.finish();

    const oracle = offlineRender(words, phrases);
    assert.equal(byWord.emittedText, oracle.text, `seed ${seed} by word`);
    assert.equal(bySnapshot.emittedText, oracle.text, `seed ${seed} by snapshot`);
    assert.equal(byWord.maskCount, bySnapshot.maskCount);
  }
});

test('optional positions in random phrases are handled like the offline oracle', () => {
  const alphabet = ['A', 'B', 'C', 'D'];
  const phrases = [
    ['A', { optional: 'B' }, 'C'],
    [{ optional: 'A' }, 'D'],
    ['C', { optional: 'A' }, { optional: 'D' }],
  ];

  for (let seed = 1; seed <= 40; seed += 1) {
    const rng = mulberry32(90_000 + seed);
    const words = Array.from({ length: randomInt(rng, 11) }, () =>
      pick(rng, alphabet),
    );

    const redactor = new CaptionRedactor({ phrases });
    for (let n = 1; n <= words.length; n += 1) {
      redactor.ingest({
        segmentId: 's',
        words: words.slice(0, n),
        finalizedCount: n,
      });
      redactor.drain();
    }
    redactor.finish();

    const oracle = offlineRender(words, phrases);
    assert.equal(redactor.emittedText, oracle.text, `seed ${seed}`);
    assert.equal(redactor.maskCount, oracle.masks, `seed ${seed} masks`);
  }
});
