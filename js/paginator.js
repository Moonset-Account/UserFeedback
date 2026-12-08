/**
 * paginator.js —— 纯逻辑分页器（不接触 DOM，高度由外部实际排版测量后传入）。
 *
 * 输入：
 *   blocks: [{ id, groupId, type: 'heading'|'body', height, keepWithNext }]
 *     - keepWithNext 仅出现在组标题上，表示标题至少要和下一条正文同页。
 *   pageHeights: 每页可用高度数组，长度需足够；各页高度允许互不相同。
 *   gap: 同一页内相邻块之间的垂直间距（常量，计入占位）。
 *
 * 规则：
 *   1. 块不可拆分；一页放不下整块时整块移到下一页。
 *   2. 标题（keepWithNext）必须与紧随其后的正文块落入同一页，
 *      两者作为一个不可分页单元一起换页。
 *   3. 页序严格按块顺序；块高度、每页可用高度均按给定值精确比较。
 *
 * 返回：{ pages: [{ index, availableHeight, blocks: block[] }], overflow: [...] }
 * overflow 记录高度超过所在页可用高度的块（题目输入下应为空，仅作边界暴露）。
 */
export const BLOCK_GAP = 12;

export function paginate(blocks, pageHeights, gap = BLOCK_GAP) {
  if (!Array.isArray(blocks)) throw new TypeError('blocks 必须是数组');
  if (!Array.isArray(pageHeights) || pageHeights.length === 0) {
    throw new TypeError('pageHeights 必须是非空数组');
  }
  if (gap < 0) throw new RangeError('gap 不能为负');

  const pages = [];
  const overflow = [];
  let cursor = 0;
  let pageIndex = 0;

  const ensurePage = () => {
    if (pageIndex >= pageHeights.length) {
      throw new RangeError('pageHeights 数量不足，无法容纳全部内容');
    }
    const page = { index: pageIndex, availableHeight: pageHeights[pageIndex], blocks: [] };
    pages.push(page);
    return page;
  };

  const cost = (unit) => unit.reduce((sum, b, i) => sum + b.height + (i > 0 ? gap : 0), 0);

  while (cursor < blocks.length) {
    // 组成不可分页单元：标题 + 紧随其后的正文（若有）。
    const unit = [blocks[cursor]];
    if (blocks[cursor].keepWithNext && cursor + 1 < blocks.length) {
      unit.push(blocks[cursor + 1]);
    }
    const unitCost = cost(unit);

    let page = pages[pageIndex] || ensurePage();

    const fits = () => {
      const addedGap = page.blocks.length > 0 ? gap : 0;
      return page.availableHeight - usedHeight(page, gap) >= addedGap + unitCost;
    };

    if (!fits()) {
      // 当前页放不下：整体换页（即使当前页为空也不拆分单元）。
      pageIndex += 1;
      page = ensurePage();
      if (!fits()) {
        // 空页仍放不下：块不可拆分，记录溢出并独占该页。
        unit.forEach((b) => overflow.push({ blockId: b.id, pageIndex, required: unitCost, available: page.availableHeight }));
      }
    }

    unit.forEach((b) => page.blocks.push(b));
    cursor += unit.length;
  }

  return { pages, overflow };
}

function usedHeight(page, gap) {
  if (page.blocks.length === 0) return 0;
  return page.blocks.reduce((sum, b) => sum + b.height, 0) + gap * (page.blocks.length - 1);
}

/** 校验分页结果的不变量，供测试与 UI 自检复用。 */
export function assertInvariants(result, sourceBlocks, pageHeights, gap = BLOCK_GAP) {
  const errors = [];
  const seen = [];
  result.pages.forEach((p) => p.blocks.forEach((b) => seen.push(b.id)));

  // 1. 页序与归属：每个块按原顺序出现且仅出现一次。
  if (seen.length !== sourceBlocks.length) errors.push(`块数量不一致: ${seen.length}/${sourceBlocks.length}`);
  sourceBlocks.forEach((b, i) => {
    if (seen[i] !== b.id) errors.push(`第 ${i} 块页序/归属错误: 期望 ${b.id}，实际 ${seen[i]}`);
  });

  // 2. 标题必须与下一条正文同页。
  sourceBlocks.forEach((b, i) => {
    if (b.keepWithNext && i + 1 < sourceBlocks.length) {
      const hp = result.pages.findIndex((p) => p.blocks.some((x) => x.id === b.id));
      const bp = result.pages.findIndex((p) => p.blocks.some((x) => x.id === sourceBlocks[i + 1].id));
      if (hp !== bp) errors.push(`标题 ${b.id} 与后续正文 ${sourceBlocks[i + 1].id} 不在同一页`);
    }
  });

  // 3. 每页实际占用不超过该页可用高度（溢出块除外）。
  result.pages.forEach((p) => {
    const used = usedHeight(p, gap);
    if (used > p.availableHeight + 0.001) {
      const isOverflowPage = result.overflow.some((o) => o.pageIndex === p.index);
      if (!isOverflowPage) errors.push(`第 ${p.index} 页超用: ${used} > ${p.availableHeight}`);
    }
    if (p.availableHeight !== pageHeights[p.index]) {
      errors.push(`第 ${p.index} 页可用高度与输入不一致`);
    }
  });

  // 4. 紧凑性：除溢出页外，任意非末页换页后，下一个单元放不进上一页。
  for (let i = 0; i < result.pages.length - 1; i++) {
    const cur = result.pages[i];
    const nextFirst = result.pages[i + 1].blocks[0];
    if (result.overflow.some((o) => o.pageIndex === i || o.pageIndex === i + 1)) continue;
    const unit = [nextFirst];
    const srcIdx = sourceBlocks.findIndex((b) => b.id === nextFirst.id);
    if (nextFirst.keepWithNext && srcIdx + 1 < sourceBlocks.length) unit.push(sourceBlocks[srcIdx + 1]);
    const unitCost = cost(unit, gap);
    const addedGap = cur.blocks.length > 0 ? gap : 0;
    if (pageHeights[i] - usedHeight(cur, gap) >= addedGap + unitCost - 0.001) {
      errors.push(`第 ${i} 页换页不紧凑：下一个单元本可放入当前页`);
    }
  }

  return errors;
}

function cost(unit, gap) {
  return unit.reduce((sum, b, i) => sum + b.height + (i > 0 ? gap : 0), 0);
}
