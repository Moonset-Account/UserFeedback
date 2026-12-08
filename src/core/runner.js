/**
 * 场景回放与逐字节核验。
 *
 * runScenario 按轮次、按访问顺序逐个请求块；每个返回的字节都与该
 * (坐标, 版本) 的标准合成内容做逐字节比对，并校验自描述头与 CRC。
 * 汇总：
 *   - allByteExact：每一次显示所用字节都对应当前轮次版本；
 *   - stats.bytesFromSource：整个过程实际从图源取回的字节；
 *   - budgetBytes：不重复 (坐标,版本) 总字节（题面上限）；
 *   - withinBudget / equalBudget。
 */

import { makeTileBytes, inspectTile, bytesEqual } from './tiles.js';
import { computeBudget } from './scenarios.js';

export function verifyDisplayBytes(bytes, coord, version) {
  const inspected = inspectTile(bytes);
  const expected = makeTileBytes(coord.x, coord.y, version);
  const exact = bytesEqual(bytes, expected);
  const headerMatches =
    inspected.ok &&
    inspected.x === coord.x &&
    inspected.y === coord.y &&
    inspected.version === version;
  return {
    byteExact: exact,
    headerMatches,
    crcOk: inspected.ok,
    reasons: inspected.reasons,
  };
}

/**
 * 顺序回放整个场景。
 * @param {object} scenario 来自 scenarios.js
 * @param {import('./cache.js').VersionedTileCache} cache 实现 load() 的缓存策略
 * @param {object} [options]
 * @param {(step:object, result:object)=>void} [options.onStep] 每一步回调（UI 渲染用）
 * @param {boolean} [options.verify=true] 是否做逐字节核验
 */
export async function runScenario(scenario, cache, { onStep = null, verify = true } = {}) {
  const steps = [];
  let globalIndex = 0;
  let allByteExact = true;
  let verifyFailures = 0;

  for (let roundIndex = 0; roundIndex < scenario.rounds.length; roundIndex += 1) {
    const round = scenario.rounds[roundIndex];
    for (let stepInRound = 0; stepInRound < round.requests.length; stepInRound += 1) {
      const req = round.requests[stepInRound];
      const result = await cache.load(req.coord, req.version);

      let verification = { byteExact: true, headerMatches: true, crcOk: true, reasons: [] };
      if (verify) {
        verification = verifyDisplayBytes(result.bytes, req.coord, req.version);
        if (!verification.byteExact || !verification.headerMatches) {
          allByteExact = false;
          verifyFailures += 1;
        }
      }

      const step = {
        index: globalIndex,
        roundIndex,
        roundName: round.name,
        stepInRound,
        coord: { x: req.coord.x, y: req.coord.y },
        version: req.version,
        status: result.status,
        bytesLength: result.bytes.byteLength,
        byteExact: verification.byteExact,
        headerMatches: verification.headerMatches,
        crcOk: verification.crcOk,
        reasons: verification.reasons,
      };
      steps.push(step);
      globalIndex += 1;
      if (onStep) onStep(step, result);
    }
  }

  const budget = computeBudget(scenario);
  const fetchedBytes = cache.stats.bytesFromSource;

  return {
    scenarioId: scenario.id,
    scenarioTitle: scenario.title,
    ok: allByteExact && verifyFailures === 0,
    allByteExact,
    verifyFailures,
    steps,
    stats: { ...cache.stats },
    pairCount: budget.pairCount,
    budgetBytes: budget.byteLength,
    cachedBytes: typeof cache.cachedBytes === 'function' ? cache.cachedBytes() : null,
    fetchedBytes,
    withinBudget: fetchedBytes <= budget.byteLength,
    equalBudget: fetchedBytes === budget.byteLength,
  };
}
