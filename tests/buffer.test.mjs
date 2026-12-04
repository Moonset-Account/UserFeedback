import test from 'node:test';
import assert from 'node:assert/strict';

import CaptionRedactor from '../src/index.js';

/** Build a redactor with a fresh capture of every appended chunk. */
function make(phrases, options = {}) {
  const chunks = [];
  const redactor = new CaptionRedactor({
    phrases,
    onAppend: (chunk) => chunks.push(chunk),
    ...options,
  });
  return { redactor, chunks };
}

function ingest(redactor, segmentId, words, finalizedCount) {
  redactor.ingest({ segmentId, words, finalizedCount });
}

test('example: "青港" waits for the next word, "青港二组" becomes one mask', () => {
  const { redactor } = make([['青港'], ['青港', '二组']]);

  ingest(redactor, 's1', ['今天', '我们'], 2);
  assert.equal(redactor.drain(), '今天我们');

  ingest(redactor, 's1', ['今天', '我们', '聊', '青港'], 4);
  // "青港" is finalized but could still become "青港二组", so only "聊" goes out.
  assert.equal(redactor.drain(), '聊');

  ingest(redactor, 's1', ['今天', '我们', '聊', '青港', '二组'], 5);
  // One merged mask, not two, and "二组" is not visible.
  assert.equal(redactor.drain(), redactor.mask);
  assert.equal(redactor.maskCount, 1);

  redactor.finish();
  assert.equal(redactor.drain(), '');
  assert.equal(redactor.emittedText, '今天我们聊' + redactor.mask);
});

test('example variant: "青港" with no continuation is released at segment end', () => {
  const { redactor } = make([['青港'], ['青港', '二组']]);

  ingest(redactor, 's1', ['聊', '青港'], 2);
  assert.equal(redactor.drain(), '聊');
  assert.equal(redactor.maskCount, 0);

  redactor.endSegment('s1');
  // Barrier: the pending name is now a settled standalone phrase.
  assert.equal(redactor.drain(), redactor.mask);
  assert.equal(redactor.maskCount, 1);
});

test('repeated snapshot resends never duplicate committed text', () => {
  const { redactor } = make([['青港', '二组']]);
  const words = ['今天', '在', '青港', '二组'];

  for (let i = 0; i < 3; i += 1) {
    ingest(redactor, 's1', words, 4);
  }
  assert.equal(redactor.drain(), '今天在' + redactor.mask);
  assert.equal(redactor.maskCount, 1);

  redactor.endSegment('s1');
  for (let i = 0; i < 3; i += 1) {
    ingest(redactor, 's1', words, 4);
    redactor.endSegment('s1');
  }
  assert.equal(redactor.drain(), '');
  assert.equal(redactor.maskCount, 1);
});

test('provisional tail replacements are never emitted until finalized', () => {
  const { redactor } = make([['密语']]);

  ingest(redactor, 's1', ['我', '说', '密'], 0);
  assert.equal(redactor.drain(), '');

  // Only "我" is frozen here; the changing tail stays out of the stream.
  ingest(redactor, 's1', ['我', '说', '密语'], 1);
  assert.equal(redactor.drain(), '我');

  ingest(redactor, 's1', ['我', '说', '密语'], 3);
  assert.equal(redactor.drain(), '说' + redactor.mask);
  assert.equal(redactor.maskCount, 1);
  assert.equal(redactor.emittedText, '我说' + redactor.mask);
});

test('finalizeWords batches word-by-word without duplicates', () => {
  const { redactor } = make([['核对', '口令']]);

  redactor.appendWord({ segmentId: 's1', word: '先' });
  redactor.appendWord({ segmentId: 's1', word: '核对' });
  redactor.appendWord({ segmentId: 's1', word: '口令' });
  assert.equal(redactor.drain(), '');

  redactor.finalizeWords({ segmentId: 's1', count: 3 });
  assert.equal(redactor.drain(), '先' + redactor.mask);

  redactor.finalizeWords({ segmentId: 's1', count: 3 });
  assert.equal(redactor.drain(), '');
  assert.equal(redactor.maskCount, 1);
});

test('optional word at a position is matched both present and absent', () => {
  const phrases = [['项目', { optional: '代号' }, '蓝鲸']];

  const present = make(phrases).redactor;
  ingest(present, 's1', ['说说', '项目', '代号', '蓝鲸'], 4);
  assert.equal(present.drain(), '说说' + present.mask);
  assert.equal(present.maskCount, 1);

  const absent = make(phrases).redactor;
  ingest(absent, 's1', ['说说', '项目', '蓝鲸'], 3);
  assert.equal(absent.drain(), '说说' + absent.mask);
  assert.equal(absent.maskCount, 1);
});

test('optional word is held while its decision is still open', () => {
  const { redactor } = make([['项目', { optional: '代号' }, '蓝鲸']]);

  ingest(redactor, 's1', ['开始', '项目', '代号'], 2);
  assert.equal(redactor.drain(), '开始');

  ingest(redactor, 's1', ['开始', '项目', '代号', '蓝鲸'], 4);
  assert.equal(redactor.drain(), redactor.mask);
  assert.equal(redactor.maskCount, 1);
});

test('overlapping phrases merge into a single mask', () => {
  const { redactor } = make([['青港'], ['青港', '二组'], ['二组']]);

  ingest(redactor, 's1', ['在', '青港', '二组', '开会'], 4);
  assert.equal(redactor.drain(), '在' + redactor.mask + '开会');
  assert.equal(redactor.maskCount, 1);
});

test('non-overlapping phrases each get their own mask', () => {
  const { redactor } = make([['甲组'], ['乙组']]);

  ingest(redactor, 's1', ['甲组', '与', '乙组'], 3);
  assert.equal(redactor.drain(), redactor.mask + '与' + redactor.mask);
  assert.equal(redactor.maskCount, 2);
});

test('a phrase may still grow beyond a shorter complete phrase', () => {
  const { redactor } = make([['一队'], ['一队', '二班'], ['一队', '二班', '三排']]);

  ingest(redactor, 's1', ['出发', '一队', '二班'], 3);
  assert.equal(redactor.drain(), '出发');

  ingest(redactor, 's1', ['出发', '一队', '二班', '三排'], 4);
  assert.equal(redactor.drain(), redactor.mask);
  assert.equal(redactor.maskCount, 1);
});

test('phrase barriers: names do not combine across segments', () => {
  // Only "青港二组" is sensitive, so a lone "青港" is not itself a phrase.
  const { redactor } = make([['青港', '二组']]);

  ingest(redactor, 's1', ['去', '青港'], 2);
  assert.equal(redactor.drain(), '去');
  redactor.endSegment('s1');
  // Barrier resolves the open prefix: it never completed, so it is plain.
  assert.equal(redactor.drain(), '青港');
  assert.equal(redactor.maskCount, 0);

  ingest(redactor, 's2', ['二组', '集合'], 2);
  assert.equal(redactor.drain(), '二组集合');
  assert.equal(redactor.maskCount, 0);
  assert.equal(redactor.emittedText, '去青港二组集合');
});

test('segments may be interleaved through explicit ids', () => {
  const { redactor } = make([['口令']]);

  ingest(redactor, 'a', ['说', '口令'], 2);
  assert.equal(redactor.drain(), '说' + redactor.mask);

  // Switching to another segment closes "a" implicitly.
  ingest(redactor, 'b', ['另一段'], 1);
  assert.equal(redactor.drain(), '另一段');
  assert.equal(redactor.maskCount, 1);
});

test('starting a segment implicitly ends the previous one exactly once', () => {
  const { redactor } = make([['暗号']]);

  ingest(redactor, 'a', ['我的', '暗'], 1);
  assert.equal(redactor.drain(), '我的');

  ingest(redactor, 'b', ['开始'], 1);
  // "暗" was not finalized, so it is discarded at the segment boundary.
  assert.equal(redactor.drain(), '开始');

  ingest(redactor, 'a', ['我的', '暗'], 1);
  assert.equal(redactor.drain(), '');
  assert.equal(redactor.maskCount, 0);
});

test('case-insensitive matching when requested', () => {
  const { redactor } = make([['Blue', 'Whale']], { caseSensitive: false });

  ingest(redactor, 's1', ['The', 'BLUE', 'whale', 'swims'], 4);
  assert.equal(redactor.drain(), 'The' + redactor.mask + 'swims');
  assert.equal(redactor.maskCount, 1);
});

test('custom mask and separator are honoured', () => {
  const { redactor } = make([['机密']], { mask: '[REDACTED]', separator: ' ' });

  ingest(redactor, 's1', ['这是', '机密', '文件'], 3);
  assert.equal(redactor.drain(), '这是 [REDACTED] 文件');
});

test('empty phrase list passes everything finalized through', () => {
  const { redactor } = make([]);

  ingest(redactor, 's1', ['你', '好'], 2);
  assert.equal(redactor.drain(), '你好');
  assert.equal(redactor.maskCount, 0);
});

test('no output before anything is finalized', () => {
  const { redactor } = make([['青港']]);

  ingest(redactor, 's1', ['待定', '草稿'], 0);
  assert.equal(redactor.drain(), '');
  assert.equal(redactor.emittedText, '');

  redactor.endSegment('s1');
  assert.equal(redactor.drain(), '');
});

test('finalized words are immutable: changing one throws', () => {
  const { redactor } = make([['青港']]);

  ingest(redactor, 's1', ['甲', '乙'], 2);
  assert.throws(
    () => ingest(redactor, 's1', ['甲', '丙'], 2),
    /finalized word at index 1 changed/,
  );
});

test('finalizedCount cannot regress and the snapshot must cover it', () => {
  const { redactor } = make([['青港']]);
  ingest(redactor, 's1', ['甲', '乙'], 2);

  assert.throws(
    () => ingest(redactor, 's1', ['甲', '乙'], 1),
    /cannot regress/,
  );
  assert.throws(
    () => ingest(redactor, 's1', ['甲'], 2),
    /finalizedCount/,
  );
});

test('word-level and snapshot-level batching produce identical output', () => {
  const phrases = [['青港'], ['青港', '二组'], ['暗号', { optional: 'X' }, '甲']];
  const words = ['开场', '一', '二', '暗号', '甲', '尾声'];

  const bySnapshot = make(phrases).redactor;
  for (let n = 1; n <= words.length; n += 1) {
    bySnapshot.ingest({ segmentId: 's1', words: words.slice(0, n), finalizedCount: n });
    bySnapshot.drain();
  }
  bySnapshot.finish();

  const byWord = make(phrases).redactor;
  for (const word of words) {
    byWord.appendWord({ segmentId: 's1', word, final: true });
    byWord.drain();
  }
  byWord.finish();

  assert.equal(bySnapshot.emittedText, byWord.emittedText);
  assert.equal(bySnapshot.maskCount, byWord.maskCount);
});

test('drain returns only new text and emittedText keeps the full stream', () => {
  const { redactor } = make([['青港', '二组']]);

  ingest(redactor, 's1', ['甲'], 1);
  assert.equal(redactor.drain(), '甲');
  ingest(redactor, 's1', ['甲', '青港', '二组'], 3);
  assert.equal(redactor.drain(), redactor.mask);
  redactor.finish();
  assert.equal(redactor.emittedText, '甲' + redactor.mask);
});

test('resend after endSegment with a shorter provisional tail is idempotent', () => {
  const { redactor } = make([['青港']]);

  ingest(redactor, 's1', ['问', '青港'], 2);
  redactor.endSegment('s1');
  assert.equal(redactor.drain(), '问' + redactor.mask);
  assert.equal(redactor.maskCount, 1);

  // Transcriber resends a whole segment, now with a shorter unfinalized tail.
  ingest(redactor, 's1', ['问', '青港'], 1);
  assert.equal(redactor.drain(), '');
  assert.equal(redactor.maskCount, 1);
});

test('extending an ended segment is rejected rather than double-emitted', () => {
  const { redactor } = make([['青港']]);

  ingest(redactor, 's1', ['问'], 1);
  redactor.endSegment('s1');
  assert.equal(redactor.drain(), '问');

  assert.throws(
    () => ingest(redactor, 's1', ['问', '青港'], 2),
    /already ended/,
  );
});

test('resend of an ended segment with a changed frozen word throws', () => {
  const { redactor } = make([['青港']]);

  ingest(redactor, 's1', ['问', '青港'], 2);
  redactor.endSegment('s1');

  assert.throws(
    () => ingest(redactor, 's1', ['改', '青港'], 2),
    /ended segment word at index 0 changed/,
  );
});

test('reset clears session state so the same instance can be reused', () => {
  const { redactor } = make([['青港']]);

  ingest(redactor, 's1', ['在', '青'], 1);
  assert.equal(redactor.drain(), '在');

  redactor.reset();
  ingest(redactor, 's1', ['在', '青港'], 2);
  assert.equal(redactor.drain(), '在' + redactor.mask);
  assert.equal(redactor.maskCount, 1);
});

test('constructor validates its inputs', () => {
  assert.throws(() => new CaptionRedactor({ phrases: '青港' }), /phrases must be an array/);
  assert.throws(() => new CaptionRedactor({ phrases: [[]] }), /at least one word/);
  assert.throws(() => new CaptionRedactor({ mask: '' }), /mask/);
  assert.throws(() => new CaptionRedactor({ separator: null }), /separator/);
  assert.throws(
    () => new CaptionRedactor({ phrases: [['青港'], 42] }),
    /phrase/,
  );
});

test('optional word may be declared in object form', () => {
  const byShorthand = make([['项目', { optional: '代号' }, '蓝鲸']]).redactor;
  const byObject = make([['项目', { word: '代号', optional: true }, '蓝鲸']]).redactor;

  for (const redactor of [byShorthand, byObject]) {
    ingest(redactor, 's1', ['项目', '代号', '蓝鲸'], 2);
    assert.equal(redactor.drain(), '');
    ingest(redactor, 's1', ['项目', '代号', '蓝鲸'], 3);
    assert.equal(redactor.drain(), redactor.mask);
  }
});

test('a settled standalone phrase is masked as soon as it is finalized', () => {
  const { redactor } = make([['青港']]);

  ingest(redactor, 's1', ['说', '青港'], 2);
  // No longer phrase can extend "青港", so it is settled and masked now.
  assert.equal(redactor.drain(), '说' + redactor.mask);
  assert.equal(redactor.maskCount, 1);
});

test('plain words after a mask are appended normally', () => {
  const { redactor } = make([['青港', '二组'], ['暗号']]);

  ingest(redactor, 's1', ['到', '青港', '二组', '拿', '暗号', '回'], 6);
  assert.equal(
    redactor.drain(),
    '到' + redactor.mask + '拿' + redactor.mask + '回',
  );
  assert.equal(redactor.maskCount, 2);
});
