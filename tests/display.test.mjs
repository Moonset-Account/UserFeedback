import { test } from 'node:test';
import assert from 'node:assert/strict';

import { BrailleDisplay, PLACEHOLDER_MASK, glyphForMask } from '../index.js';

const snapshotCell = (c) => ({
  index: c.index,
  mask: c.mask,
  kind: c.kind,
  source: { start: c.source.start, end: c.source.end },
  fieldId: c.fieldId ?? null,
  pattern: c.pattern ?? null,
});

/**
 * Strong bidirectional invariants for any projection:
 *  - cell -> range -> cells round trip includes the cell;
 *  - every source offset lands in a covering cell;
 *  - the whole source interval maps to every cell in order.
 */
function assertMappingInvariants(view) {
  for (const cell of view.cells) {
    const range = view.cellToRange(cell.index);
    assert.deepEqual(range, { start: cell.source.start, end: cell.source.end });
    const covered = view.rangeToCells(range.start, range.end);
    assert.ok(
      covered.includes(cell.index),
      `cell ${cell.index} (${cell.kind}) should be recovered from its own range ${JSON.stringify(range)}`,
    );
  }
  for (let offset = 0; offset < view.text.length; offset += 1) {
    const index = view.offsetToCell(offset);
    const cell = view.cellAt(index);
    assert.ok(
      offset >= cell.source.start && offset < cell.source.end,
      `offset ${offset} resolved to cell ${index} with range ${JSON.stringify(cell.source)}`,
    );
  }
  assert.deepEqual(
    view.rangeToCells(0, view.text.length),
    view.cells.map((c) => c.index),
    'whole-text range must map to all cells',
  );
}

function makeTruncationFixture() {
  const text = 'alpha BETA gamma';
  const start = text.indexOf('BETA');
  const end = start + 'BETA'.length;
  const display = new BrailleDisplay({
    text,
    fields: [{ id: 'f1', start, end, label: 'secret word' }],
    abbreviations: [
      { pattern: 'alpha BETA', cells: [0x11, 0x01] }, // crosses the field boundary
      { pattern: 'alpha', cells: [0x0a, 0x1b] },
      { pattern: 'gamma', cells: [0x0f, 0x0d] },
    ],
  });
  return { display, start, end };
}

test('public mode renders exactly one fixed placeholder cell per field', () => {
  const { display, start, end } = makeTruncationFixture();
  const pub = display.publicView;

  const placeholders = pub.cells.filter((c) => c.kind === 'placeholder');
  assert.equal(placeholders.length, 1);
  assert.equal(placeholders[0].mask, PLACEHOLDER_MASK);
  assert.equal(placeholders[0].glyph, '⠿');
  assert.equal(placeholders[0].fieldId, 'f1');
  // The placeholder internally remembers the whole original range...
  assert.deepEqual(placeholders[0].source, { start, end });
  // ...but the visible stream has a single cell for a 4-char field.
  assert.equal(pub.length, 7);
  assert.equal(
    pub.glyphs,
    [0x0a, 0x1b, 0x00, PLACEHOLDER_MASK, 0x00, 0x0f, 0x0d].map(glyphForMask).join(''),
  );
  assertMappingInvariants(pub);
});

test('privacy boundary truncates an abbreviation that would cross a field', () => {
  const { display } = makeTruncationFixture();
  const pub = display.publicView;
  const priv = display.privateView;

  // Public projection: the cross-boundary contraction is broken at the field;
  // only the in-public-run 'alpha' and 'gamma' contractions survive.
  assert.equal(pub.cells.some((c) => c.pattern === 'alpha BETA'), false);
  assert.deepEqual(
    pub.cells.filter((c) => c.kind === 'abbreviation').map((c) => c.pattern),
    ['alpha', 'alpha', 'gamma', 'gamma'],
  );
  const placeholderIndex = pub.cells.findIndex((c) => c.kind === 'placeholder');
  assert.equal(placeholderIndex, 3);

  // Private projection applies the original rules to the whole text, so the
  // cross-word abbreviation spanning the revealed field does match.
  assert.equal(priv.cells.some((c) => c.pattern === 'alpha BETA'), true);
  const cross = priv.cells.find((c) => c.pattern === 'alpha BETA');
  assert.deepEqual(cross.source, { start: 0, end: 10 });
  assert.equal(priv.cells.filter((c) => c.kind === 'placeholder').length, 0);
  assertMappingInvariants(priv);
});

test('route key on a placeholder selects only the entire field', () => {
  const { display, start, end } = makeTruncationFixture();
  const pub = display.publicView;
  const placeholderIndex = pub.cells.findIndex((c) => c.kind === 'placeholder');

  const selection = pub.route(placeholderIndex);
  assert.deepEqual(selection, {
    type: 'field',
    select: 'whole-field',
    mode: 'public',
    cellIndex: placeholderIndex,
    fieldId: 'f1',
    range: { start, end },
  });

  // The hardware route-key entry point agrees.
  assert.deepEqual(display.pressRouteKey(placeholderIndex), selection);

  // Every route stop is a cell; the only field-touching selection is the
  // whole-field placeholder selection.
  const stops = pub.routeAll();
  assert.equal(stops.length, pub.length);
  const fieldStops = stops.filter((s) => s.type === 'field');
  assert.equal(fieldStops.length, 1);
  assert.deepEqual(fieldStops[0].range, { start, end });
  for (const stop of stops) {
    if (stop.type === 'text') {
      const r = stop.range;
      const intersectsField = r.start < end && r.end > start;
      assert.equal(intersectsField, false, `text route ${JSON.stringify(r)} must not enter the field`);
    }
  }
});

test('field length cannot be inferred from public cell count or route positions', () => {
  const build = (secret) => {
    const text = `a ${secret} b`;
    const display = new BrailleDisplay({
      text,
      fields: [{ id: 's', start: 2, end: 2 + secret.length }],
      abbreviations: [
        // A contraction that would fire inside the secret in private mode.
        { pattern: secret, cells: [0x3f] },
      ],
    });
    return display;
  };

  const short = build('PIN'); // 3 chars
  const long = build('LONG-SECRET-VALUE'); // 18 chars

  const pubShort = short.publicView;
  const pubLong = long.publicView;

  // Identical public glyph streams regardless of secret length/content.
  assert.equal(pubShort.glyphs, '⠁⠀⠿⠀⠃');
  assert.equal(pubLong.glyphs, '⠁⠀⠿⠀⠃');
  assert.equal(pubShort.length, pubLong.length);
  assert.equal(pubShort.cells.filter((c) => c.kind === 'placeholder').length, 1);
  assert.equal(pubLong.cells.filter((c) => c.kind === 'placeholder').length, 1);

  // Route jump positions (cell indices of every stop) are identical.
  const routeShape = (view) => view.routeAll().map((s) => ({
    type: s.type,
    cellIndex: s.cellIndex,
    fieldId: s.fieldId ?? null,
    // NB: range is internal mapping data; the observable route *position* is
    // cellIndex only. We still assert the selected whole range tracks the
    // actual field for the module's own locating use.
  }));
  assert.deepEqual(routeShape(pubShort), routeShape(pubLong));
  assert.equal(pubShort.route(2).cellIndex, 2);
  assert.equal(pubLong.route(2).cellIndex, 2);

  // The owner report records the true length internally, while displayedCells
  // is always one.
  const reportShort = short.privacyReport()[0];
  const reportLong = long.privacyReport()[0];
  assert.equal(reportShort.sourceLength, 3);
  assert.equal(reportLong.sourceLength, 'LONG-SECRET-VALUE'.length); // 17
  assert.equal(reportLong.sourceLength, 17);
  assert.equal(reportShort.displayedCells, 1);
  assert.equal(reportLong.displayedCells, 1);

  // In private mode the secrets do produce different (abbreviated) streams,
  // proving the hiding is a public-projection property.
  assert.notEqual(short.privateView.glyphs, long.privateView.glyphs);
});

test('mode switch, insert and undo all preserve bidirectional public mapping', () => {
  const display = new BrailleDisplay({
    text: 'hello world',
    fields: [{ id: 'pw', start: 6, end: 11 }], // 'world'
    abbreviations: [{ pattern: 'hello', cells: [0x01, 0x02] }],
    mode: 'public',
  });

  const pub0 = display.publicView;
  assert.equal(pub0.length, 4);
  assert.equal(pub0.glyphs, '⠁⠂⠀⠿'); // hello masks 1,2; space; placeholder
  const ph0 = pub0.cells.findIndex((c) => c.kind === 'placeholder');
  assert.equal(ph0, 3);
  assertMappingInvariants(pub0);
  assertMappingInvariants(display.privateView);

  // 1) Switch to private display: public snapshot and maps stay valid.
  display.setMode('private');
  assert.equal(display.mode, 'private');
  assert.equal(display.activeView, display.privateView);
  assert.equal(display.getView('public'), pub0, 'mode switch must not rebuild the public view');
  assert.deepEqual(display.cellToRange(3, 'public'), { start: 6, end: 11 });
  assert.deepEqual(display.rangeToCells(6, 11, 'public'), [3]);
  assert.deepEqual(display.routeCell(3, 'public').range, { start: 6, end: 11 });
  assertMappingInvariants(display.privateView);

  // 2) Insert one character at a public offset (the space before the field).
  const result = display.insertText(5, 'z');
  assert.equal(result.ok, true);
  assert.equal(display.mode, 'private', 'editing keeps the active mode');
  assert.equal(display.text, 'helloz world');
  assert.equal(display.canUndo, true);

  const pub1 = display.publicView;
  assert.notEqual(pub1, pub0);
  assert.equal(pub1.length, 5); // hello(2) + z(1) + space(1) + placeholder(1)
  assert.deepEqual(pub1.rangeToCells(5, 6), [2]); // inserted 'z' cell
  assert.deepEqual(pub1.cellToRange(2), { start: 5, end: 6 });
  assert.equal(pub1.offsetToCell(5), 2);
  const ph1 = pub1.cells.find((c) => c.kind === 'placeholder');
  assert.equal(ph1.index, 4);
  assert.deepEqual(ph1.source, { start: 7, end: 12 }); // field shifted by the insert
  assert.deepEqual(pub1.route(4), {
    type: 'field', select: 'whole-field', mode: 'public',
    cellIndex: 4, fieldId: 'pw', range: { start: 7, end: 12 },
  });
  assertMappingInvariants(pub1);
  assertMappingInvariants(display.privateView);
  // Private map locates the inserted character too.
  assert.deepEqual(display.privateView.rangeToCells(5, 6), [2]);

  // 3) Undo the single edit: text, ranges and public maps return to original.
  const undoResult = display.undo();
  assert.equal(undoResult.ok, true);
  assert.equal(display.text, 'hello world');
  assert.equal(display.canUndo, false);
  const pub2 = display.publicView;
  assert.equal(pub2.glyphs, pub0.glyphs);
  assert.deepEqual(pub2.cells.map(snapshotCell), pub0.cells.map(snapshotCell));
  assert.deepEqual(display.cellToRange(3, 'public'), { start: 6, end: 11 });
  assert.deepEqual(display.rangeToCells(6, 11, 'public'), [3]);
  assert.deepEqual(display.routeCell(3, 'public'), pub0.route(3));
  assertMappingInvariants(pub2);
  assertMappingInvariants(display.privateView);

  // Undo with an empty stack is reported, not thrown.
  assert.deepEqual(display.undo(), { ok: false, action: 'undo', reason: 'no-edit-history' });
});

test('insertion inside a field grows the field; placeholder stays single', () => {
  const display = new BrailleDisplay({
    text: 'hello world',
    fields: [{ id: 'pw', start: 6, end: 11 }],
    abbreviations: [{ pattern: 'hello', cells: [0x01, 0x02] }],
  });

  display.insertText(8, 'Q'); // inside 'world', before 'r'
  assert.equal(display.text, 'hello woQrld');
  assert.deepEqual(
    { start: display.fields[0].start, end: display.fields[0].end },
    { start: 6, end: 12 },
  );

  const pub = display.publicView;
  assert.equal(pub.cells.filter((c) => c.kind === 'placeholder').length, 1);
  const ph = pub.cells.find((c) => c.kind === 'placeholder');
  assert.deepEqual(ph.source, { start: 6, end: 12 });
  assert.equal(pub.route(ph.index).type, 'field');
  assert.deepEqual(pub.route(ph.index).range, { start: 6, end: 12 });
  assertMappingInvariants(pub);

  // Private view expands the inserted uppercase Q into capital sign + letter.
  const priv = display.privateView;
  assert.deepEqual(priv.rangeToCells(8, 9), [5, 6]);
  assert.deepEqual(priv.cells[5].mask, 0x20);
  assert.deepEqual(priv.cells[6].mask, 0x1f);
  assertMappingInvariants(priv);

  display.undo();
  assert.deepEqual(
    { start: display.fields[0].start, end: display.fields[0].end },
    { start: 6, end: 11 },
  );
  assert.equal(display.publicView.cells.length, 4);
  assertMappingInvariants(display.publicView);
});

test('insertion at a field start boundary stays outside and shifts the field', () => {
  const display = new BrailleDisplay({
    text: 'hello world',
    fields: [{ id: 'pw', start: 6, end: 11 }],
  });
  display.insertText(6, 'Z'); // exactly at the field start
  assert.equal(display.text, 'hello Zworld');
  assert.deepEqual(
    { start: display.fields[0].start, end: display.fields[0].end },
    { start: 7, end: 12 },
  );
  const ph = display.publicView.cells.find((c) => c.kind === 'placeholder');
  assert.deepEqual(ph.source, { start: 7, end: 12 });
  // The inserted Z is its own public cell immediately before the placeholder.
  assert.equal(display.publicView.cellToRange(ph.index - 1).start, 6);
  assertMappingInvariants(display.publicView);
});

test('moveRoute clamps and treats a placeholder crossing as one cell step', () => {
  const display = new BrailleDisplay({
    text: 'a SECRET b',
    fields: [{ id: 's', start: 2, end: 8 }],
  });
  const pub = display.publicView;
  assert.equal(pub.length, 5); // a, space, placeholder, space, b

  const ontoPlaceholder = display.moveRoute(1, 1, 'public'); // space -> placeholder
  assert.deepEqual(ontoPlaceholder, pub.route(2));
  assert.equal(ontoPlaceholder.type, 'field');
  assert.deepEqual(ontoPlaceholder.range, { start: 2, end: 8 });

  const after = display.moveRoute(2, 1, 'public'); // placeholder -> trailing space
  assert.equal(after.type, 'text');
  assert.equal(after.cellIndex, 3);

  assert.equal(display.moveRoute(4, 10, 'public').cellIndex, 4); // clamp end
  assert.equal(display.moveRoute(0, -10, 'public').cellIndex, 0); // clamp start
});

test('undo stack reverts one stroke at a time', () => {
  const display = new BrailleDisplay({ text: 'abc', fields: [] });
  display.insertText(0, 'X'); // Xabc
  display.insertText(4, 'Y'); // XabcY
  assert.equal(display.historyDepth, 2);
  assert.equal(display.text, 'XabcY');
  display.undo();
  assert.equal(display.text, 'Xabc');
  assert.equal(display.historyDepth, 1);
  display.undo();
  assert.equal(display.text, 'abc');
  assert.equal(display.canUndo, false);
});

test('input validation rejects invalid documents and lookups', () => {
  assert.throws(
    () => new BrailleDisplay({ text: 'abc', fields: [{ id: 'x', start: 1, end: 5 }] }),
    /invalid for text length/,
  );
  assert.throws(
    () => new BrailleDisplay({
      text: 'abcd',
      fields: [
        { id: 'a', start: 0, end: 3 },
        { id: 'b', start: 2, end: 4 },
      ],
    }),
    /overlap/,
  );
  assert.throws(
    () => new BrailleDisplay({
      text: 'ab',
      fields: [{ id: 'dup', start: 0, end: 1 }, { id: 'dup', start: 1, end: 2 }],
    }),
    /Duplicate protected field id/,
  );
  assert.throws(
    () => new BrailleDisplay({ text: 'ab', fields: [{ id: 'x', start: 1, end: 1 }] }),
    /invalid/,
  );

  const display = new BrailleDisplay({ text: 'ab' });
  assert.throws(() => display.setMode('sideways'), /Unknown display mode/);
  assert.throws(() => display.routeCell(9), /out of range/);
  assert.throws(() => display.insertText(99, 'x'), /out of range/);
  assert.throws(() => display.rangeToCells(0, 99), /Invalid source range/);
  assert.throws(() => display.selectField('missing'), /no placeholder/);
});

test('tuple field ranges and default ids are accepted', () => {
  const display = new BrailleDisplay({ text: 'a secret b', fields: [[2, 8]] });
  assert.equal(display.fields[0].id, 'field-0');
  const ph = display.publicView.cells.find((c) => c.kind === 'placeholder');
  assert.equal(ph.fieldId, 'field-0');
  assert.deepEqual(display.selectField('field-0').range, { start: 2, end: 8 });
});
