// Editable shared Braille display module.
//
// The module keeps one editable source string plus stable protected-field
// ranges. Two projections are rebuilt from the model after every mutation:
//
//   * public view  - public runs are converted with the normal abbreviation
//                    rules, but field ranges act as hard boundaries (an
//                    abbreviation cannot cross a privacy boundary); every
//                    protected field becomes exactly ONE fixed placeholder
//                    cell, independent of its source length.
//   * private view - the whole source is converted with the original rules,
//                    revealing field contents as ordinary cells.
//
// Every cell carries a half-open source range, and View provides the
// bidirectional cell <-> source-range lookups plus route-key selections.
// Routing onto a placeholder always selects the ENTIRE field.

import { AbbreviationTable, convertToBraille } from './abbreviations.js';
import { PLACEHOLDER_MASK, glyphForMask, normalizeAlphabet } from './braille.js';

export const MODE_PUBLIC = 'public';
export const MODE_PRIVATE = 'private';

const clampIndex = (index, length) => {
  const i = Number(index);
  if (!Number.isInteger(i)) throw new TypeError('cell index must be an integer');
  if (length === 0) {
    throw new RangeError('View has no cells');
  }
  if (i < 0 || i >= length) {
    throw new RangeError(`Cell index ${i} out of range for ${length} cells`);
  }
  return i;
};

/**
 * A projected cell stream with its bidirectional position index.
 * Instances are immutable snapshots: edits create a fresh View.
 */
export class View {
  /**
   * @param {'public'|'private'} mode
   * @param {string} text current source text
   * @param {Array} cells cell descriptors (already indexed)
   * @param {Array} fields normalized field descriptors
   */
  constructor(mode, text, cells, fields = []) {
    this.mode = mode;
    this.text = text;
    this.cells = cells;
    this.fields = fields;
    this.glyphs = cells.map((c) => c.glyph).join('');
  }

  get length() {
    return this.cells.length;
  }

  /** Get the cell descriptor at a displayed cell index. */
  cellAt(index) {
    return this.cells[clampIndex(index, this.cells.length)];
  }

  /** Public/display cell index -> half-open source range. */
  cellToRange(index) {
    const cell = this.cellAt(index);
    return { start: cell.source.start, end: cell.source.end };
  }

  /**
   * Source offset -> the first cell whose source range contains it
   * (`start <= offset < end`). Boundaries resolve to the cell starting there.
   * Returns -1 for an empty view or an offset outside the text.
   */
  offsetToCell(offset) {
    const o = Number(offset);
    if (!Number.isInteger(o)) throw new TypeError('source offset must be an integer');
    if (this.cells.length === 0) return -1;
    if (o <= 0) return this.cells[0].index;
    if (o >= this.text.length) return this.cells[this.cells.length - 1].index;
    for (const cell of this.cells) {
      if (o >= cell.source.start && o < cell.source.end) return cell.index;
    }
    // Defensive fallback: nearest preceding cell.
    let fallback = this.cells[0].index;
    for (const cell of this.cells) {
      if (cell.source.start <= o) fallback = cell.index;
      else break;
    }
    return fallback;
  }

  /**
   * Source interval [start, end) -> all displayed cell indices whose source
   * range intersects it. An abbreviation token shares one span across all of
   * its cells, so selecting any part of a contracted span returns the whole
   * token's cell group. A range inside a public-mode field returns only the
   * single placeholder cell.
   */
  rangeToCells(start, end) {
    const s = Number(start);
    const e = Number(end);
    if (!Number.isInteger(s) || !Number.isInteger(e)) {
      throw new TypeError('range boundaries must be integers');
    }
    if (s < 0 || e > this.text.length || s > e) {
      throw new RangeError(`Invalid source range [${s}, ${e}) for text length ${this.text.length}`);
    }
    return this.cells
      .filter((c) => c.source.start < e && c.source.end > s)
      .map((c) => c.index);
  }

  /**
   * Result of pressing the routing key above cell `index`.
   * Placeholder cells resolve to a whole-field selection; every other cell
   * resolves to its token/source span.
   */
  route(index) {
    const cell = this.cellAt(index);
    if (cell.kind === 'placeholder') {
      return {
        type: 'field',
        select: 'whole-field',
        mode: this.mode,
        cellIndex: cell.index,
        fieldId: cell.fieldId,
        range: { start: cell.source.start, end: cell.source.end },
      };
    }
    return {
      type: 'text',
      select: 'span',
      mode: this.mode,
      cellIndex: cell.index,
      cellKind: cell.kind,
      pattern: cell.pattern ?? null,
      range: { start: cell.source.start, end: cell.source.end },
    };
  }

  /** Route-key selection for every displayed cell (one stop per cell). */
  routeAll() {
    return this.cells.map((_, i) => this.route(i));
  }

  /** Concatenated Braille glyph string for the projection. */
  toBraille() {
    return this.glyphs;
  }
}

function normalizeFields(fields, textLength) {
  const list = (fields ?? []).map((input, i) => {
    if (Array.isArray(input)) {
      return { id: `field-${i}`, start: input[0], end: input[1], label: null };
    }
    const range = input.range;
    const start = input.start ?? input.begin ?? (Array.isArray(range) ? range[0] : undefined);
    const end = input.end ?? input.finish ?? (Array.isArray(range) ? range[1] : undefined);
    return {
      id: String(input.id ?? input.name ?? `field-${i}`),
      start: Number(start),
      end: Number(end),
      label: input.label ?? null,
    };
  });

  const ids = new Set();
  for (const field of list) {
    if (!Number.isInteger(field.start) || !Number.isInteger(field.end)) {
      throw new TypeError(`Protected field ${field.id} requires integer start/end offsets`);
    }
    if (field.start < 0 || field.end > textLength || field.start >= field.end) {
      throw new RangeError(
        `Protected field ${field.id} range [${field.start}, ${field.end}) is invalid for text length ${textLength}`,
      );
    }
    if (ids.has(field.id)) throw new Error(`Duplicate protected field id: ${field.id}`);
    ids.add(field.id);
  }

  list.sort((a, b) => a.start - b.start || a.end - b.end);
  for (let i = 1; i < list.length; i += 1) {
    if (list[i].start < list[i - 1].end) {
      throw new RangeError(
        `Protected fields overlap: ${list[i - 1].id} and ${list[i].id}`,
      );
    }
  }
  return list;
}

function adjustFieldForInsert(field, offset, insertedLength) {
  const { start, end } = field;
  if (offset <= start) {
    // Insertion at or before the field start shifts the whole field; the new
    // character is outside the field (half-open boundary convention).
    return { ...field, start: start + insertedLength, end: end + insertedLength };
  }
  if (offset < end) {
    // Insertion strictly inside the field grows the field.
    return { ...field, end: end + insertedLength };
  }
  // offset === end (after the field) or beyond it: field unchanged.
  return { ...field };
}

function buildPublicView(display) {
  const cells = [];
  const { text, fields, table, placeholderMask } = display;

  const appendConversion = (segmentStart, segmentEnd) => {
    if (segmentEnd <= segmentStart) return;
    const conversion = convertToBraille(text.slice(segmentStart, segmentEnd), table);
    for (const cell of conversion.cells) {
      cells.push({
        ...cell,
        index: cells.length,
        source: {
          start: cell.source.start + segmentStart,
          end: cell.source.end + segmentStart,
        },
      });
    }
  };

  let cursor = 0;
  for (const field of fields) {
    // Public run before this field: normal abbreviation rules, but the slice
    // boundary guarantees no match can cross into the field.
    appendConversion(cursor, field.start);

    // Exactly one fixed placeholder cell per protected field.
    cells.push({
      index: cells.length,
      mask: placeholderMask,
      glyph: glyphForMask(placeholderMask),
      kind: 'placeholder',
      source: { start: field.start, end: field.end },
      fieldId: field.id,
    });

    cursor = field.end;
  }
  appendConversion(cursor, text.length);

  return new View(MODE_PUBLIC, text, cells, fields);
}

function buildPrivateView(display) {
  const conversion = convertToBraille(display.text, display.table);
  const cells = conversion.cells.map((cell) => {
    const owner = display.fields.find(
      (f) => cell.source.start >= f.start && cell.source.end <= f.end,
    );
    return { ...cell, fieldId: owner ? owner.id : undefined };
  });
  return new View(MODE_PRIVATE, display.text, cells, display.fields);
}

/**
 * Editable Braille display document.
 *
 * @example
 * const display = new BrailleDisplay({
 *   text: 'Call Alice at 555-0100',
 *   fields: [{ id: 'phone', start: 14, end: 22 }],
 *   abbreviations: [{ pattern: 'Call', cells: [0x01, 0x03] }],
 * });
 * display.render('public');       // braille glyphs with one placeholder
 * display.routeCell(placeholderIndex); // -> whole-field selection
 * display.insertText(0, 'Hi ');
 * display.undo();
 */
export class BrailleDisplay {
  /**
   * @param {object} input
   * @param {string} [input.text=''] source text
   * @param {Array} [input.fields=[]] protected ranges {id,start,end} (or [start,end])
   * @param {Array|AbbreviationTable} [input.abbreviations=[]] table entries or instance
   * @param {object} [input.alphabet] custom alphabet encoder / character map
   * @param {'public'|'private'} [input.mode='public'] active display mode
   * @param {number} [input.placeholderMask=0x3f] fixed placeholder dot mask
   * @param {Function} [input.isPunctuation] custom punctuation predicate
   */
  constructor(input = {}) {
    const {
      text = '',
      fields = [],
      abbreviations = [],
      alphabet,
      mode = MODE_PUBLIC,
      placeholderMask = PLACEHOLDER_MASK,
      isPunctuation,
    } = input;

    this.alphabet = normalizeAlphabet(alphabet);
    this.table = abbreviations instanceof AbbreviationTable
      ? abbreviations
      : new AbbreviationTable(abbreviations, { alphabet: this.alphabet, isPunctuation });

    this.placeholderMask = Number.isInteger(placeholderMask)
      ? placeholderMask & 0x3f
      : PLACEHOLDER_MASK;

    this.text = String(text ?? '');
    this.fields = normalizeFields(fields, this.text.length);
    this.mode = mode === MODE_PRIVATE ? MODE_PRIVATE : MODE_PUBLIC;

    /** @type {Array<{text:string, fields:Array}>} undo snapshots, one per edit stroke */
    this.history = [];

    this._views = { public: null, private: null };
    this._rebuildViews();
  }

  get publicView() {
    return this._views.public;
  }

  get privateView() {
    return this._views.private;
  }

  get activeView() {
    return this._views[this.mode];
  }

  get canUndo() {
    return this.history.length > 0;
  }

  get historyDepth() {
    return this.history.length;
  }

  /** Switch the active display mode without touching the document or maps. */
  setMode(mode) {
    if (mode !== MODE_PUBLIC && mode !== MODE_PRIVATE) {
      throw new RangeError(`Unknown display mode ${JSON.stringify(mode)}; expected 'public' or 'private'`);
    }
    this.mode = mode;
    return this;
  }

  getView(mode = this.mode) {
    const key = mode === MODE_PRIVATE ? MODE_PRIVATE : MODE_PUBLIC;
    return this._views[key];
  }

  /** Render the active (or named) view as a Braille glyph string. */
  render(mode = this.mode) {
    return this.getView(mode).toBraille();
  }

  // ---- Bidirectional location -------------------------------------------------

  cellAt(index, mode = this.mode) {
    return this.getView(mode).cellAt(index);
  }

  /** Display cell index -> original source range. */
  cellToRange(index, mode = this.mode) {
    return this.getView(mode).cellToRange(index);
  }

  /** Original source offset -> display cell index. */
  offsetToCell(offset, mode = this.mode) {
    return this.getView(mode).offsetToCell(offset);
  }

  /** Original source interval -> display cell indices. */
  rangeToCells(start, end, mode = this.mode) {
    return this.getView(mode).rangeToCells(start, end);
  }

  // ---- Routing keys -----------------------------------------------------------

  /** Press the routing key above a cell in the active (or named) view. */
  routeCell(index, mode = this.mode) {
    return this.getView(mode).route(index);
  }

  /** Alias emphasizing the hardware routing-key semantics. */
  pressRouteKey(index) {
    return this.routeCell(index, this.mode);
  }

  /** All route-key selections for a view (one stop per cell). */
  routeAll(mode = this.mode) {
    return this.getView(mode).routeAll();
  }

  /**
   * Move the route anchor by `delta` cells (clamped to the stream) and return
   * the selection at the resulting cell. A placeholder destination selects the
   * whole field; crossing a field costs exactly one cell step.
   */
  moveRoute(index, delta = 1, mode = this.mode) {
    const view = this.getView(mode);
    const target = Math.max(0, Math.min(view.length - 1, Number(index) + Number(delta)));
    return view.route(target);
  }

  /** Select a field directly by id (its placeholder in the public view). */
  selectField(fieldId, mode = MODE_PUBLIC) {
    const view = this.getView(mode);
    const index = view.cells.findIndex(
      (c) => c.kind === 'placeholder' && c.fieldId === fieldId,
    );
    if (index === -1) {
      throw new Error(`Field ${JSON.stringify(fieldId)} has no placeholder cell in ${mode} view`);
    }
    return view.route(index);
  }

  /**
   * Privacy audit for the owner: per-field placeholder facts. The public
   * display surface itself only ever exposes `displayedCells: 1`.
   */
  privacyReport() {
    const view = this._views.public;
    return this.fields.map((field) => {
      const placeholderIndex = view.cells.findIndex(
        (c) => c.kind === 'placeholder' && c.fieldId === field.id,
      );
      return {
        fieldId: field.id,
        label: field.label,
        sourceRange: { start: field.start, end: field.end },
        sourceLength: field.end - field.start,
        placeholderCellIndex: placeholderIndex,
        placeholderMask: this.placeholderMask,
        displayedCells: 1,
      };
    });
  }

  // ---- Editing + undo --------------------------------------------------------

  /**
   * Insert `chunk` at source offset `offset` (UTF-16 code-unit index) as one
   * edit stroke. Field ranges are adjusted with the half-open boundary
   * convention documented in adjustFieldForInsert. Both projections and all
   * maps are rebuilt; the previous document state is pushed onto the undo
   * stack.
   *
   * @returns {{ok:true, action:'insert', offset:number, inserted:string, text:string, mode:string, view:View}}
   */
  insertText(offset, chunk) {
    if (typeof chunk !== 'string') throw new TypeError('inserted content must be a string');
    const p = Number(offset);
    if (!Number.isInteger(p) || p < 0 || p > this.text.length) {
      throw new RangeError(`Insert offset ${offset} out of range for text length ${this.text.length}`);
    }

    this.history.push({
      text: this.text,
      fields: this.fields.map((f) => ({ ...f })),
    });

    const insertedLength = chunk.length;
    this.text = this.text.slice(0, p) + chunk + this.text.slice(p);
    this.fields = this.fields
      .map((f) => adjustFieldForInsert(f, p, insertedLength))
      .sort((a, b) => a.start - b.start || a.end - b.end);

    this._rebuildViews();
    return {
      ok: true,
      action: 'insert',
      offset: p,
      inserted: chunk,
      text: this.text,
      mode: this.mode,
      view: this.activeView,
    };
  }

  /** Alias for insertText. */
  insert(offset, chunk) {
    return this.insertText(offset, chunk);
  }

  /**
   * Revert exactly one edit stroke (the most recent insert). Restores text and
   * field ranges from the snapshot and rebuilds both views/maps.
   * @returns {{ok:boolean, action:'undo', reason?:string, text?:string, mode?:string, view?:View}}
   */
  undo() {
    const snapshot = this.history.pop();
    if (!snapshot) {
      return { ok: false, action: 'undo', reason: 'no-edit-history' };
    }
    this.text = snapshot.text;
    this.fields = snapshot.fields.map((f) => ({ ...f }));
    this._rebuildViews();
    return {
      ok: true,
      action: 'undo',
      text: this.text,
      mode: this.mode,
      view: this.activeView,
    };
  }

  _rebuildViews() {
    this._views.public = buildPublicView(this);
    this._views.private = buildPrivateView(this);
  }
}

export function createBrailleDisplay(input) {
  return new BrailleDisplay(input);
}
