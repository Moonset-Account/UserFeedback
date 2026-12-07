// Core domain model for the multicast-tree fragmenter.
//
// Model (see README.md for the full statement):
//   * A frame is N integer bytes with byte offsets 0..N. A fragment is a
//     half-open interval [start,end) of frame payload.
//   * A boundary set is a sorted list [0=b0 < b1 < ... < bk=N]. Internally we
//     encode it as a bit mask over the N-1 internal byte positions: bit j
//     (0-based) means a boundary at offset j+1.
//   * Every fragment carries `headerSize` header bytes. The LAST fragment of
//     an edge's own sequence carries alignment padding so that its on-wire
//     length is a multiple of `alignment` (default measured including the
//     header; alignmentBase='payload' measures payload only).
//   * An edge link has a payload cap `cap` (max frame bytes per fragment) and
//     a per-byte `weight`. Edge cost = weight * actual on-wire bytes, where
//     on-wire bytes = N (payload, invariant) + fragmentCount*headerSize +
//     last-fragment padding.
//   * Hierarchy rule: the source chooses ONE boundary set B0 used on every
//     root edge. On every downstream edge a node may only keep the incoming
//     boundaries or add new ones, never merge: B_child is a refinement of
//     B_incoming (mask inclusion).

export class FragmenterError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'FragmenterError';
    this.code = code;
  }
}

export const DEFAULT_HEADER_SIZE = 2;
export const DEFAULT_ALIGNMENT = 4;
export const DEFAULT_ALIGNMENT_BASE = 'wire'; // 'wire' | 'payload'
export const DEFAULT_MAX_FRAME_SIZE = 20; // 2^(N-1) masks: exact exhaustive scope

const EDGE_FROM_ALIASES = ['from', 'src', 'source', 'parent', 'u'];
const EDGE_TO_ALIASES = ['to', 'dst', 'dest', 'destination', 'target', 'child', 'v'];
const EDGE_CAP_ALIASES = ['maxPayload', 'payloadLimit', 'payloadCap', 'cap', 'limit', 'mtu', 'maxBytes'];
const EDGE_WEIGHT_ALIASES = ['weight', 'w', 'costWeight', 'factor', 'cost'];
const EDGE_ID_ALIASES = ['id', 'edgeId', 'name'];

function pickField(obj, aliases) {
  for (const key of aliases) {
    if (obj != null && obj[key] !== undefined && obj[key] !== null) return obj[key];
  }
  return undefined;
}

function isNonNegInteger(v) {
  return typeof v === 'number' && Number.isInteger(v) && v >= 0;
}

function isPosInteger(v) {
  return typeof v === 'number' && Number.isInteger(v) && v > 0;
}

/**
 * Normalize and validate a solve request. Accepts either
 * `{ frame: {...}, tree: { root, nodes, edges } }` or a flat object.
 */
export function normalizeRequest(input = {}) {
  if (input == null || typeof input !== 'object') {
    throw new FragmenterError('BAD_REQUEST', 'request must be an object');
  }

  const tree = (input.tree != null && typeof input.tree === 'object') ? input.tree : input;
  const frameInput = (input.frame != null && typeof input.frame === 'object') ? input.frame : {};

  const size = pickField(frameInput, ['size', 'frameSize', 'length', 'bytes', 'n'])
    ?? pickField(input, ['frameSize', 'size', 'length']);
  if (!isPosInteger(size)) {
    throw new FragmenterError('BAD_FRAME_SIZE', `frame.size must be a positive integer, got ${String(size)}`);
  }

  const headerSize = pickField(frameInput, ['headerSize', 'headerBytes', 'header', 'hdr'])
    ?? pickField(input, ['headerSize', 'headerBytes', 'header']);
  const h = headerSize === undefined ? DEFAULT_HEADER_SIZE : headerSize;
  if (!isNonNegInteger(h)) {
    throw new FragmenterError('BAD_HEADER_SIZE', `frame.headerSize must be a non-negative integer, got ${String(h)}`);
  }

  const alignment = pickField(frameInput, ['alignment', 'align', 'alignmentUnit', 'padAlignment'])
    ?? pickField(input, ['alignment', 'align']);
  const a = alignment === undefined ? DEFAULT_ALIGNMENT : alignment;
  if (!isNonNegInteger(a)) {
    throw new FragmenterError('BAD_ALIGNMENT', `frame.alignment must be a non-negative integer, got ${String(a)}`);
  }

  const alignmentBase = pickField(frameInput, ['alignmentBase', 'paddingBase', 'alignBase'])
    ?? pickField(input, ['alignmentBase'])
    ?? DEFAULT_ALIGNMENT_BASE;
  if (alignmentBase !== 'wire' && alignmentBase !== 'payload') {
    throw new FragmenterError('BAD_ALIGNMENT_BASE', `alignmentBase must be 'wire' or 'payload', got ${String(alignmentBase)}`);
  }

  const capIncludesHeader = Boolean(
    pickField(frameInput, ['capIncludesHeader', 'capCountsHeader'])
    ?? pickField(input, ['capIncludesHeader', 'capCountsHeader']) ?? false,
  );

  const maxFrameSize = pickField(input, ['maxFrameSize']) ?? DEFAULT_MAX_FRAME_SIZE;
  if (!isPosInteger(maxFrameSize)) {
    throw new FragmenterError('BAD_OPTION', `maxFrameSize must be a positive integer`);
  }

  const rootId = pickField(tree, ['root', 'rootId', 'source', 'sourceId', 'src']);
  if (rootId === undefined || typeof rootId !== 'string') {
    throw new FragmenterError('BAD_ROOT', 'tree.root (or rootId/source) must be a node id string');
  }

  // Nodes: array of id strings or { id, receiver? } objects.
  const rawNodes = pickField(tree, ['nodes', 'vertices']) ?? [];
  if (!Array.isArray(rawNodes) || rawNodes.length === 0) {
    throw new FragmenterError('BAD_NODES', 'tree.nodes must be a non-empty array');
  }
  const nodeIds = [];
  const receiverSet = new Set();
  for (const node of rawNodes) {
    if (typeof node === 'string') {
      nodeIds.push(node);
    } else if (node != null && typeof node === 'object') {
      const id = pickField(node, ['id', 'nodeId', 'name']);
      if (typeof id !== 'string') throw new FragmenterError('BAD_NODES', 'each node must have a string id');
      nodeIds.push(id);
      if (node.receiver === true || node.subscriber === true || node.isReceiver === true) {
        receiverSet.add(id);
      }
    } else {
      throw new FragmenterError('BAD_NODES', 'node entries must be strings or { id } objects');
    }
  }
  if (new Set(nodeIds).size !== nodeIds.length) {
    throw new FragmenterError('BAD_NODES', 'duplicate node ids');
  }
  if (!nodeIds.includes(rootId)) {
    throw new FragmenterError('BAD_ROOT', `root ${JSON.stringify(rootId)} is not listed in tree.nodes`);
  }

  // Explicit receiver list (receivers: ['a','b'] or [{id:'a'}]).
  const rawReceivers = pickField(tree, ['receivers', 'subscribers', 'leaves']);
  if (Array.isArray(rawReceivers)) {
    for (const r of rawReceivers) {
      const id = typeof r === 'string' ? r : pickField(r, ['id', 'nodeId']);
      if (typeof id !== 'string' || !nodeIds.includes(id)) {
        throw new FragmenterError('BAD_RECEIVERS', `receiver ${JSON.stringify(r)} is not a known node`);
      }
      receiverSet.add(id);
    }
  }

  const rawEdges = pickField(tree, ['edges', 'links']);
  if (!Array.isArray(rawEdges)) {
    throw new FragmenterError('BAD_EDGES', 'tree.edges must be an array');
  }
  if (rawEdges.length === 0 && nodeIds.length > 1) {
    throw new FragmenterError('BAD_EDGES', 'a multi-node tree must contain edges');
  }

  const edges = [];
  const edgeIds = new Set();
  rawEdges.forEach((raw, idx) => {
    if (raw == null || typeof raw !== 'object') {
      throw new FragmenterError('BAD_EDGES', `edge #${idx} must be an object`);
    }
    const from = pickField(raw, EDGE_FROM_ALIASES);
    const to = pickField(raw, EDGE_TO_ALIASES);
    if (typeof from !== 'string' || !nodeIds.includes(from)) {
      throw new FragmenterError('BAD_EDGE', `edge #${idx} has unknown/invalid from node ${JSON.stringify(from)}`);
    }
    if (typeof to !== 'string' || !nodeIds.includes(to)) {
      throw new FragmenterError('BAD_EDGE', `edge #${idx} has unknown/invalid to node ${JSON.stringify(to)}`);
    }
    if (from === to) {
      throw new FragmenterError('BAD_EDGE', `edge #${idx} (${from}->${to}) is a self-loop`);
    }
    const cap = pickField(raw, EDGE_CAP_ALIASES);
    if (!isPosInteger(cap)) {
      throw new FragmenterError('BAD_CAP', `edge ${from}->${to}: maxPayload/cap must be a positive integer, got ${String(cap)}`);
    }
    const weight = pickField(raw, EDGE_WEIGHT_ALIASES) ?? 1;
    if (typeof weight !== 'number' || !Number.isFinite(weight) || weight < 0) {
      throw new FragmenterError('BAD_WEIGHT', `edge ${from}->${to}: weight must be a finite non-negative number, got ${String(weight)}`);
    }
    let id = pickField(raw, EDGE_ID_ALIASES);
    if (id === undefined) id = `e${idx + 1}:${from}->${to}`;
    if (typeof id !== 'string') throw new FragmenterError('BAD_EDGE', `edge #${idx} has a non-string id`);
    if (edgeIds.has(id)) throw new FragmenterError('BAD_EDGE', `duplicate edge id ${JSON.stringify(id)}`);
    edgeIds.add(id);

    edges.push({
      id,
      from,
      to,
      cap,
      weight,
      capIncludesHeader: Boolean(raw.capIncludesHeader === true || capIncludesHeader),
    });
  });

  // Tree topology validation: directed rooted tree (each non-root node has
  // exactly one incoming edge; every node reachable from root; no cycles).
  const children = new Map(nodeIds.map((id) => [id, []]));
  const incomingCount = new Map(nodeIds.map((id) => [id, 0]));
  for (const e of edges) {
    children.get(e.from).push(e);
    incomingCount.set(e.to, (incomingCount.get(e.to) ?? 0) + 1);
  }
  for (const id of nodeIds) {
    if (id !== rootId && incomingCount.get(id) !== 1) {
      throw new FragmenterError(
        'BAD_TREE',
        `node ${JSON.stringify(id)} must have exactly one incoming edge in a rooted tree (has ${incomingCount.get(id)}); `
        + 'multicast tree input must be a directed tree, not a DAG with shared parents',
      );
    }
  }
  if (incomingCount.get(rootId) !== 0) {
    throw new FragmenterError('BAD_TREE', `root ${JSON.stringify(rootId)} must have no incoming edge`);
  }
  const reachable = new Set([rootId]);
  const stack = [rootId];
  while (stack.length) {
    const v = stack.pop();
    for (const e of children.get(v)) {
      if (reachable.has(e.to)) {
        throw new FragmenterError('BAD_TREE', `cycle or reconvergent edge detected at node ${JSON.stringify(e.to)}`);
      }
      reachable.add(e.to);
      stack.push(e.to);
    }
  }
  for (const id of nodeIds) {
    if (!reachable.has(id)) {
      throw new FragmenterError('BAD_TREE', `node ${JSON.stringify(id)} is unreachable from root ${JSON.stringify(rootId)}`);
    }
  }

  const includeBaseline = input.includeBaseline !== false;

  return {
    frame: { size, headerSize: h, alignment: a, alignmentBase },
    rootId,
    nodeIds,
    receiverIds: [...receiverSet],
    edges,
    children,
    options: { maxFrameSize, includeBaseline },
  };
}

/** Number of masks / boundary sets for a frame of N bytes: 2^(N-1). */
export function partitionCount(frameSize) {
  return 1 << (frameSize - 1);
}

/** Boundary offset list for a mask: [0, ...internal boundaries, N]. */
export function boundariesFromMask(mask, frameSize) {
  const b = [0];
  for (let j = 0; j < frameSize - 1; j += 1) {
    if (mask & (1 << j)) b.push(j + 1);
  }
  b.push(frameSize);
  return b;
}

/** Encode a sorted boundary list (including 0 and N) into a mask. */
export function maskFromBoundaries(boundaries, frameSize) {
  let mask = 0;
  for (const b of boundaries) {
    if (b > 0 && b < frameSize) mask |= 1 << (b - 1);
    if (b < 0 || b > frameSize || !Number.isInteger(b)) {
      throw new FragmenterError('BAD_BOUNDARIES', `boundary ${b} outside [0,${frameSize}]`);
    }
  }
  return mask;
}

/**
 * Alignment padding (bytes) added to the last fragment of an edge sequence.
 * The padded on-wire length is rounded up to a multiple of `alignment`.
 */
export function alignmentPadding(payloadLength, headerSize, alignment, base = DEFAULT_ALIGNMENT_BASE) {
  if (!isNonNegInteger(alignment) || alignment <= 1) return 0;
  const baseLength = base === 'payload' ? payloadLength : payloadLength + headerSize;
  return (alignment - (baseLength % alignment)) % alignment;
}

/**
 * Precompute per-mask structural/cost facts in O(2^(N-1)).
 * Arrays are indexed by mask.
 */
export function buildMaskInfo(frameSize, headerSize, alignment, alignmentBase = DEFAULT_ALIGNMENT_BASE) {
  if (!isPosInteger(frameSize)) throw new FragmenterError('BAD_FRAME_SIZE', 'frameSize must be positive integer');
  const P = partitionCount(frameSize);
  const count = new Uint16Array(P); // fragment count = 1 + popcount(mask)
  const tail = new Uint16Array(P); // payload length of the LAST fragment
  const maxSeg = new Uint16Array(P); // longest payload segment
  const maxNonLastSeg = new Uint16Array(P); // longest segment except the last one
  const maxNonLastWire = new Uint32Array(P); // max wire bytes of non-last fragments (wire-cap mode)
  const lastWire = new Uint32Array(P); // wire bytes of the last fragment incl. padding
  const padding = new Uint16Array(P); // padding bytes on the last fragment

  count[0] = 1;
  tail[0] = frameSize;
  maxSeg[0] = frameSize;
  maxNonLastSeg[0] = 0;
  padding[0] = alignmentPadding(frameSize, headerSize, alignment, alignmentBase);
  lastWire[0] = frameSize + headerSize + padding[0];
  maxNonLastWire[0] = 0;

  for (let m = 1; m < P; m += 1) {
    const h = 31 - Math.clz32(m); // highest set bit index -> boundary offset h+1
    const bit = 1 << h;
    const prev = m ^ bit; // mask without the highest (rightmost) boundary
    const lastLen = frameSize - h - 1; // N - (h+1): new last segment
    const oldLastLen = tail[prev]; // old last segment, which the new boundary splits
    const leftLen = oldLastLen - lastLen; // new non-last piece

    count[m] = count[prev] + 1;
    tail[m] = lastLen;
    // The split replaces prev's last segment; maxSeg[prev] may be that segment,
    // so build the max from the non-last pieces of prev plus the two new pieces.
    const nonLastMax = Math.max(maxNonLastSeg[prev], leftLen);
    maxNonLastSeg[m] = nonLastMax;
    maxSeg[m] = Math.max(nonLastMax, lastLen);
    const pad = alignmentPadding(lastLen, headerSize, alignment, alignmentBase);
    padding[m] = pad;
    lastWire[m] = lastLen + headerSize + pad;
    maxNonLastWire[m] = Math.max(maxNonLastWire[prev], leftLen + headerSize);
  }

  return { frameSize, headerSize, alignment, alignmentBase, P, count, tail, maxSeg, maxNonLastSeg, maxNonLastWire, lastWire, padding };
}

/** Whether a mask's partition satisfies an edge's payload/wire cap. */
export function maskFeasible(edge, mask, info) {
  if (edge.capIncludesHeader) {
    return Math.max(info.maxNonLastWire[mask], info.lastWire[mask]) <= edge.cap;
  }
  return info.maxSeg[mask] <= edge.cap;
}

/** Unweighted on-wire byte count of an edge partition (actual bytes). */
export function edgeWireBytes(edge, mask, info) {
  return info.frameSize + info.count[mask] * info.headerSize + info.padding[mask];
}

/** Weighted link cost of an edge partition. */
export function edgeCost(edge, mask, info) {
  return edgeWireBytes(edge, mask, info) * edge.weight;
}

/**
 * Build the full per-edge plan (boundaries, fragments, accounting) for a mask.
 */
export function buildEdgePlan(edge, mask, info, frameMeta) {
  const N = info.frameSize;
  const boundaries = boundariesFromMask(mask, N);
  const fragmentCount = boundaries.length - 1;
  const padBytes = info.padding[mask];
  const fragments = [];
  let payloadBytes = 0;
  let headerBytesTotal = 0;
  let paddingBytesTotal = 0;
  let wireBytesTotal = 0;

  for (let i = 0; i < fragmentCount; i += 1) {
    const start = boundaries[i];
    const end = boundaries[i + 1];
    const payloadLength = end - start;
    const isLast = i === fragmentCount - 1;
    const paddingBytes = isLast ? padBytes : 0;
    const headerBytes = info.headerSize;
    const wireBytes = payloadLength + headerBytes + paddingBytes;
    payloadBytes += payloadLength;
    headerBytesTotal += headerBytes;
    paddingBytesTotal += paddingBytes;
    wireBytesTotal += wireBytes;
    fragments.push({
      index: i,
      start,
      end,
      payloadLength,
      headerBytes,
      paddingBytes,
      wireBytes,
      last: isLast,
    });
  }

  const cost = wireBytesTotal * edge.weight;
  return {
    edgeId: edge.id,
    from: edge.from,
    to: edge.to,
    weight: edge.weight,
    maxPayload: edge.cap,
    capIncludesHeader: edge.capIncludesHeader,
    mask,
    boundaries,
    fragmentCount,
    payloadBytes,
    headerBytes: headerBytesTotal,
    paddingBytes: paddingBytesTotal,
    overheadBytes: headerBytesTotal + paddingBytesTotal,
    wireBytes: wireBytesTotal,
    cost,
    fragments,
  };
}

/**
 * Naive baseline from an ALREADY normalized request: the source slices the
 * frame uniformly at the GLOBAL minimum link cap and every edge keeps that
 * same partition (no hierarchical refine). This is exactly the
 * "source 统一按最小上限切片" strategy from the prompt.
 */
export function buildUniformBaseline(req) {
  const { frame, edges } = req;
  const info = buildMaskInfo(frame.size, frame.headerSize, frame.alignment, frame.alignmentBase);

  const minCap = edges.reduce((m, e) => Math.min(m, e.cap), Infinity);
  // Fixed-size chunks of minCap frame bytes; the final remainder is shorter.
  const boundaries = [];
  for (let b = minCap; b < frame.size; b += minCap) boundaries.push(b);
  boundaries.unshift(0);
  boundaries.push(frame.size);
  const mask = maskFromBoundaries(boundaries, frame.size);

  const edgePlans = edges.map((e) => buildEdgePlan(e, mask, info, frame));
  const totalWireBytes = edgePlans.reduce((s, p) => s + p.wireBytes, 0);
  const totalCost = edgePlans.reduce((s, p) => s + p.cost, 0);

  return {
    strategy: 'uniform-global-min-cap',
    minCap,
    sourceBoundaries: boundaries,
    sourceMask: mask,
    edgePlans,
    edges: Object.fromEntries(edgePlans.map((p) => [p.edgeId, p])),
    totalWireBytes,
    totalCost,
  };
}

/** Normalize input then build the uniform-min-cap baseline. */
export function computeUniformBaseline(requestInput) {
  return buildUniformBaseline(normalizeRequest(requestInput));
}
