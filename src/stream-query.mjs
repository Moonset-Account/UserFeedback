// Streaming tree query module.
//
// The collector feeds an ordered event stream consisting of:
//   { type: 'open',  name, attrs? }
//   { type: 'text',  value }
//   { type: 'close', name? }
//
// Nodes are selected by a combination of:
//   - ancestor condition      (an open ancestor must match)
//   - immediate prev-sibling  (the immediately preceding element sibling must
//                              match, or be absent)
//   - child existence         (a child matching a predicate must exist)
//
// Conditions that do not depend on descendants are decided when the node opens.
// A child-existence condition can only be decided when the node closes, so such
// nodes stay "pending". Pending nodes keep their position in document order
// inside an ordered queue and can never be overtaken by a later node that
// becomes decided earlier: output is drained strictly from the queue head.

/** Node state while it lives inside the processor. */
const STATE = {
  PENDING: 'pending',
  MATCH: 'match',
  REJECT: 'reject',
};

/** Predicate marker meaning "the element must have no preceding sibling". */
export const ABSENT = Symbol('streamQuery.absentSibling');

/** Thrown for malformed events or an inconsistent open/close event order. */
export class StreamQueryError extends Error {
  constructor(message) {
    super(message);
    this.name = 'StreamQueryError';
  }
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** Build a predicate from a function or a partial node descriptor. */
function descriptorPredicate(desc) {
  if (typeof desc === 'function') return desc;
  if (desc === ABSENT) return desc;
  if (!isPlainObject(desc)) {
    throw new StreamQueryError('selector predicate must be a function or a descriptor object');
  }
  const wantName = Object.prototype.hasOwnProperty.call(desc, 'name') ? desc.name : null;
  const wantAttrs = isPlainObject(desc.attrs) ? desc.attrs : null;
  return (node) => {
    if (wantName !== null && node.name !== wantName) return false;
    if (wantAttrs !== null) {
      const attrs = node.attrs || {};
      for (const key of Object.keys(wantAttrs)) {
        if (attrs[key] !== wantAttrs[key]) return false;
      }
    }
    return true;
  };
}

/**
 * Normalize a selector into internally stored predicate functions.
 *
 * Selector shape:
 *   name?      string            shorthand node-name equality
 *   attrs?     object            every key/value must match the node attrs
 *   self?      function|object   custom/descriptor predicate on the node itself
 *   ancestor?  function|object   at least one open ancestor must match
 *   prevSibling? function|object|ABSENT  immediate preceding element sibling
 *   hasChild?  function|object   at least one direct element child must match
 */
function normalizeSelector(selector) {
  if (typeof selector === 'string') {
    selector = { name: selector };
  }
  if (!isPlainObject(selector)) {
    throw new StreamQueryError('selector must be a string or an object');
  }
  return {
    name: selector.name,
    attrs: isPlainObject(selector.attrs) ? selector.attrs : null,
    self: selector.self !== undefined ? descriptorPredicate(selector.self) : null,
    ancestor: selector.ancestor !== undefined ? descriptorPredicate(selector.ancestor) : null,
    prevSibling:
      selector.prevSibling === ABSENT
        ? ABSENT
        : selector.prevSibling !== undefined
          ? descriptorPredicate(selector.prevSibling)
          : null,
    hasChild: selector.hasChild !== undefined ? descriptorPredicate(selector.hasChild) : null,
  };
}

function snapshot(frame) {
  return {
    id: frame.id,
    name: frame.name,
    attrs: frame.attrs,
    depth: frame.depth,
  };
}

/**
 * Create a streaming query processor.
 *
 * @param {object|string|function} selector node selection conditions
 * @returns {{process: Function, save: Function, load: Function, state: object}}
 */
export function createStreamQuery(selector) {
  const query = normalizeSelector(selector);

  // Open element frames keyed by their monotonic open-order id.
  const frames = new Map();
  // Open ancestor frames, outermost first.
  const stack = [];
  // One entry per node that can still be emitted, in document order.
  const queue = [];
  let nextId = 1;
  const outputs = [];

  function selfMatches(frame) {
    if (query.name !== undefined && frame.name !== query.name) return false;
    if (query.attrs !== null) {
      for (const key of Object.keys(query.attrs)) {
        if (frame.attrs[key] !== query.attrs[key]) return false;
      }
    }
    if (query.self !== null && !query.self(snapshot(frame))) return false;
    return true;
  }

  function ancestorMatches(frame) {
    if (query.ancestor === null) return true;
    for (const ancestor of stack) {
      if (query.ancestor(snapshot(ancestor))) return true;
    }
    return false;
  }

  function prevSiblingMatches(frame) {
    if (query.prevSibling === null) return true;
    const parent = stack.length > 0 ? stack[stack.length - 1] : null;
    // Evaluated while the current node is not yet linked into its parent, so
    // lastChildId points at the immediately preceding element sibling.
    const prevId = parent === null ? null : parent.lastChildId;
    if (query.prevSibling === ABSENT) return prevId === null;
    if (prevId === null) return false;
    const prevSibling = frames.get(prevId);
    return query.prevSibling(snapshot(prevSibling));
  }

  function handleOpen(event) {
    const frame = {
      id: nextId++,
      name: event.name,
      attrs: isPlainObject(event.attrs) ? event.attrs : {},
      depth: stack.length,
      lastChildId: null,
      state: STATE.PENDING,
      needsChild: query.hasChild !== null,
    };
    frames.set(frame.id, frame);

    const parent = stack.length > 0 ? stack[stack.length - 1] : null;
    if (parent !== null) {
      // A matching child satisfies the parent's child-existence condition.
      if (parent.needsChild && query.hasChild(snapshot(frame))) {
        parent.hasChildMatch = true;
      }
      // Deliberately do NOT update parent.lastChildId yet: prevSiblingMatches
      // must observe the preceding sibling, not the node currently opening.
    }

    const decidedAtOpen =
      !frame.needsChild && selfMatches(frame) && ancestorMatches(frame) && prevSiblingMatches(frame);
    if (frame.needsChild) {
      // Only decidable at close time.
      frame.state = STATE.PENDING;
    } else {
      frame.state = decidedAtOpen ? STATE.MATCH : STATE.REJECT;
    }

    // Now that the prev-sibling condition has been evaluated, the node becomes
    // the last element child of its parent.
    if (parent !== null) parent.lastChildId = frame.id;
    queue.push({ id: frame.id, state: frame.state });
    stack.push(frame);
  }

  function handleClose(event) {
    if (stack.length === 0) {
      throw new StreamQueryError('close event without an open node');
    }
    const frame = stack.pop();
    if (event.name !== undefined && event.name !== frame.name) {
      throw new StreamQueryError(
        `close event for "${event.name}" does not match open node "${frame.name}"`,
      );
    }

    if (frame.needsChild) {
      const matched =
        selfMatches(frame) &&
        ancestorMatches(frame) &&
        prevSiblingMatches(frame) &&
        frame.hasChildMatch === true;
      frame.state = matched ? STATE.MATCH : STATE.REJECT;
      // Frame ids equal queue indices because every open appends one entry.
      queue[frame.id - 1].state = frame.state;
    }
  }

  /** Emit every decided entry from the head; a pending head blocks the rest. */
  function drain() {
    while (queue.length > 0 && queue[0].state !== STATE.PENDING) {
      const entry = queue.shift();
      if (entry.state === STATE.MATCH) {
        outputs.push(snapshot(frames.get(entry.id)));
      }
    }
  }

  /**
   * Feed one event or a batch of events. Returns the matched node snapshots
   * that became releasable while processing this batch, in document order.
   * Previously returned snapshots are never repeated.
   */
  function process(input) {
    const events = Array.isArray(input) ? input : [input];
    for (const event of events) {
      if (!isPlainObject(event) || typeof event.type !== 'string') {
        throw new StreamQueryError('event must be an object with a string "type"');
      }
      if (event.type === 'open') {
        if (typeof event.name !== 'string' || event.name.length === 0) {
          throw new StreamQueryError('open event requires a non-empty string "name"');
        }
        if (event.attrs !== undefined && !isPlainObject(event.attrs)) {
          throw new StreamQueryError('open event "attrs" must be a plain object');
        }
        handleOpen(event);
      } else if (event.type === 'close') {
        if (event.name !== undefined && typeof event.name !== 'string') {
          throw new StreamQueryError('close event "name" must be a string when present');
        }
        handleClose(event);
      } else if (event.type === 'text') {
        if (typeof event.value !== 'string') {
          throw new StreamQueryError('text event requires a string "value"');
        }
        // Text does not alter element structure or sibling adjacency.
      } else {
        throw new StreamQueryError(`unknown event type "${event.type}"`);
      }
    }
    drain();
    // When the outermost node has closed, every node is decided and the queue
    // is empty: release the retained decided context so the next document tree
    // starts from a clean budget.
    if (stack.length === 0 && queue.length === 0 && frames.size > 0) {
      frames.clear();
      nextId = 1;
    }
    return outputs.splice(0, outputs.length);
  }

  /**
   * Capture a plain, JSON-serializable continuation cursor. The cursor stores
   * no selector logic: pass the same selector again when resuming.
   */
  function save() {
    return {
      version: 1,
      nextId,
      stack: stack.map((frame) => frame.id),
      frames: Array.from(frames.values()).map((frame) => ({ ...frame, attrs: { ...frame.attrs } })),
      queue: queue.map((entry) => ({ id: entry.id, state: entry.state })),
    };
  }

  /** Replace this processor's state with a previously saved cursor. */
  function load(cursor) {
    if (!isPlainObject(cursor) || cursor.version !== 1 || !Array.isArray(cursor.frames)) {
      throw new StreamQueryError('invalid stream query cursor');
    }
    frames.clear();
    for (const frame of cursor.frames) {
      if (!isPlainObject(frame) || typeof frame.id !== 'number') {
        throw new StreamQueryError('invalid stream query cursor: malformed frame');
      }
      frames.set(frame.id, { ...frame, attrs: { ...frame.attrs } });
    }
    stack.length = 0;
    for (const id of cursor.stack) {
      const frame = frames.get(id);
      if (frame === undefined) {
        throw new StreamQueryError('invalid stream query cursor: stack references unknown node');
      }
      stack.push(frame);
    }
    queue.length = 0;
    for (const entry of cursor.queue) {
      if (!isPlainObject(entry) || !Object.values(STATE).includes(entry.state)) {
        throw new StreamQueryError('invalid stream query cursor: malformed queue entry');
      }
      queue.push({ id: entry.id, state: entry.state });
    }
    nextId = cursor.nextId;
    return api;
  }

  const api = { process, save, load, get state() {
    return { openDepth: stack.length, pending: queue.length, nextId };
  } };
  return api;
}

/**
 * Convenience helper: run an entire event stream in one call and return every
 * matched node in document order.
 */
export function queryStream(selector, events) {
  const processor = createStreamQuery(selector);
  // process() already returns a flat document-ordered array of snapshots.
  return processor.process(events);
}
