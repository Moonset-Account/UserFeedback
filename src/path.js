// Path grammar for mask paths.
//
// A path is a dot-separated sequence of segments. Internally every segment is
// one of:
//   { t: 'n', n: string }  -- a named record field, a string map key, or a
//                             oneof branch name (schema-guided)
//   { t: 'x', n: number }  -- a numbered extension field, written "#<digits>"
//
// Escaping (canonical encoder uses this form):
//   \.  -> literal dot inside a segment
//   \\  -> literal backslash
//   \[  \] -> literal bracket characters
//   \#  -> a segment whose decoded text looks like "#123" (otherwise #123
//          is parsed as a numbered-extension segment)
// A backslash may escape any following character, so the encoding is
// injective and round-trips arbitrary string keys.
//
// For readability a map key may also be written as a JSON-style bracket
// segment:  labels["a.b"]   (equivalent to  labels.a\.b).
// Two different spellings that parse to the same canonical segment list are
// reported as KEY_COLLISION ("键转义后重名").

import { PatchError, ERROR_CODES as C } from './errors.js';

/** @typedef {{ t: 'n', n: string } | { t: 'x', n: number }} Seg */

function syntaxError(input, index, reason) {
  return new PatchError(C.PATH_SYNTAX, `Invalid path ${JSON.stringify(input)} at position ${index}: ${reason}`, {
    path: input,
    index,
  });
}

/**
 * Read one dotted/escaped segment starting at `i`.
 * Stops at an unescaped '.' or '[' (which begins a bracket segment).
 * @returns {{ seg: Seg, next: number, raw: string }}
 */
function readDottedSegment(input, i) {
  const n = input.length;
  let raw = '';
  let decoded = '';
  let j = i;
  while (j < n) {
    const ch = input[j];
    if (ch === '.' || ch === '[') break;
    if (ch === '\\') {
      if (j + 1 >= n) throw syntaxError(input, j, 'dangling escape "\\");');
      raw += ch + input[j + 1];
      decoded += input[j + 1];
      j += 2;
      continue;
    }
    raw += ch;
    decoded += ch;
    j += 1;
  }
  // Extension marker is recognised on the RAW text so that an escaped
  // "#123" stays an ordinary name segment.
  const ext = /^#(\d+)$/.exec(raw);
  if (ext) {
    return { seg: { t: 'x', n: Number(ext[1]) }, next: j, raw };
  }
  return { seg: { t: 'n', n: decoded }, next: j, raw };
}

/**
 * Read a JSON-style bracket segment `["key"]` starting at `i` (input[i] === '[').
 * @returns {{ seg: Seg, next: number }}
 */
function readBracketSegment(input, i) {
  const n = input.length;
  if (input[i] !== '[') {
    throw syntaxError(input, i, 'bracket segment must start with "["');
  }
  if (i + 1 >= n || input[i + 1] !== '"') {
    throw syntaxError(input, i, 'bracket segment must be ["string"]');
  }
  let j = i + 2; // first character inside the opening quote
  let quoted = '"'; // preserve the opening quote for JSON.parse
  let closed = false;
  while (j < n) {
    const ch = input[j];
    if (ch === '\\') {
      if (j + 1 >= n) throw syntaxError(input, j, 'dangling escape in bracket segment');
      quoted += ch + input[j + 1];
      j += 2;
      continue;
    }
    if (ch === '"') {
      quoted += ch; // closing quote
      j += 1;
      closed = true;
      break;
    }
    quoted += ch;
    j += 1;
  }
  if (!closed) throw syntaxError(input, i, 'unterminated bracket string');
  if (j >= n || input[j] !== ']') {
    throw syntaxError(input, j, 'missing closing "]" for bracket segment');
  }
  let key;
  try {
    key = JSON.parse(quoted);
  } catch (cause) {
    throw syntaxError(input, i, `bad JSON string in bracket segment (${cause.message})`);
  }
  if (typeof key !== 'string') throw syntaxError(input, i, 'bracket segment key must be a string');
  return { seg: { t: 'n', n: key }, next: j + 1 }; // consume ']'
}

/**
 * Parse an encoded path string into canonical segments.
 * @param {string} input
 * @returns {Seg[]}
 */
export function parsePath(input) {
  if (typeof input !== 'string') {
    throw new PatchError(C.PATH_SYNTAX, `Path must be a string, got ${typeof input}`);
  }
  if (input.length === 0) {
    throw new PatchError(C.PATH_EMPTY, 'Path must not be empty', { path: input });
  }
  const segs = [];
  const n = input.length;
  let i = 0;
  while (i < n) {
    if (input[i] === '.') {
      throw syntaxError(input, i, 'unexpected "." (empty segment or leading dot)');
    }
    let read;
    if (input[i] === '[') {
      read = readBracketSegment(input, i);
    } else {
      read = readDottedSegment(input, i);
    }
    segs.push(read.seg);
    i = read.next;
    if (i >= n) break;
    if (input[i] === '.') {
      i += 1; // consume separator; the next loop iteration rejects a trailing dot
      if (i >= n) throw syntaxError(input, n, 'trailing "."');
      continue;
    }
    if (input[i] === '[') {
      // Directly attached bracket segment, e.g. labels["a.b"]
      continue;
    }
    throw syntaxError(input, i, 'unexpected character between path segments');
  }
  if (segs.length === 0) throw new PatchError(C.PATH_EMPTY, 'Path parsed to no segments', { path: input });
  return segs;
}

function encodeName(name) {
  let out = '';
  for (const ch of String(name)) {
    if (ch === '\\' || ch === '.' || ch === '[' || ch === ']') {
      out += '\\' + ch;
    } else {
      out += ch;
    }
  }
  if (/^#\d+$/.test(String(name))) out = '\\' + out;
  return out;
}

/**
 * Encode canonical segments back into the canonical escaped path spelling.
 * @param {Seg[]} segs
 * @returns {string}
 */
export function encodePath(segs) {
  if (!Array.isArray(segs) || segs.length === 0) {
    throw new PatchError(C.PATH_EMPTY, 'Cannot encode an empty segment list');
  }
  return segs
    .map((seg) => {
      if (seg.t === 'x') return `#${seg.n}`;
      if (seg.n === '') return '[""]';
      return encodeName(seg.n);
    })
    .join('.');
}

/** Stable canonical identity of a segment list (spelling-independent). */
export function canonicalKey(segs) {
  return JSON.stringify(segs.map((s) => (s.t === 'x' ? ['x', s.n] : ['n', s.n])));
}

export function segmentsEqual(a, b) {
  return a.t === b.t && (a.t === 'x' ? a.n === b.n : a.n === b.n);
}

/** True when `maybeAncestor` is a strict-or-equal prefix of `path`. */
export function isPrefix(maybeAncestor, path) {
  if (maybeAncestor.length > path.length) return false;
  for (let i = 0; i < maybeAncestor.length; i++) {
    if (!segmentsEqual(maybeAncestor[i], path[i])) return false;
  }
  return true;
}

/**
 * Parse every mask path and enforce the in-patch structural rules:
 *  - syntactically valid paths
 *  - no exact duplicate mask strings
 *  - no two spellings that escape to the same canonical address
 *  - no ancestor/descendant pair ("父子路径并列")
 *
 * @param {string[]} mask
 * @returns {{ parsed: Seg[][], keys: string[] }}
 */
export function analyzeMask(mask) {
  if (!Array.isArray(mask)) {
    throw new PatchError(C.MASK_NOT_ARRAY, 'Patch mask must be an array of path strings');
  }
  const parsed = new Array(mask.length);
  const keys = new Array(mask.length);
  const rawSeen = new Map(); // exact string -> index
  const canonicalSeen = new Map(); // canonical key -> index

  for (let i = 0; i < mask.length; i += 1) {
    const raw = mask[i];
    if (typeof raw !== 'string') {
      throw new PatchError(C.MASK_PATH_NOT_STRING, `Mask entry at index ${i} must be a string`, { index: i });
    }
    const segs = parsePath(raw);
    parsed[i] = segs;
    keys[i] = canonicalKey(segs);

    if (rawSeen.has(raw)) {
      throw new PatchError(
        C.PATH_DUPLICATE,
        `Duplicate mask path ${JSON.stringify(raw)} (indices ${rawSeen.get(raw)} and ${i})`,
        { path: raw, index: i, details: { firstIndex: rawSeen.get(raw) } },
      );
    }
    rawSeen.set(raw, i);

    if (canonicalSeen.has(keys[i])) {
      const j = canonicalSeen.get(keys[i]);
      throw new PatchError(
        C.KEY_COLLISION,
        `Paths ${JSON.stringify(mask[j])} (index ${j}) and ${JSON.stringify(raw)} (index ${i}) ` +
          'address the same key after escaping/unescaping; the whole patch is rejected.',
        { path: raw, index: i, details: { otherPath: mask[j], otherIndex: j } },
      );
    }
    canonicalSeen.set(keys[i], i);
  }

  for (let i = 0; i < parsed.length; i += 1) {
    for (let j = i + 1; j < parsed.length; j += 1) {
      let ancestor;
      let descendant;
      let ancestorIndex;
      let descendantIndex;
      if (isPrefix(parsed[i], parsed[j])) {
        ancestor = mask[i];
        descendant = mask[j];
        ancestorIndex = i;
        descendantIndex = j;
      } else if (isPrefix(parsed[j], parsed[i])) {
        ancestor = mask[j];
        descendant = mask[i];
        ancestorIndex = j;
        descendantIndex = i;
      } else {
        continue;
      }
      throw new PatchError(
        C.PARENT_CHILD,
        `Mask paths ${JSON.stringify(ancestor)} (index ${ancestorIndex}) and ${JSON.stringify(
          descendant,
        )} (index ${descendantIndex}) are parent/child paths listed together; the whole patch is rejected.`,
        {
          path: descendant,
          index: descendantIndex,
          details: { ancestorPath: ancestor, ancestorIndex, descendantPath: descendant, descendantIndex },
        },
      );
    }
  }

  return { parsed, keys };
}
