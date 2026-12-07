import { test } from 'node:test';
import assert from 'node:assert/strict';

import { BrailleDisplay, convertToBraille, glyphForMask } from '../index.js';

// Reusable invariant checker (kept local so the suite has no shared state).
function checkMap(t, view) {
  for (const cell of view.cells) {
    assert.deepEqual(view.cellToRange(cell.index), { ...cell.source });
    assert.ok(view.rangeToCells(cell.source.start, cell.source.end).includes(cell.index));
  }
  for (let o = 0; o < view.text.length; o += 1) {
    const c = view.cellAt(view.offsetToCell(o));
    assert.ok(o >= c.source.start && o < c.source.end);
  }
  assert.deepEqual(view.rangeToCells(0, view.text.length), view.cells.map((c) => c.index));
}

/**
 * Scripted shared-terminal session with interleaved boundaries:
 * two protected fields, a cross-word public abbreviation, punctuation that
 * ends matches, mode switching, insertion and undo.
 */
test('end-to-end session: two fields, cross-word abbrev, punctuation, edit/undo', () => {
  const text = 'Pay ALPHA then BETA now!';
  const alphaStart = text.indexOf('ALPHA');
  const betaStart = text.indexOf('BETA');
  const fields = [
    { id: 'account', start: alphaStart, end: alphaStart + 5 },
    { id: 'token', start: betaStart, end: betaStart + 4 },
  ];
  const abbreviations = [
    { pattern: 'Pay', cells: [0x17, 0x01] }, // r + a markers
    { pattern: 'then', cells: [0x1e, 0x13] }, // t + h markers
    // Would span the account field if privacy boundaries were ignored.
    { pattern: 'Pay ALPHA', cells: [0x3f] },
    // Punctuation-bearing cross attempt is illegal by rule anyway.
    { pattern: 'now!', cells: [0x3f] },
  ];

  const terminal = new BrailleDisplay({ text, fields, abbreviations, mode: 'public' });
  const pub = terminal.publicView;

  // Structure: Pay contraction(2) + space + [ALPHA placeholder] + space +
  // then contraction(2) + space + [BETA placeholder] + space + now(3 chars) + !
  const placeholders = pub.cells.filter((c) => c.kind === 'placeholder');
  assert.equal(placeholders.length, 2);
  assert.deepEqual(placeholders.map((c) => c.fieldId), ['account', 'token']);
  assert.deepEqual(placeholders.map((c) => c.source), [
    { start: alphaStart, end: alphaStart + 5 },
    { start: betaStart, end: betaStart + 4 },
  ]);

  // No contraction may cross a privacy boundary or include punctuation.
  const contractedPatterns = pub.cells.filter((c) => c.kind === 'abbreviation').map((c) => c.pattern);
  assert.deepEqual([...new Set(contractedPatterns)].sort(), ['Pay', 'then']);
  assert.equal(pub.cells.some((c) => c.pattern === 'Pay ALPHA'), false);
  assert.equal(pub.cells.some((c) => c.pattern === 'now!'), false);

  // Punctuation cell for '!' is present and maps to the last source char.
  const bang = pub.cells.filter((c) => c.kind === 'punctuation');
  assert.equal(bang.length, 1);
  assert.deepEqual(bang[0].source, { start: text.length - 1, end: text.length });
  assert.equal(bang[0].mask, 0x16);

  checkMap(assert, pub);
  checkMap(assert, terminal.privateView);

  // Routing across the whole public stream: every placeholder is a whole-field
  // stop; consecutive route indices advance by exactly one displayed cell.
  const stops = terminal.routeAll('public');
  assert.equal(stops.length, pub.length);
  const phIndices = placeholders.map((c) => c.index);
  for (const i of phIndices) {
    const stop = terminal.routeCell(i, 'public');
    assert.equal(stop.type, 'field');
    assert.equal(stop.select, 'whole-field');
    const field = fields.find((f) => f.id === stop.fieldId);
    assert.deepEqual(stop.range, { start: field.start, end: field.end });
    // The field's interior offsets never resolve to a non-placeholder cell.
    for (let o = field.start; o < field.end; o += 1) {
      assert.equal(pub.offsetToCell(o), i);
    }
    assert.deepEqual(pub.rangeToCells(field.start + 1, field.end - 1), [i]);
  }

  // Switch to private: secrets expand; the cross-boundary 'Pay ALPHA'
  // contraction now applies under the original rules.
  terminal.setMode('private');
  const priv = terminal.privateView;
  assert.equal(priv.cells.some((c) => c.pattern === 'Pay ALPHA'), true);
  assert.equal(priv.cells.filter((c) => c.kind === 'placeholder').length, 0);
  checkMap(assert, priv);
  // Public map remains queryable while private is active.
  checkMap(assert, terminal.getView('public'));

  // Edit: insert a space-free marker char right after the first field end
  // (offset = alphaEnd, boundary convention keeps it outside the field).
  const alphaEnd = alphaStart + 5;
  terminal.insertText(alphaEnd, 'Z');
  assert.equal(terminal.text, text.slice(0, alphaEnd) + 'Z' + text.slice(alphaEnd));
  const pubAfterInsert = terminal.publicView;
  checkMap(assert, pubAfterInsert);
  checkMap(assert, terminal.privateView);
  // The account field range is unchanged (insert at its end boundary), the
  // token field shifts by one.
  assert.deepEqual(terminal.fields.find((f) => f.id === 'account'), {
    id: 'account', start: alphaStart, end: alphaEnd, label: null,
  });
  const token = terminal.fields.find((f) => f.id === 'token');
  assert.equal(token.start, betaStart + 1);
  assert.equal(token.end, betaStart + 5);
  const tokenPh = pubAfterInsert.cells.find((c) => c.kind === 'placeholder' && c.fieldId === 'token');
  assert.deepEqual(tokenPh.source, { start: betaStart + 1, end: betaStart + 5 });
  assert.deepEqual(pubAfterInsert.route(tokenPh.index).range, {
    start: betaStart + 1, end: betaStart + 5,
  });

  // Undo the one edit: everything (glyphs + maps + routes) is restored.
  terminal.undo();
  assert.equal(terminal.text, text);
  const pubRestored = terminal.publicView;
  assert.equal(pubRestored.glyphs, pub.glyphs);
  assert.deepEqual(
    pubRestored.cells.map((c) => [c.index, c.mask, c.kind, c.source.start, c.source.end, c.fieldId ?? null, c.pattern ?? null]),
    pub.cells.map((c) => [c.index, c.mask, c.kind, c.source.start, c.source.end, c.fieldId ?? null, c.pattern ?? null]),
  );
  checkMap(assert, pubRestored);
  for (const i of phIndices) {
    assert.deepEqual(terminal.routeCell(i, 'public'), pub.route(i));
  }
});

test('standalone converter and display agree on the original-rule conversion', () => {
  const entries = [
    { pattern: 'cat', cells: [0x09, 0x1d] },
    { pattern: 'cat dog', cells: [0x3f] },
  ];
  const text = 'cat dog';
  const standalone = convertToBraille(text, entries);
  const display = new BrailleDisplay({ text, fields: [], abbreviations: entries });
  assert.deepEqual(
    display.privateView.cells.map((c) => [c.mask, c.kind, c.pattern ?? null, c.source.start, c.source.end]),
    standalone.cells.map((c) => [c.mask, c.kind, c.pattern ?? null, c.source.start, c.source.end]),
  );
  // With no fields the public projection is the same original-rule stream.
  assert.equal(display.publicView.glyphs, standalone.glyphs);
});

test('synthetic determinism: same input always yields identical public cells', () => {
  const input = {
    text: 'morning meeting, team A',
    fields: [{ id: 'secret', start: 8, end: 15 }], // 'meeting'
    abbreviations: [
      { pattern: 'morning', cells: [0x13, 0x15] },
      { pattern: 'meeting', cells: [0x0d, 0x1e] },
      { pattern: 'team', cells: [0x1e, 0x13] },
    ],
  };
  const a = new BrailleDisplay(input).publicView.glyphs;
  const b = new BrailleDisplay(input).publicView.glyphs;
  assert.equal(a, b);
  // Sanity: placeholder glyph is present exactly once.
  assert.equal([...a].filter((ch) => ch === glyphForMask(0x3f)).length, 1);
});
