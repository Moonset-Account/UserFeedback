// Text tree linearization.
//
// A text tree node is:
//   { type?: string, id?: string, text?: string, children?: TextNode[] }
// Nodes are visited depth-first, pre-order. Each node's own `text` is
// emitted before its children, so concatenating every segment rebuilds the
// full original text. Every emitted character keeps the node path it came
// from, allowing any original-text range to be framed node by node.

/**
 * @typedef {Object} TextNode
 * @property {string} [type]
 * @property {string} [id]
 * @property {string} [text]
 * @property {TextNode[]} [children]
 */

/**
 * @typedef {Object} Segment
 * @property {number[]} path path of child indices from the virtual root
 * @property {string} nodeType
 * @property {string} nodeId
 * @property {number} start code-point offset in the full original text
 * @property {number} end code-point offset in the full original text
 * @property {string} text exact original characters of this segment
 */

/**
 * Flatten a text tree into contiguous character segments.
 *
 * @param {TextNode|TextNode[]} tree a root node or an array of root nodes
 * @returns {{text: string, segments: Segment[], pathIndex: Map<string, {start:number, end:number}>}}
 */
export function linearizeTree(tree) {
  const segments = [];
  const pieces = [];
  const pathIndex = new Map();
  let offset = 0;

  const visit = (node, path) => {
    if (node === null || node === undefined) return;
    const text = typeof node.text === 'string' ? node.text : '';
    if (text.length > 0) {
      const cps = Array.from(text);
      const start = offset;
      const end = offset + cps.length;
      const key = path.join('.');
      segments.push({
        path: [...path],
        nodeType: node.type ?? '',
        nodeId: node.id ?? '',
        start,
        end,
        text,
      });
      pathIndex.set(key, { start, end });
      pieces.push(cps.join(''));
      offset = end;
    }
    const children = Array.isArray(node.children) ? node.children : [];
    children.forEach((child, i) => visit(child, [...path, i]));
  };

  const roots = Array.isArray(tree) ? tree : [tree];
  roots.forEach((root, i) => visit(root, [i]));

  return { text: pieces.join(''), segments, pathIndex };
}

/**
 * Frame an original-text range as one or more node segments. Each returned
 * item carries the node path and the within-node code-point range, so the
 * original characters can be boxed segment by segment in the given tree.
 *
 * @param {Segment[]} segments
 * @param {number} origStart
 * @param {number} origEnd
 * @returns {Array<{path:number[], nodeType:string, nodeId:string, nodeStart:number, nodeEnd:number, text:string}>}
 */
export function segmentsForOrigRange(segments, origStart, origEnd) {
  const result = [];
  for (const seg of segments) {
    if (seg.end <= origStart || seg.start >= origEnd) continue;
    const nodeStart = Math.max(origStart, seg.start) - seg.start;
    const nodeEnd = Math.min(origEnd, seg.end) - seg.start;
    const text = Array.from(seg.text).slice(nodeStart, nodeEnd).join('');
    result.push({
      path: [...seg.path],
      nodeType: seg.nodeType,
      nodeId: seg.nodeId,
      nodeStart,
      nodeEnd,
      text,
    });
  }
  return result;
}
