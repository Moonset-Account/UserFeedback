// Shared helpers for the test suite. Not a *.test.mjs file, so the test
// runner does not execute it directly.
import { SequenceMiddleware } from '../src/index.js';

/** Deterministic PRNG (mulberry32) so randomized scenarios are reproducible. */
export function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function shuffled(items, rng) {
  const out = [...items];
  for (let i = out.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rng() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

const ALPHABET = ['a', 'b', 'c', 'x', 'y', '中', '!', '?'];

/**
 * Build a rich, causally-valid multi-author operation log by running several
 * live replicas over a perfect in-process bus (each minted op is immediately
 * applied to every other replica in causal order).
 *
 * The returned `log` is the complete creation-ordered operation stream that
 * can later be delivered to fresh replicas in arbitrary permutations.
 */
export function buildOpLog(seed = 1, steps = 80) {
  const rng = mulberry32(seed);
  const authors = ['alice', 'bob', 'carol'];
  const docs = new Map(authors.map((author) => [author, new SequenceMiddleware({ author })]));
  const log = [];

  const pick = (arr) => arr[Math.floor(rng() * arr.length)];

  const broadcast = (op, originAuthor) => {
    log.push(op);
    for (const [author, doc] of docs) {
      if (author === originAuthor) continue; // origin already applied locally
      doc.applyOp(structuredClone(op));
    }
  };

  const randomText = () => {
    const len = 1 + Math.floor(rng() * 3);
    let text = '';
    for (let i = 0; i < len; i += 1) text += pick(ALPHABET);
    return text;
  };

  for (let step = 0; step < steps; step += 1) {
    const author = pick(authors);
    const doc = docs.get(author);
    const model = doc.render();
    const charIds = [...model.nodes.keys()];
    const ownBusiness = doc
      .getOperations()
      .filter((op) => op.author === author && (op.kind === 'insert' || op.kind === 'delete'));

    const roll = rng();
    try {
      if (roll < 0.42 || charIds.length === 0) {
        const anchor = charIds.length > 0 && rng() < 0.72 ? pick(charIds) : null;
        const op = doc.insert(randomText(), anchor);
        broadcast(op, author);
      } else if (roll < 0.72) {
        // Deleting any concrete character (visible or already hidden) is valid.
        const target = pick(charIds);
        const op = doc.delete(target);
        broadcast(op, author);
      } else if (ownBusiness.length > 0) {
        const target = pick(ownBusiness);
        const intent = doc.getIntent(target.id);
        if (intent === 'undo' && rng() < 0.55) {
          const op = doc.redo(target.id);
          broadcast(op, author);
        } else {
          const op = doc.undo(target.id);
          broadcast(op, author);
        }
      } else {
        const op = doc.insert(randomText(), null);
        broadcast(op, author);
      }
    } catch (err) {
      throw new Error(`buildOpLog(seed=${seed}, step=${step}, author=${author}) failed: ${err.message}`);
    }
  }

  return { log, authors, docs };
}

/**
 * Exact convergence signature: rendered text plus every visible character's
 * 1-based number, stable id and value. Two replicas with the same op set must
 * produce byte-identical signatures.
 */
export function visibleSignature(doc) {
  return JSON.stringify({
    text: doc.getText(),
    chars: doc.getVisibleChars().map((entry) => [entry.no, entry.id, entry.value]),
  });
}

/** Feed ops in the given order and assert every dependency eventually clears. */
export function feedAll(doc, ops, order = ops) {
  for (const op of order) doc.applyOp(op);
  if (doc.getPendingCount() !== 0) {
    throw new Error(`feedAll: ${doc.getPendingCount()} ops still buffered: ${doc.getPendingIds().join(', ')}`);
  }
  return doc;
}
