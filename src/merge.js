// Deterministic ordered adjacent-pair merge engine (byte-level BPE semantics).
//
// Rules are an ordered list of adjacent pairs [left, right]. List order is the
// priority: the earlier a rule appears, the higher its priority. A rule may
// also be given as an object with an explicit integer `priority` (smaller wins).
//
// At every merge step the engine scans all currently adjacent symbol pairs,
// selects the applicable rule with the smallest priority, and — when several
// adjacent positions tie on priority (the same rule firing at several
// positions, or rules sharing an explicit priority) — merges the LEFTMOST
// position first. Exactly one merge is applied per step and the scan restarts,
// so merges created by the previous step participate in the next decision.
// Input starts as individual bytes.

import { toBytes, pairKey, concatBytes } from './bytes.js';

/**
 * Normalize one rule into `{ left, right, priority, index, key }`.
 * Accepted forms:
 *   [left, right]
 *   { pair: [left, right] }
 *   { left, right } | { a, b }
 * with optional `priority` on object forms.
 * @param {unknown} rule
 * @param {number} index
 * @returns {{left:number[],right:number[],priority:number,index:number,key:string}}
 */
export function normalizeRule(rule, index) {
  let left;
  let right;
  let priority;

  if (Array.isArray(rule)) {
    if (rule.length !== 2) {
      throw new RangeError(`rule at index ${index} must be a [left, right] pair`);
    }
    [left, right] = rule;
  } else if (rule !== null && typeof rule === 'object') {
    const r = /** @type {Record<string, unknown>} */ (rule);
    if (Array.isArray(r.pair)) {
      if (r.pair.length !== 2) {
        throw new RangeError(`rule at index ${index} has an invalid pair`);
      }
      [left, right] = r.pair;
    } else {
      left = r.left ?? r.a;
      right = r.right ?? r.b;
    }
    priority = r.priority;
  } else {
    throw new TypeError(`rule at index ${index} must be a pair array or rule object`);
  }

  if (left === undefined || right === undefined) {
    throw new RangeError(`rule at index ${index} is missing left/right sides`);
  }

  const leftBytes = toBytes(left);
  const rightBytes = toBytes(right);
  if (leftBytes.length === 0 || rightBytes.length === 0) {
    throw new RangeError(`rule at index ${index} has an empty side`);
  }

  const normalizedPriority = Number.isInteger(priority) ? /** @type {number} */ (priority) : index;

  return {
    left: leftBytes,
    right: rightBytes,
    priority: normalizedPriority,
    index,
    key: pairKey(leftBytes, rightBytes),
  };
}

/** @param {Array<unknown>} rules */
export function normalizeRules(rules) {
  if (!Array.isArray(rules)) {
    throw new TypeError('merge rules must be provided as an ordered array');
  }
  return rules.map((rule, index) => normalizeRule(rule, index));
}

/**
 * Pair-key -> winning rule. If the same ordered pair is declared by several
 * rules, the one with smallest priority (then smallest declaration index) wins.
 * @param {ReturnType<typeof normalizeRules>} rules
 * @returns {Map<string, ReturnType<typeof normalizeRule>>}
 */
function buildRuleIndex(rules) {
  /** @type {Map<string, ReturnType<typeof normalizeRule>>} */
  const map = new Map();
  for (const rule of rules) {
    const existing = map.get(rule.key);
    if (
      existing === undefined ||
      rule.priority < existing.priority ||
      (rule.priority === existing.priority && rule.index < existing.index)
    ) {
      map.set(rule.key, rule);
    }
  }
  return map;
}

/**
 * Run the merge engine and return the final symbol segmentation together with
 * byte spans in the ORIGINAL input and the ordered merge trace.
 *
 * A node `{ bytes, start, end }` covers original byte indices `[start, end)`.
 *
 * @param {string|Array<number>|Uint8Array} input
 * @param {Array<unknown>} rules
 * @returns {{
 *   bytes: number[],
 *   nodes: Array<{bytes:number[], start:number, end:number}>,
 *   events: Array<{priority:number, ruleIndex:number, key:string, pos:number, merged:{bytes:number[],start:number,end:number}}>
 * }}
 */
export function tokenizeSpans(input, rules) {
  const bytes = toBytes(input);
  const normalizedRules = normalizeRules(rules);
  const ruleByPair = buildRuleIndex(normalizedRules);

  /** @type {Array<{bytes:number[], start:number, end:number}>} */
  let nodes = bytes.map((byte, i) => ({ bytes: [byte], start: i, end: i + 1 }));
  /** @type {Array<object>} */
  const events = [];

  while (nodes.length >= 2) {
    /** @type {{pos:number, rule:ReturnType<typeof normalizeRule>}|null} */
    let best = null;

    for (let i = 0; i < nodes.length - 1; i += 1) {
      const rule = ruleByPair.get(pairKey(nodes[i].bytes, nodes[i + 1].bytes));
      if (rule === undefined) continue;
      if (
        best === null ||
        rule.priority < best.rule.priority ||
        (rule.priority === best.rule.priority && i < best.pos)
      ) {
        best = { pos: i, rule };
      }
    }

    if (best === null) break;

    const { pos, rule } = best;
    const merged = {
      bytes: concatBytes(nodes[pos].bytes, nodes[pos + 1].bytes),
      start: nodes[pos].start,
      end: nodes[pos + 1].end,
    };
    events.push({
      priority: rule.priority,
      ruleIndex: rule.index,
      key: rule.key,
      pos,
      merged: { bytes: merged.bytes.slice(), start: merged.start, end: merged.end },
    });
    nodes.splice(pos, 2, merged);
  }

  return { bytes, nodes, events };
}

/**
 * Return the final merged symbols (byte arrays) for an input.
 * @param {string|Array<number>|Uint8Array} input
 * @param {Array<unknown>} rules
 * @returns {number[][]}
 */
export function mergeSymbols(input, rules) {
  return tokenizeSpans(input, rules).nodes.map((node) => node.bytes.slice());
}

/**
 * Find the final token span that straddles byte boundary `boundary`
 * (the gap between bytes `boundary - 1` and `boundary`).
 * A span `[start, end)` crosses the boundary iff `start < boundary < end`;
 * spans ending or starting exactly on the boundary do not cross it.
 *
 * @param {string|Array<number>|Uint8Array} input
 * @param {Array<unknown>} rules
 * @param {number} boundary integer offset in `[0, inputByteLength]`
 * @returns {{start:number,end:number,bytes:number[]}|null}
 */
export function findCrossing(input, rules, boundary) {
  const { bytes, nodes } = tokenizeSpans(input, rules);
  if (!Number.isInteger(boundary) || boundary < 0 || boundary > bytes.length) {
    throw new RangeError(`boundary must be an integer in [0, ${bytes.length}], got ${String(boundary)}`);
  }
  for (const node of nodes) {
    if (node.start < boundary && boundary < node.end) {
      return { start: node.start, end: node.end, bytes: node.bytes.slice() };
    }
  }
  return null;
}

/**
 * A boundary is safe for an input under the rules when no final merge token
 * straddles it.
 */
export function isBoundarySafe(input, rules, boundary) {
  return findCrossing(input, rules, boundary) === null;
}
