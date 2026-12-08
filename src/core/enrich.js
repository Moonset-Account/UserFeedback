// 错误卡 → 按“卡片自身携带的发布版本”恢复原始行列的管线。
//
// 正确实现 enrichCard 只认 card.releaseId：
//   - 绝不读取任何全局“当前版本”指针；
//   - 地图经由 LocationMapCache 按 releaseId 键控，每版最多完整读取一次。
//
// 文件同时提供 LegacyCurrentVersionResolver，用于在测试与界面中复现事故旧逻辑
// （按控制台当前版本取图、且每张卡都完整重读），形成可执行的对照证明。

import { createSourceMapConsumer } from './source-map.js';

export const CARD_STATUS = Object.freeze({
  RESOLVED: 'resolved',
  UNKNOWN_RELEASE: 'unknown_release',
  INVALID_POSITION: 'invalid_position',
  UNMAPPED: 'unmapped',
  MAP_LOAD_FAILED: 'map_load_failed',
});

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** 比较解析结果与合成样例自带的 ground-truth expected。 */
export function sameOriginalLocation(actual, expected) {
  if (!actual || !expected) return false;
  return (
    actual.source === expected.source &&
    actual.line === expected.line &&
    actual.column === expected.column
  );
}

function releaseIndex(releases) {
  if (!releases) return new Map();
  if (releases instanceof Map) return releases;
  if (Array.isArray(releases)) return new Map(releases.map((r) => [r.releaseId, r]));
  // 普通对象 { v1: release }
  return new Map(Object.entries(releases));
}

/**
 * 解析单张错误卡。永不抛出“地图/版本”类业务异常（降级为结构化状态），
 * 但坐标参数本身的类型错误会被捕获为 invalid_position。
 *
 * @param {object} card 诊断卡，必须含 releaseId 与 generated.{line,column}（1-based）
 * @param {LocationMapCache} cache
 * @param {Array|Map|object} releases 发布版本登记表
 * @returns {Promise<object>} enriched card
 */
export async function enrichCard(card, cache, releases) {
  const byId = releaseIndex(releases);
  const base = {
    id: card.id,
    releaseId: card.releaseId,
    fileName: card.fileName ?? null,
    message: card.message ?? '',
    level: card.level ?? 'error',
    occurredAt: card.occurredAt ?? null,
    generated: card.generated ? { ...card.generated } : null,
    expected: card.expected ?? null,
    status: CARD_STATUS.RESOLVED,
    original: null,
    match: null,
    resolvedWithReleaseId: card.releaseId,
    error: null,
  };

  const release = byId.get(card.releaseId);
  if (!release) {
    return { ...base, status: CARD_STATUS.UNKNOWN_RELEASE, error: `未登记的发布版本: ${String(card.releaseId)}` };
  }

  const pos = card.generated;
  if (!pos || !Number.isInteger(pos.line) || !Number.isInteger(pos.column) || pos.line < 1 || pos.column < 1) {
    return { ...base, status: CARD_STATUS.INVALID_POSITION, error: 'generated.line/column 必须是 1-based 正整数' };
  }

  let consumer;
  try {
    consumer = await cache.get(release);
  } catch (err) {
    return { ...base, status: CARD_STATUS.MAP_LOAD_FAILED, error: String(err?.message ?? err) };
  }

  let hit = null;
  try {
    hit = consumer.resolve({ line: pos.line, column: pos.column });
  } catch (err) {
    return { ...base, status: CARD_STATUS.MAP_LOAD_FAILED, error: String(err?.message ?? err) };
  }

  if (!hit) {
    return { ...base, status: CARD_STATUS.UNMAPPED, error: '该生成位置在对应版本地图中没有映射段' };
  }

  return {
    ...base,
    status: CARD_STATUS.RESOLVED,
    original: hit,
    sourceLine: consumer.sourceLine ? consumer.sourceLine(hit.source, hit.line, 2) : null,
    match: card.expected ? sameOriginalLocation(hit, card.expected) : null,
  };
}

/**
 * 交错回放一批诊断。每张卡独立经历“到达延迟 → 解析”，
 * onResolved 按实际结算（抵达）顺序回调，返回数组保持输入顺序。
 *
 * @param {object[]} cards
 * @param {object} options
 * @param {(card: object, index: number) => Promise<object>} options.resolve
 * @param {(enriched: object, meta: {card: object, index: number}) => void} [options.onResolved]
 * @param {(card: object, index: number) => number} [options.arrivalDelay] 毫秒
 * @returns {Promise<object[]>} 与 cards 同序的 enriched 数组
 */
export async function replayBatch(cards, options = {}) {
  const {
    resolve,
    onResolved,
    arrivalDelay = () => 0,
  } = options;
  if (typeof resolve !== 'function') throw new TypeError('replayBatch 需要 resolve(card, index)');

  const ordered = new Array(cards.length);

  await Promise.all(
    cards.map(async (card, index) => {
      const delayMs = Number(arrivalDelay(card, index)) || 0;
      if (delayMs > 0) await sleep(delayMs);
      const enriched = await resolve(card, index);
      ordered[index] = enriched;
      if (typeof onResolved === 'function') onResolved(enriched, { card, index });
    }),
  );

  return ordered;
}

/**
 * 事故旧逻辑的忠实复现（仅用于对照测试与界面“旧逻辑对照”模式）：
 *  - 解析哪一版地图由全局 currentReleaseId 决定（迟到卡可能被挂到切换后的当前版本）；
 *  - 每张卡都调用一次 loadMap 并重新解析地图（32 张卡 → 32 次完整读取），无缓存。
 */
export class LegacyCurrentVersionResolver {
  /**
   * @param {object} options
   * @param {(release: object) => Promise<object|string>} options.loadMap
   * @param {Array|Map|object} [options.releases]
   * @param {string|null} [options.currentReleaseId]
   */
  constructor({ loadMap, releases, currentReleaseId = null } = {}) {
    if (typeof loadMap !== 'function') throw new TypeError('LegacyCurrentVersionResolver 需要 loadMap');
    this._loadMap = loadMap;
    this._releases = releaseIndex(releases);
    this.currentReleaseId = currentReleaseId;
    this.reads = 0;
    this.readLog = [];
  }

  setReleases(releases) {
    this._releases = releaseIndex(releases);
  }

  /** 模拟灰度控制台切换“当前发布版本”；旧逻辑下这会改变后续卡片的定位地图。 */
  setCurrentRelease(releaseId) {
    this.currentReleaseId = releaseId;
  }

  /** 按“当前版本”地图解析单卡，并统计完整读取次数。 */
  async resolve(card) {
    const usedReleaseId = this.currentReleaseId ?? card.releaseId;
    const release = this._releases.get(usedReleaseId);

    this.reads += 1;
    this.readLog.push({ seq: this.reads, at: Date.now(), cardId: card.id, usedReleaseId });

    if (!release) {
      return {
        id: card.id,
        releaseId: card.releaseId,
        fileName: card.fileName ?? null,
        message: card.message ?? '',
        generated: card.generated ? { ...card.generated } : null,
        expected: card.expected ?? null,
        status: CARD_STATUS.UNKNOWN_RELEASE,
        original: null,
        match: null,
        resolvedWithReleaseId: usedReleaseId,
        error: `当前版本未登记: ${String(usedReleaseId)}`,
      };
    }

    let consumer;
    try {
      const raw = await this._loadMap(release);
      consumer = createSourceMapConsumer(typeof raw === 'string' ? raw : (raw?.json ?? raw));
    } catch (err) {
      return {
        id: card.id,
        releaseId: card.releaseId,
        fileName: card.fileName ?? null,
        generated: card.generated ? { ...card.generated } : null,
        expected: card.expected ?? null,
        status: CARD_STATUS.MAP_LOAD_FAILED,
        original: null,
        match: null,
        resolvedWithReleaseId: usedReleaseId,
        error: String(err?.message ?? err),
      };
    }

    let hit = null;
    try {
      hit = consumer.resolve({ line: card.generated.line, column: card.generated.column });
    } catch (err) {
      return {
        id: card.id,
        releaseId: card.releaseId,
        generated: card.generated ? { ...card.generated } : null,
        expected: card.expected ?? null,
        status: CARD_STATUS.MAP_LOAD_FAILED,
        original: null,
        match: null,
        resolvedWithReleaseId: usedReleaseId,
        error: String(err?.message ?? err),
      };
    }

    if (!hit) {
      return {
        id: card.id,
        releaseId: card.releaseId,
        generated: card.generated ? { ...card.generated } : null,
        expected: card.expected ?? null,
        status: CARD_STATUS.UNMAPPED,
        original: null,
        match: card.expected ? false : null,
        resolvedWithReleaseId: usedReleaseId,
        error: '无映射段',
      };
    }

    return {
      id: card.id,
      releaseId: card.releaseId,
      fileName: card.fileName ?? null,
      message: card.message ?? '',
      level: card.level ?? 'error',
      occurredAt: card.occurredAt ?? null,
      generated: { ...card.generated },
      expected: card.expected ?? null,
      status: CARD_STATUS.RESOLVED,
      original: hit,
      sourceLine: consumer.sourceLine ? consumer.sourceLine(hit.source, hit.line, 2) : null,
      match: card.expected ? sameOriginalLocation(hit, card.expected) : null,
      resolvedWithReleaseId: usedReleaseId,
      error: null,
    };
  }
}

/** 统计一批 enriched 卡片的核对结果。 */
export function summarize(enrichedCards) {
  const summary = {
    total: enrichedCards.length,
    resolved: 0,
    unmatched: 0, // 有 ground truth 但定位不一致（串版/错行错列）
    matched: 0,
    unmapped: 0,
    unknownRelease: 0,
    invalidPosition: 0,
    mapLoadFailed: 0,
  };
  for (const card of enrichedCards) {
    if (card.status === CARD_STATUS.RESOLVED) summary.resolved += 1;
    if (card.status === CARD_STATUS.UNMAPPED) summary.unmapped += 1;
    if (card.status === CARD_STATUS.UNKNOWN_RELEASE) summary.unknownRelease += 1;
    if (card.status === CARD_STATUS.INVALID_POSITION) summary.invalidPosition += 1;
    if (card.status === CARD_STATUS.MAP_LOAD_FAILED) summary.mapLoadFailed += 1;
    if (card.match === true) summary.matched += 1;
    if (card.match === false) summary.unmatched += 1;
  }
  return summary;
}
