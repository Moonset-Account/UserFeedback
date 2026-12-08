/**
 * 测试夹具：一段被拆成 17 个行内节点的正文。
 * 拼接后的全文为：
 * "alpha beta gamma alpha delta alpha epsilon zeta eta theta alpha iota
 *  kappa lambda alpha mu nu xi omicron pi alpha rho sigma tau upsilon
 *  alpha phi chi psi omega alpha"
 * 其中 "alpha" 共出现 8 次，多个词恰好跨在两个或三个节点之间。
 */
export const SEGMENTS = [
  'alpha be',       // 0
  'ta gamma alpha', // 1
  ' de',            // 2
  'lta alpha eps',  // 3
  'ilon zeta',      // 4
  ' eta theta',     // 5
  ' alpha io',      // 6
  'ta kappa',       // 7
  ' lambda',        // 8
  ' alpha mu nu',   // 9
  ' xi omicron',    // 10
  ' pi alpha',      // 11
  ' rho sigma',     // 12
  ' tau upsilon',   // 13
  ' alpha phi',     // 14
  ' chi psi omega', // 15
  ' alpha',         // 16
];

/** 32 条批注：跨节点词、重复词指定第几次出现、文档首尾边界、单节点词 */
export const ANNOTATIONS_32 = [
  { term: 'beta', occurrence: 1 },          // 跨节点 0-1
  { term: 'delta', occurrence: 1 },         // 跨节点 2-3
  { term: 'epsilon', occurrence: 1 },       // 跨节点 3-4
  { term: 'zeta eta', occurrence: 1 },      // 跨节点 4-5
  { term: 'iota', occurrence: 1 },          // 跨节点 6-7
  { term: 'kappa lambda', occurrence: 1 },  // 跨节点 7-8
  { term: 'alpha delta', occurrence: 1 },   // 跨节点 1-2-3（三个节点）
  { term: 'alpha', occurrence: 1 },         // 重复词，位于文档起点
  { term: 'alpha', occurrence: 2 },
  { term: 'alpha', occurrence: 3 },
  { term: 'alpha', occurrence: 4 },
  { term: 'alpha', occurrence: 5 },
  { term: 'alpha', occurrence: 6 },
  { term: 'alpha', occurrence: 7 },
  { term: 'alpha', occurrence: 8 },         // 重复词最后一次，终点在文档末尾
  { term: 'gamma alpha', occurrence: 1 },   // 单节点内（节点 1）
  { term: 'mu nu', occurrence: 1 },         // 单节点内（节点 9）
  { term: 'xi omicron', occurrence: 1 },    // 单节点内（节点 10）
  { term: 'rho sigma', occurrence: 1 },
  { term: 'tau upsilon', occurrence: 1 },
  { term: 'chi psi omega', occurrence: 1 },
  { term: 'a', occurrence: 1 },             // 单字符第一次
  { term: 'a', occurrence: 10 },            // 单字符第十次
  { term: 'ta', occurrence: 2 },            // 重复子串第二次（落在节点 3 的 delta 内）
  { term: 'eta', occurrence: 2 },           // beta/zeta/eta/theta 中的第二次
  { term: 'alpha epsilon', occurrence: 1 }, // 跨节点 3-4
  { term: 'theta alpha', occurrence: 1 },   // 跨节点 5-6
  { term: 'nu xi', occurrence: 1 },         // 跨节点 9-10
  { term: 'omicron pi', occurrence: 1 },    // 跨节点 10-11
  { term: 'sigma tau', occurrence: 1 },     // 跨节点 12-13
  { term: 'upsilon alpha', occurrence: 1 }, // 跨节点 13-14
  { term: 'phi chi', occurrence: 1 },       // 跨节点 14-15
];

/** 追加 13 条，凑成 45 条批注 */
export const EXTRA_13 = [
  { term: 'omega', occurrence: 1 },
  { term: 'omega alpha', occurrence: 1 },     // 跨节点 15-16
  { term: 'z', occurrence: 1 },
  { term: ' ', occurrence: 5 },               // 空白字符的指定次数
  { term: 'alpha iota', occurrence: 1 },      // 跨节点 6-7
  { term: 'lambda alpha', occurrence: 1 },    // 跨节点 8-9
  { term: 'psi omega alpha', occurrence: 1 }, // 跨节点 15-16
  { term: 'theta', occurrence: 1 },
  { term: 'pi', occurrence: 1 },
  { term: 'be', occurrence: 1 },
  { term: 'lta', occurrence: 1 },
  { term: 'alpha mu', occurrence: 1 },        // 单节点内（节点 9）
  { term: 'epsilon zeta', occurrence: 1 },    // 跨节点 3-4
];

/**
 * 空节点插入位置（相对原始下标，依次插入）。
 * 覆盖：文档开头、被检索词跨越的边界内部、中部、以及结尾处两个相邻空节点。
 */
export const INSERT_POSITIONS = [0, 1, 4, 8, 12, 16, 17, 17];

/** 返回插入空节点后的节点数组（纯函数，便于测试侧独立核对） */
export function withEmptyNodes(segments = SEGMENTS) {
  const out = segments.slice();
  let inserted = 0;
  for (const pos of INSERT_POSITIONS) {
    out.splice(pos + inserted, 0, '');
    inserted++;
  }
  return out;
}
