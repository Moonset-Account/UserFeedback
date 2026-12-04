// 增量维护模块：有向边表自连接三次的闭合三步游走（三角形）计数视图。
//
// 视图定义（袋语义）：
//   SELECT e1.label, e2.label, e3.label, COUNT(*)
//   FROM edges e1, edges e2, edges e3
//   WHERE e1.dst = e2.src AND e2.dst = e3.src AND e3.dst = e1.src
//   GROUP BY e1.label, e2.label, e3.label;
//
// - 边可重复：每条 (src, dst, label) 边带有重数（multiplicity），三个别名都按袋语义取行。
// - 自环可以在一次匹配里被多次使用（同一条边可同时充当 e1/e2/e3）。
// - 第一条边的位置有意义：分组标签三元组 (l1, l2, l3) 有序，(a,b,c) 与 (b,c,a) 是不同组。
// - 事务成批提交插入 / 删除 / 换标签，附稳定事务编号；提交后报告每组净变化与新总数。
// - 任何删除导致某条边最终重数为负 => 整批回滚。
// - 支持血缘追问：某组在某事务中的变化由哪些原始边组合 (e1, e2, e3) 造成。

const edgeKeyOf = (src, dst, label) => JSON.stringify([src, dst, label]);
const groupKeyOf = (l1, l2, l3) => JSON.stringify([l1, l2, l3]);

function assertEndpoint(value, name) {
  const t = typeof value;
  if (t !== 'string' && t !== 'number') {
    throw new TypeError(`${name} must be a string or number, got ${t}`);
  }
}

function assertCount(count, name = 'count') {
  if (!Number.isInteger(count) || count <= 0) {
    throw new TypeError(`${name} must be a positive integer, got ${count}`);
  }
}

// 把一批操作规范化为有符号边增量序列：[{src, dst, label, delta}]。
// 支持的操作：
//   {op:'insert',  src, dst, label, count}
//   {op:'delete',  src, dst, label, count}
//   {op:'relabel', src, dst, from, to, count}   （等价于同批删旧标签 + 增新标签）
export function normalizeOps(ops) {
  if (!Array.isArray(ops)) throw new TypeError('ops must be an array');
  const deltas = [];
  for (const op of ops) {
    if (op === null || typeof op !== 'object') throw new TypeError('each op must be an object');
    assertEndpoint(op.src, 'op.src');
    assertEndpoint(op.dst, 'op.dst');
    switch (op.op) {
      case 'insert':
        assertEndpoint(op.label, 'op.label');
        assertCount(op.count);
        deltas.push({ src: op.src, dst: op.dst, label: op.label, delta: op.count });
        break;
      case 'delete':
        assertEndpoint(op.label, 'op.label');
        assertCount(op.count);
        deltas.push({ src: op.src, dst: op.dst, label: op.label, delta: -op.count });
        break;
      case 'relabel':
        assertEndpoint(op.from, 'op.from');
        assertEndpoint(op.to, 'op.to');
        assertCount(op.count);
        deltas.push({ src: op.src, dst: op.dst, label: op.from, delta: -op.count });
        deltas.push({ src: op.src, dst: op.dst, label: op.to, delta: op.count });
        break;
      default:
        throw new TypeError(`unknown op: ${String(op.op)}`);
    }
  }
  return deltas;
}

export class TriangleView {
  #edges = new Map(); // edgeKey -> {src, dst, label, mult}
  #out = new Map();   // src -> Set<edgeKey>
  #in = new Map();    // dst -> Set<edgeKey>
  #view = new Map();  // groupKey -> count
  #txns = new Map();  // txnId -> {changes: Map<groupKey, delta>, lineage: Map<groupKey, Map<tripleKey, {triple, count}>>}

  #addToIndex(index, node, edgeKey) {
    let set = index.get(node);
    if (set === undefined) index.set(node, (set = new Set()));
    set.add(edgeKey);
  }

  #removeFromIndex(index, node, edgeKey) {
    const set = index.get(node);
    if (set !== undefined) {
      set.delete(edgeKey);
      if (set.size === 0) index.delete(node);
    }
  }

  #record(changes, lineage, groupKey, amount, tripleKeys) {
    if (amount === 0) return;
    changes.set(groupKey, (changes.get(groupKey) ?? 0) + amount);
    this.#view.set(groupKey, (this.#view.get(groupKey) ?? 0) + amount);
    if (this.#view.get(groupKey) === 0) this.#view.delete(groupKey);

    let groupLineage = lineage.get(groupKey);
    if (groupLineage === undefined) lineage.set(groupKey, (groupLineage = new Map()));
    const tripleKey = tripleKeys.join(''); // 各分量本身是 JSON 数组字符串，拼接即可唯一
    let entry = groupLineage.get(tripleKey);
    if (entry === undefined) {
      groupLineage.set(tripleKey, (entry = { triple: tripleKeys.map((k) => JSON.parse(k)), count: 0 }));
    }
    entry.count += amount;
  }

  // 应用单条有符号边增量。核心是不动点展开：
  // 同一条边可能在一次匹配中占多个位置（自环），因此按位置顺序展开，
  // 位置 j < i 用新重数、j > i 用旧重数，保证 (m+d)^k 展开逐项正确。
  #applyDelta({ src, dst, label, delta }, changes, lineage) {
    const key = edgeKeyOf(src, dst, label);
    const entry = this.#edges.get(key);
    const oldM = entry === undefined ? 0 : entry.mult;
    const newM = oldM + delta;
    if (newM < 0) throw new Error('internal: negative multiplicity reached during apply');

    // 位置 posI 上本边取 delta，位置 posJ 上的完成边取“虚拟重数”。
    const vmult = (edgeKey, posJ, posI) => {
      if (edgeKey === key) return posJ < posI ? newM : oldM;
      const e = this.#edges.get(edgeKey);
      return e === undefined ? 0 : e.mult;
    };

    // 新插入的自环尚未进入索引，但它可以在同一次匹配里充当自己的完成边
    // （自环在三个位置上被多次使用），把它作为合成候选补进迭代。
    const extra = oldM === 0 && src === dst ? [key] : [];
    const labelOf = (k) => (k === key ? label : this.#edges.get(k).label);

    // 位置 1：e1 = (a,b)，需要 e2 = (b,c) 与 e3 = (c,a)。
    {
      const outB = [...(this.#out.get(dst) ?? []), ...extra];
      const inA = [...(this.#in.get(src) ?? []), ...extra];
      for (const k2 of outB) {
        const e2dst = k2 === key ? dst : this.#edges.get(k2).dst;
        for (const k3 of inA) {
          const e3src = k3 === key ? src : this.#edges.get(k3).src;
          if (e3src !== e2dst) continue;
          const w = vmult(k2, 2, 1) * vmult(k3, 3, 1);
          this.#record(changes, lineage, groupKeyOf(label, labelOf(k2), labelOf(k3)), delta * w, [key, k2, k3]);
        }
      }
    }

    // 位置 2：e2 = (a,b)，需要 e1 = (v0,a) 与 e3 = (b,v0)，且 e3.dst = e1.src。
    {
      const inA = [...(this.#in.get(src) ?? []), ...extra];
      const outB = [...(this.#out.get(dst) ?? []), ...extra];
      for (const k1 of inA) {
        const e1src = k1 === key ? src : this.#edges.get(k1).src;
        for (const k3 of outB) {
          const e3dst = k3 === key ? dst : this.#edges.get(k3).dst;
          if (e3dst !== e1src) continue;
          const w = vmult(k1, 1, 2) * vmult(k3, 3, 2);
          this.#record(changes, lineage, groupKeyOf(labelOf(k1), label, labelOf(k3)), delta * w, [k1, key, k3]);
        }
      }
    }

    // 位置 3：e3 = (a,b)，需要 e1 = (b,v1) 与 e2 = (v1,a)。
    {
      const outB = [...(this.#out.get(dst) ?? []), ...extra];
      const inA = [...(this.#in.get(src) ?? []), ...extra];
      for (const k1 of outB) {
        const e1dst = k1 === key ? dst : this.#edges.get(k1).dst;
        for (const k2 of inA) {
          const e2src = k2 === key ? src : this.#edges.get(k2).src;
          if (e2src !== e1dst) continue;
          const w = vmult(k1, 1, 3) * vmult(k2, 2, 3);
          this.#record(changes, lineage, groupKeyOf(labelOf(k1), labelOf(k2), label), delta * w, [k1, k2, key]);
        }
      }
    }

    // 三个位置的增量都算完后，才落写本边的新重数。
    if (newM === 0) {
      this.#edges.delete(key);
      this.#removeFromIndex(this.#out, src, key);
      this.#removeFromIndex(this.#in, dst, key);
    } else if (oldM === 0) {
      this.#edges.set(key, { src, dst, label, mult: newM });
      this.#addToIndex(this.#out, src, key);
      this.#addToIndex(this.#in, dst, key);
    } else {
      entry.mult = newM;
    }
  }

  /**
   * 提交一个事务。
   * @param {string|number} txnId 稳定事务编号，不得重复（回滚的事务不占用编号）。
   * @param {Array} ops 操作数组：insert / delete / relabel。
   * @returns 成功：{ok:true, txnId, changes:[{group:[l1,l2,l3], delta, total}]}；
   *          某条边最终重数为负：{ok:false, rolledBack:true, reason, edge, multiplicity}，状态不变。
   */
  commit(txnId, ops) {
    const t = typeof txnId;
    if (t !== 'string' && t !== 'number') throw new TypeError('txnId must be a string or number');
    if (this.#txns.has(txnId)) throw new Error(`duplicate txnId: ${String(txnId)}`);
    const deltas = normalizeOps(ops);

    // 先校验整批最终重数：任何删除使某边最终重数为负 => 整批回滚，不产生任何副作用。
    const finalMults = new Map(); // edgeKey -> final mult（仅受影响的边）
    for (const d of deltas) {
      const key = edgeKeyOf(d.src, d.dst, d.label);
      const base = finalMults.has(key) ? finalMults.get(key) : (this.#edges.get(key)?.mult ?? 0);
      finalMults.set(key, base + d.delta);
    }
    for (const [key, m] of finalMults) {
      if (m < 0) {
        const [src, dst, label] = JSON.parse(key);
        return {
          ok: false,
          rolledBack: true,
          reason: 'negative-multiplicity',
          edge: { src, dst, label },
          multiplicity: m,
        };
      }
    }

    const changes = new Map();
    const lineage = new Map();
    // 判定只约束“最终”重数非负；批内可能先删后增同一未存在的边。
    // 单步增量对任意顺序都精确（最终状态相同，血缘按三元组差分望远镜求和），
    // 因此把正增量排在负增量之前应用，保证每条边的中间重数 >= 最终重数 >= 0。
    const ordered = [...deltas.filter((d) => d.delta > 0), ...deltas.filter((d) => d.delta < 0)];
    for (const d of ordered) this.#applyDelta(d, changes, lineage);
    this.#txns.set(txnId, { changes, lineage });

    const changeList = [];
    for (const [groupKey, delta] of changes) {
      if (delta === 0) continue;
      changeList.push({ group: JSON.parse(groupKey), delta, total: this.#view.get(groupKey) ?? 0 });
    }
    changeList.sort((a, b) => JSON.stringify(a.group).localeCompare(JSON.stringify(b.group)));
    return { ok: true, txnId, changes: changeList };
  }

  /** 某组当前总数；未出现的组为 0。group 为 [l1, l2, l3]。 */
  countOf(group) {
    return this.#view.get(groupKeyOf(group[0], group[1], group[2])) ?? 0;
  }

  /** 当前所有非零组：{group:[l1,l2,l3], count}，按组排序。 */
  counts() {
    const out = [];
    for (const [groupKey, count] of this.#view) out.push({ group: JSON.parse(groupKey), count });
    out.sort((a, b) => JSON.stringify(a.group).localeCompare(JSON.stringify(b.group)));
    return out;
  }

  /** 某条边的当前重数。 */
  edgeMultiplicity(src, dst, label) {
    return this.#edges.get(edgeKeyOf(src, dst, label))?.mult ?? 0;
  }

  /** 当前边表快照：[{src, dst, label, mult}]。 */
  edges() {
    return [...this.#edges.values()].map((e) => ({ ...e }));
  }

  /**
   * 血缘追问：事务 txnId 中，某组的变化由哪些原始边组合造成。
   * @returns [{edges:[[src,dst,label],[src,dst,label],[src,dst,label]], contribution}]，
   *          各贡献之和等于该组在该事务中的净变化。
   */
  explain(txnId, group) {
    const txn = this.#txns.get(txnId);
    if (txn === undefined) throw new Error(`unknown txnId: ${String(txnId)}`);
    const groupLineage = txn.lineage.get(groupKeyOf(group[0], group[1], group[2]));
    if (groupLineage === undefined) return [];
    const out = [];
    for (const { triple, count } of groupLineage.values()) {
      if (count !== 0) out.push({ edges: triple.map((e) => [...e]), contribution: count });
    }
    out.sort((a, b) => JSON.stringify(a.edges).localeCompare(JSON.stringify(b.edges)));
    return out;
  }

  /** 从事务记录中查某组在某事务里的净变化（无记录返回 0）。 */
  deltaOf(txnId, group) {
    const txn = this.#txns.get(txnId);
    if (txn === undefined) throw new Error(`unknown txnId: ${String(txnId)}`);
    return txn.changes.get(groupKeyOf(group[0], group[1], group[2])) ?? 0;
  }

  /** 从零全量重算视图（对照用），返回 Map<groupKey, count>。 */
  recompute() {
    return fullJoin(this.edges());
  }
}

/**
 * 独立的全量连接实现（验证用预言机）：对边列表 [{src,dst,label,mult}]
// 直接三重循环求闭合三步游走的分组计数，返回 Map<groupKey, count>。
 */
export function fullJoin(edgeList) {
  const edges = new Map(); // key -> {src,dst,label,mult}
  const out = new Map();
  const inIdx = new Map();
  for (const { src, dst, label, mult } of edgeList) {
    if (!Number.isInteger(mult) || mult <= 0) throw new TypeError('mult must be a positive integer');
    const key = edgeKeyOf(src, dst, label);
    if (edges.has(key)) throw new Error(`duplicate edge in list: ${key}`);
    edges.set(key, { src, dst, label, mult });
    if (!out.has(src)) out.set(src, []);
    if (!inIdx.has(dst)) inIdx.set(dst, []);
    out.get(src).push(key);
    inIdx.get(dst).push(key);
  }
  const result = new Map();
  for (const e1 of edges.values()) {
    for (const k2 of out.get(e1.dst) ?? []) {
      const e2 = edges.get(k2);
      for (const k3 of inIdx.get(e1.src) ?? []) {
        const e3 = edges.get(k3);
        if (e3.src !== e2.dst) continue;
        const gk = groupKeyOf(e1.label, e2.label, e3.label);
        result.set(gk, (result.get(gk) ?? 0) + e1.mult * e2.mult * e3.mult);
      }
    }
  }
  return result;
}
