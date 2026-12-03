// Stable identifiers and the total ordering used by the sequence middleware.
//
// Operation id (opId)  : "<author>:<seq>"   e.g. "alice:3"
//   - author: client id, [A-Za-z0-9_-]{1,32}
//   - seq   : positive, monotonic per author, incremented for EVERY operation
//             the author mints (insert / delete / undo / redo).
//
// Stable character id (charId): "<opId>#<index>"  e.g. "alice:3#1"
//   - index is the code-point offset inside the inserted text.
//   - char ids are globally unique, immutable and stable across replicas and
//     across undo/redo (undo only changes visibility, never identity).

export const ROOT_ANCHOR = null;

const AUTHOR_RE = /^[A-Za-z0-9_-]{1,32}$/;
const OP_ID_RE = /^([A-Za-z0-9_-]+):(\d+)$/;

export function isValidAuthor(author) {
  return typeof author === 'string' && AUTHOR_RE.test(author);
}

export function makeOpId(author, seq) {
  return `${author}:${seq}`;
}

export function parseOpId(id) {
  if (typeof id !== 'string') {
    throw new TypeError(`op id must be a string, got ${typeof id}`);
  }
  const match = OP_ID_RE.exec(id);
  if (!match) {
    throw new Error(`malformed op id "${id}": expected "<author>:<positive-seq>"`);
  }
  return { author: match[1], seq: Number(match[2]) };
}

/**
 * Total order over operation ids.
 * Primary key: author id lexicographically (fixed, replica-independent).
 * Secondary key: the author's own monotonic sequence number (numeric).
 *
 * Every replica runs this exact comparator over the replicated id set, so the
 * DFS expansion is deterministic regardless of delivery order.
 */
export function compareOpId(a, b) {
  const pa = parseOpId(a);
  const pb = parseOpId(b);
  if (pa.author < pb.author) return -1;
  if (pa.author > pb.author) return 1;
  return pa.seq - pb.seq;
}

export function makeCharId(opId, index) {
  return `${opId}#${index}`;
}

export function parseCharId(charId) {
  if (typeof charId !== 'string') {
    throw new TypeError(`char id must be a string, got ${typeof charId}`);
  }
  const hash = charId.lastIndexOf('#');
  if (hash <= 0 || hash === charId.length - 1) {
    throw new Error(`malformed char id "${charId}": expected "<opId>#<index>"`);
  }
  const opId = charId.slice(0, hash);
  const indexText = charId.slice(hash + 1);
  if (!/^\d+$/.test(indexText)) {
    throw new Error(`malformed char id "${charId}": char index must be a non-negative integer`);
  }
  return { opId, index: Number(indexText) };
}
