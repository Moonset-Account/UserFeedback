// 工单 / 诊断批次流水线：把一组堆栈帧解析成公开错误卡，
// 并按开关决定是否收集内部详情（原稿正文读取受台账与预算约束）。

import { resolveFrame, buggyBorrowLookup } from './resolver.js';
import { buildPublicCard, buildBuggyComparison } from './card.js';
import { collectInternalDetails, evaluateLedgerConstraints } from './source-store.js';

/**
 * 运行一张工单（或一批诊断）。
 *
 * @param {Object} ticket
 * @param {string} ticket.id
 * @param {string} [ticket.title]
 * @param {Array<{id?:string, scenario?:string, generatedLine:number, generatedColumn:number, message?:string}>} ticket.frames
 * @param {Object} options
 * @param {ReturnType<import('./sourcemap.js').parseSourceMap>} options.sourceMap
 * @param {import('./source-store.js').SourceStore} [options.store]
 *        仅当 includeInternalDetails=true 时需要。
 * @param {boolean} [options.includeInternalDetails=false]
 * @param {number} [options.budgetBytes]
 * @param {Object} [options.minimizationConstraints] 传给 evaluateLedgerConstraints
 */
export async function runTicket(ticket, options) {
  const { sourceMap, store, includeInternalDetails = false, budgetBytes, minimizationConstraints } =
    options;

  if (!Array.isArray(ticket.frames) || ticket.frames.length === 0) {
    throw new Error(`工单 ${ticket.id ?? '?'} 至少需要一个堆栈帧`);
  }

  const resolvedFrames = ticket.frames.map((frame) => {
    const resolution = resolveFrame(sourceMap, frame.generatedLine, frame.generatedColumn);
    const card = buildPublicCard({ frame, resolution });
    const buggy = buggyBorrowLookup(sourceMap, frame.generatedLine, frame.generatedColumn);
    const comparison = buildBuggyComparison({ frame, buggy });
    return { frame, resolution, card, buggy, comparison };
  });

  /** @type {Awaited<ReturnType<typeof collectInternalDetails>>|null} */
  let details = null;
  let budgetError = null;

  if (includeInternalDetails) {
    if (!store) throw new Error('收集内部详情需要提供 SourceStore');
    try {
      details = await collectInternalDetails(
        resolvedFrames.map((item) => item.resolution),
        { store, budgetBytes },
      );
      // 把摘录挂到对应卡片上
      for (const item of resolvedFrames) {
        if (item.card.cardKind === 'original' && item.card.originalLocation) {
          const { source, line } = item.card.originalLocation;
          const bundle = details[source];
          if (bundle && bundle.lines.has(line)) {
            item.card.snippet = { line, text: bundle.lines.get(line) };
            item.card.sourceRead = true;
          }
        }
      }
    } catch (error) {
      if (error?.name === 'SourceBudgetExceededError') {
        budgetError = { message: error.message, usedBytes: error.usedBytes, budgetBytes: error.budgetBytes };
      } else {
        throw error;
      }
    }
  }

  const ledger = store?.ledger ?? null;
  const minimization =
    ledger && minimizationConstraints
      ? evaluateLedgerConstraints(ledger, minimizationConstraints)
      : null;

  return {
    ticket: { id: ticket.id, title: ticket.title ?? ticket.id },
    results: resolvedFrames.map(({ frame, resolution, card, comparison }) => ({
      frame,
      resolution: summarizeResolution(resolution),
      card,
      comparison,
    })),
    details,
    budgetError,
    ledger: ledger ? ledger.summary() : null,
    minimization,
  };
}

function summarizeResolution(resolution) {
  return {
    status: resolution.status,
    source: resolution.source ?? null,
    sourceLine: resolution.sourceLine ?? null,
    sourceColumn: resolution.sourceColumn ?? null,
    interval: resolution.interval,
    noOriginalReason: resolution.noOriginalReason ?? null,
  };
}

/**
 * 题面两个标准工单的定义（列号来自随题合成计划，见 fixture-plan.js）。
 * 列号一律为 SourceMap 使用的 0 基生成列；真实引擎堆栈的 1 基列由
 * parseStackFrames 换算后再进入这里。
 */
export const STANDARD_TICKETS = Object.freeze({
  /** 工单 T1：只涉及包装段 —— 任何原稿正文都不应被读取。 */
  WRAPPER_ONLY: {
    id: 'T1-wrapper-only',
    title: '工单 T1：仅包装段异常',
    frames: [
      { id: 'w-guard', scenario: 'wrap-guard', generatedLine: 1, generatedColumn: 373 },
      { id: 'w-runner', scenario: 'runner-call', generatedLine: 1, generatedColumn: 404 },
      { id: 'w-prefix', scenario: 'wrapper-prefix', generatedLine: 1, generatedColumn: 0 },
    ],
    minimizationConstraints: {
      maxTotalBytes: 0,
      mustNotRead: ['jia.js', 'yi.js'],
      expectSources: [],
    },
  },
  /**
   * 批次 T2：包装段夹在中间，但实际只涉及甲。
   * 帧序列：甲 L3 → 包装段 → 甲 L4 → 包装段（交错）。
   * 内部详情最多读取甲单元 128 字节；乙不得读取。
   */
  JIA_BRACKETED_BY_WRAPPER: {
    id: 'T2-jia-bracketed',
    title: '批次 T2：夹着包装段、实际只涉及甲',
    frames: [
      { id: 'jia-l3', scenario: 'jia-l3', generatedLine: 1, generatedColumn: 170 }, // A2[160..193) 内 throw@170 → jia.js:3
      { id: 'wrap-between-1', scenario: 'wrapper-gap', generatedLine: 1, generatedColumn: 193 }, // A3 包装闭合段起点
      { id: 'jia-l4', scenario: 'jia-l4', generatedLine: 1, generatedColumn: 272 }, // A8[263..296) 内 throw@272 → jia.js:4
      { id: 'wrap-between-2', scenario: 'wrapper-gap', generatedLine: 1, generatedColumn: 296 }, // A9 包装闭合段起点
    ],
    minimizationConstraints: {
      maxTotalBytes: 128,
      mustRead: ['jia.js'],
      mustNotRead: ['yi.js'],
      expectSources: ['jia.js'],
    },
  },
});
