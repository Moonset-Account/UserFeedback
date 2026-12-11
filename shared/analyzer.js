// 纯本地模块：采样报告分析核心。
//
// 关键约束：
// 1. 公开侧只输出 10ms 繁忙格，绝不输出采样次数、源稿行、函数名等内部资料；
// 2. 报告按 reportId 幂等去重，同一批报告重放不产生第二份定位资料；
// 3. 每个版本只用自己注册的 source map 定位，关闭映射时拒绝定位，
//    绝不回退到其他版本的源稿（防止“旧版采样落到新版源稿”的串版问题）；
// 4. 所有输入做防御性校验，非法报告整体拒收且不改变已有状态。

import {
  bucketOf,
  bucketsForInterval,
  canonicalPublicBytes,
  publicExportObject,
} from './buckets.js';
import {
  locateGeneratedPoint,
  extractFunctionSymbolAt,
} from './sourcemap.js';

function isPlainObject(v) {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function assertNonEmptyString(v, field) {
  if (typeof v !== 'string' || v.trim() === '') {
    throw new Error(`${field} 必须是非空字符串`);
  }
}

/** 规范化单条点采样，返回去重用的内部记录。 */
function normalizeSample(sample) {
  if (!isPlainObject(sample)) throw new Error('采样必须是对象');
  const { timeMs, point } = sample;
  if (typeof timeMs !== 'number' || !Number.isFinite(timeMs) || timeMs < 0) {
    throw new Error(`采样 timeMs 非法: ${String(timeMs)}`);
  }
  if (!isPlainObject(point) ||
      !Number.isInteger(point.line) || point.line < 1 ||
      !Number.isInteger(point.column) || point.column < 1) {
    throw new Error('采样 point 必须含 >=1 的整数 line/column（1 基）');
  }
  return {
    timeMs,
    line: point.line,
    column: point.column,
  };
}

/** 规范化单个繁忙半开区间。 */
function normalizeInterval(interval) {
  if (!isPlainObject(interval)) throw new Error('区间必须是对象');
  const { startMs, endMs } = interval;
  // 先做一次完整校验，复用 bucketsForInterval 的边界规则。
  bucketsForInterval(startMs, endMs);
  return { startMs, endMs };
}

export class ReportAnalyzer {
  constructor() {
    /** @type {Map<string, {sourceMap: object|null, sourceText: string|null, mappingEnabled: boolean}>} */
    this.versions = new Map();
    /** 已接受报告 ID，保证重放幂等。 */
    this.batchIds = new Set();
    /** 公开侧：繁忙格集合（只存格号，不存次数）。 */
    this.busyBuckets = new Set();
    /** 内网侧：每版的规范化点采样记录。 */
    this.sampleRecords = new Map();
    /** 统计（仅内网调试用，不进入公开导出）。 */
    this.stats = { acceptedReports: 0, replayedReports: 0, rejectedReports: 0 };
  }

  /**
   * 注册一个生产版本及其内网资料。每个版本的 map/source 独立存放。
   */
  registerVersion(version, { sourceMap = null, sourceText = null, mappingEnabled = true } = {}) {
    assertNonEmptyString(version, 'version');
    if (sourceMap !== null && (!isPlainObject(sourceMap) || typeof sourceMap.mappings !== 'string')) {
      throw new Error(`版本 ${version} 的 sourceMap 非法`);
    }
    if (sourceText !== null && typeof sourceText !== 'string') {
      throw new Error(`版本 ${version} 的 sourceText 必须是字符串`);
    }
    this.versions.set(version, {
      sourceMap,
      sourceText: sourceText ?? null,
      mappingEnabled: Boolean(mappingEnabled),
    });
    this.sampleRecords.set(version, []);
  }

  setMappingEnabled(version, enabled) {
    const cfg = this.versions.get(version);
    if (!cfg) throw new Error(`未知版本: ${version}`);
    cfg.mappingEnabled = Boolean(enabled);
  }

  /**
   * 摄入一份报告。返回处理结果；重复 reportId 直接判为重放，不改状态。
   * 非法报告抛错，且在抛错前不写入任何状态（先完整校验再提交）。
   */
  ingestReport(report) {
    if (!isPlainObject(report)) {
      this.stats.rejectedReports += 1;
      throw new Error('报告必须是对象');
    }
    const { reportId, version } = report;
    assertNonEmptyString(reportId, 'reportId');
    assertNonEmptyString(version, 'version');

    if (!this.versions.has(version)) {
      this.stats.rejectedReports += 1;
      throw new Error(`未知版本 ${version}，拒绝摄入以防串版`);
    }

    if (this.batchIds.has(reportId)) {
      this.stats.replayedReports += 1;
      return { status: 'duplicate', reportId, version, changed: false };
    }

    // ---- 全部在临时结构里校验与规范化，成功后才一次性提交 ----
    // 注意：批次内的重复采样必须原样保留，因为采样次数属于内部资料；
    // 幂等仅在报告（reportId）层面生效。
    const samples = [];
    if (report.samples !== undefined) {
      if (!Array.isArray(report.samples)) throw new Error('samples 必须是数组');
      for (const raw of report.samples) {
        samples.push(normalizeSample(raw));
      }
    }

    const intervals = [];
    if (report.intervals !== undefined) {
      if (!Array.isArray(report.intervals)) throw new Error('intervals 必须是数组');
      for (const raw of report.intervals) {
        intervals.push(normalizeInterval(raw));
      }
    }

    const newBuckets = new Set();
    for (const s of samples) newBuckets.add(bucketOf(s.timeMs));
    for (const iv of intervals) {
      for (const b of bucketsForInterval(iv.startMs, iv.endMs)) newBuckets.add(b);
    }

    // ---- 提交 ----
    this.batchIds.add(reportId);
    this.stats.acceptedReports += 1;
    for (const b of newBuckets) this.busyBuckets.add(b);
    this.sampleRecords.get(version).push(...samples);

    return {
      status: 'accepted',
      reportId,
      version,
      changed: true,
      samplesKept: samples.length,
      intervalsKept: intervals.length,
      busyBucketsAdded: newBuckets.size,
    };
  }

  /** 公开导出对象（白名单字段，无任何内部资料）。 */
  publicExport() {
    return publicExportObject([...this.busyBuckets]);
  }

  /** 公开导出的规范化字节：繁忙格集合相同则字节必然相同。 */
  publicBytes() {
    return canonicalPublicBytes([...this.busyBuckets]);
  }

  /**
   * 内网定位：每个版本至多一个响应对象。
   * - mappingEnabled=false：只回禁用状态，绝不使用任何版本（含其他版本）的 map；
   * - 正常：只用本版本注册的 map 定位本版本采样，并可附内部采样计数。
   */
  internalLocations() {
    const out = {};

    for (const [version, cfg] of this.versions) {
      const records = this.sampleRecords.get(version) ?? [];

      if (!cfg.mappingEnabled) {
        out[version] = {
          version,
          status: 'mapping-disabled',
          located: [],
        };
        continue;
      }
      if (!cfg.sourceMap) {
        out[version] = {
          version,
          status: 'source-map-unavailable',
          located: [],
        };
        continue;
      }

      // 按生成坐标聚合同版采样（计数属于内网资料，只在这里出现）。
      const groups = new Map();
      for (const r of records) {
        const key = `${r.line}:${r.column}`;
        let g = groups.get(key);
        if (!g) {
          g = { generatedLine: r.line, generatedColumn: r.column, sampleCount: 0 };
          groups.set(key, g);
        }
        g.sampleCount += 1;
      }

      const located = [];
      for (const g of groups.values()) {
        // 严格只传本版本自己的 sourceMap。
        const loc = locateGeneratedPoint(cfg.sourceMap, {
          line: g.generatedLine,
          column: g.generatedColumn,
        });
        const symbolFromSource = cfg.sourceText
          ? extractFunctionSymbolAt(cfg.sourceText, loc.sourceLine)
          : null;
        located.push({
          generatedLine: g.generatedLine,
          generatedColumn: g.generatedColumn,
          source: loc.source,
          sourceLine: loc.sourceLine,
          sourceColumn: loc.sourceColumn,
          symbol: loc.symbol ?? symbolFromSource,
          sampleCount: g.sampleCount,
        });
      }

      located.sort((a, b) => a.sourceLine - b.sourceLine || a.sourceColumn - b.sourceColumn);
      out[version] = {
        version,
        status: 'located',
        located,
      };
    }

    return out;
  }
}
