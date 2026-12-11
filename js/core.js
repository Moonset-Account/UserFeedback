/*!
 * 发布能力命中窗口核验 —— 纯本地聚合核心（零依赖，UMD：浏览器全局 ReportCore / Node require）。
 *
 * 题面规则（仅使用随题合成样例）：
 *  1. 两版浏览器脚本各有三个内部动作短名 rawK / rawL / rawM；发行清单只对外公布固定能力 K / L / M。
 *  2. A 版：rawK→K、rawL→L、rawM→M（同名对应）。
 *  3. B 版：K、M 互换，即 rawK→M、rawL→L、rawM→K。
 *  4. 某个内部动作的调用数为 0（或缺席/非正整数）时，该能力不算命中窗口。
 *  5. 同一采样编号 sampleId 的多份投递副本（可能来自多个窗口）只计一次。
 *  6. 对外独立 UTF-8 JSON 只含 发布号(A/B) × 能力(K/L/M) 六个计数，预算 160 字节，
 *     且不得出现内部函数名、生成位置或脚本地址。
 */
(function (global, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports !== undefined) {
    module.exports = api;
  }
  if (global) {
    global.ReportCore = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const RELEASES = Object.freeze(['A', 'B']);
  const CAPABILITIES = Object.freeze(['K', 'L', 'M']);
  const INTERNAL_ACTIONS = Object.freeze(['rawK', 'rawL', 'rawM']);
  const PUBLIC_JSON_MAX_BYTES = 160;
  const SHAPE_LABELS = Object.freeze(['zero', 'single', 'double', 'triple']);

  /** 发布号 -> 对外能力 -> 脚本内部动作短名（B 版 K/M 互换）。 */
  const CAP_TO_ACTION = Object.freeze({
    A: Object.freeze({ K: 'rawK', L: 'rawL', M: 'rawM' }),
    B: Object.freeze({ K: 'rawM', L: 'rawL', M: 'rawK' }),
  });

  /** 内部动作 -> 对外能力 的正向映射（供审计展示）。 */
  const ACTION_TO_CAPABILITY = Object.freeze({
    A: Object.freeze({ rawK: 'K', rawL: 'L', rawM: 'M' }),
    B: Object.freeze({ rawK: 'M', rawL: 'L', rawM: 'K' }),
  });

  function isPositiveIntegerCall(value) {
    // 调用数必须是正整数；0、负数、小数、字符串、布尔、null/undefined 均视为“未执行”。
    return typeof value === 'number' && Number.isInteger(value) && value > 0;
  }

  function isPlainObject(value) {
    return value !== null && typeof value === 'object' && !Array.isArray(value);
  }

  function emptyTotals() {
    return {
      A: { K: 0, L: 0, M: 0 },
      B: { K: 0, L: 0, M: 0 },
    };
  }

  function utf8ByteLength(text) {
    return new TextEncoder().encode(text).length;
  }

  /**
   * 按采样编号去重。同一 sampleId 的所有投递副本合并为一条规范样例，首份为准；
   * 副本元数据（deliveryId / windowId / 时间）保留用于审计。
   */
  function dedupeBySample(rows) {
    if (!Array.isArray(rows)) {
      throw new TypeError('reports must be an array of delivery records');
    }
    const byId = new Map();
    const groupOrder = [];

    rows.forEach(function (row, index) {
      if (!isPlainObject(row)) {
        throw new TypeError('report #' + (index + 1) + ' is not an object');
      }
      const sampleId = row.sampleId;
      if (typeof sampleId !== 'string' || sampleId.trim().length === 0) {
        throw new TypeError('report #' + (index + 1) + ' is missing a string sampleId');
      }
      const release = row.release;
      if (!RELEASES.includes(release)) {
        throw new TypeError('report ' + sampleId + ' has unsupported release: ' + String(release));
      }
      if (!isPlainObject(row.calls)) {
        throw new TypeError('report ' + sampleId + ' is missing a calls object');
      }

      const calls = {};
      for (const action of INTERNAL_ACTIONS) {
        calls[action] = row.calls[action];
      }

      const existing = byId.get(sampleId);
      if (!existing) {
        const record = {
          sampleId: sampleId,
          release: release,
          calls: calls,
          firstIndex: index,
          firstDeliveryId: row.deliveryId != null ? String(row.deliveryId) : null,
          deliveryCount: 1,
          deliveryIds: row.deliveryId != null ? [String(row.deliveryId)] : [],
          windowIds: row.windowId != null ? [String(row.windowId)] : [],
          conflict: false,
        };
        byId.set(sampleId, record);
        groupOrder.push({ sampleId: sampleId, copies: 1 });
      } else {
        existing.deliveryCount += 1;
        if (row.deliveryId != null) {
          existing.deliveryIds.push(String(row.deliveryId));
        }
        if (row.windowId != null && !existing.windowIds.includes(String(row.windowId))) {
          existing.windowIds.push(String(row.windowId));
        }
        const payloadChanged =
          existing.release !== release ||
          INTERNAL_ACTIONS.some((action) => existing.calls[action] !== calls[action]);
        if (payloadChanged) {
          // 合成数据中重复副本内容一致；若真实数据出现同号不同载荷，保留首份并标记冲突。
          existing.conflict = true;
        }
        const group = groupOrder.find((g) => g.sampleId === sampleId);
        group.copies += 1;
      }
    });

    return {
      samples: Array.from(byId.values()),
      groups: groupOrder,
      duplicateGroups: groupOrder.filter((g) => g.copies > 1),
      duplicateCopies: rows.length - byId.size,
    };
  }

  /** 返回一条去重样例中真正执行（调用数为正整数）的对外能力列表，顺序固定 K/L/M。 */
  function executedCapabilities(calls, release) {
    const capToAction = CAP_TO_ACTION[release];
    const executed = [];
    for (const cap of CAPABILITIES) {
      if (isPositiveIntegerCall(calls[capToAction[cap]])) {
        executed.push(cap);
      }
    }
    return executed;
  }

  /**
   * 主入口：输入原始投递记录数组，输出六计数 + 完整审计信息。
   * 计数单位是“去重后的命中窗口（采样号）”，同一窗口可同时命中多个能力。
   */
  function aggregateReports(rows) {
    const dedup = dedupeBySample(rows);
    const totals = emptyTotals();
    const shapeAudit = {
      A: { samples: 0, zero: 0, single: 0, double: 0, triple: 0 },
      B: { samples: 0, zero: 0, single: 0, double: 0, triple: 0 },
    };

    const perSample = dedup.samples.map(function (sample) {
      const executed = executedCapabilities(sample.calls, sample.release);
      const hit = { K: false, L: false, M: false };
      for (const cap of executed) {
        hit[cap] = true;
        totals[sample.release][cap] += 1;
      }
      const shape = SHAPE_LABELS[executed.length];
      shapeAudit[sample.release].samples += 1;
      shapeAudit[sample.release][shape] += 1;

      return {
        sampleId: sample.sampleId,
        release: sample.release,
        rawCalls: {
          rawK: sample.calls.rawK,
          rawL: sample.calls.rawL,
          rawM: sample.calls.rawM,
        },
        executed: executed.slice(),
        hit: hit,
        shape: shape,
        deliveryCount: sample.deliveryCount,
        windowIds: sample.windowIds.slice(),
        conflict: sample.conflict,
      };
    });

    return {
      deliveryRows: rows.length,
      uniqueSamples: dedup.samples.length,
      duplicateCopies: dedup.duplicateCopies,
      duplicateGroups: dedup.duplicateGroups.map(function (g) {
        return { sampleId: g.sampleId, copies: g.copies };
      }),
      samples: dedup.samples,
      perSample: perSample,
      totals: totals,
      shapeAudit: shapeAudit,
    };
  }

  /** 生成对外独立 JSON 的确定性紧凑字符串：仅 A/B 两个发布号、K/L/M 六个叶子计数。 */
  function serializePublicJson(totals) {
    return JSON.stringify({
      A: { K: totals.A.K, L: totals.A.L, M: totals.A.M },
      B: { K: totals.B.K, L: totals.B.L, M: totals.B.M },
    });
  }

  const FORBIDDEN_LITERALS = ['rawK', 'rawL', 'rawM'];
  const FORBIDDEN_PATTERNS = [
    { label: 'URL 或脚本地址', pattern: /https?:\/\//i },
    { label: 'file 协议地址', pattern: /file:\/\//i },
    { label: '本机绝对路径（生成位置）', pattern: /(?:^|[\s"=:('])(?:\/Users\/|\/home\/|\/tmp\/|\/workspace\/|\/var\/|\/private\/)/i },
    { label: '脚本标签或 .js 引用', pattern: /<script|\.js(?:["'?\s<>]|$)/i },
  ];

  /**
   * 对外产物合规检查：160 字节预算、禁词（内部函数名/生成位置/脚本地址）、
   * 以及严格的六项 schema。返回结构化结果，供页面与测试共用。
   */
  function inspectPublicJson(text) {
    if (typeof text !== 'string') {
      throw new TypeError('public json must be a string');
    }
    const bytes = utf8ByteLength(text);
    const forbiddenHits = [];

    for (const token of FORBIDDEN_LITERALS) {
      if (text.indexOf(token) !== -1) {
        forbiddenHits.push({ kind: 'internal-action-name', value: token });
      }
    }
    for (const rule of FORBIDDEN_PATTERNS) {
      const match = text.match(rule.pattern);
      if (match) {
        forbiddenHits.push({ kind: rule.label, value: match[0] });
      }
    }

    let parsed = null;
    let parseError = null;
    let schemaOk = false;
    try {
      parsed = JSON.parse(text);
      schemaOk =
        isPlainObject(parsed) &&
        Object.keys(parsed).join(',') === 'A,B' &&
        RELEASES.every(function (release) {
          const node = parsed[release];
          return (
            isPlainObject(node) &&
            Object.keys(node).join(',') === 'K,L,M' &&
            CAPABILITIES.every(function (cap) {
              return Number.isInteger(node[cap]) && node[cap] >= 0;
            })
          );
        });
    } catch (error) {
      parseError = error.message;
    }

    const withinBudget = bytes <= PUBLIC_JSON_MAX_BYTES;
    const ok = withinBudget && forbiddenHits.length === 0 && schemaOk;

    return {
      bytes: bytes,
      maxBytes: PUBLIC_JSON_MAX_BYTES,
      withinBudget: withinBudget,
      forbiddenHits: forbiddenHits,
      parsed: parsed,
      schemaOk: schemaOk,
      parseError: parseError,
      ok: ok,
    };
  }

  /**
   * 仅用于测试/页面诊断的“当前直接汇总”错误基线，复刻题面描述的三类缺陷：
   *  - 不识别 B 版 K/M 互换，三个短名一律按 K/L/M 直映；
   *  - calls 中出现该动作槽位即计命中，调用数为 0 也计；
   *  - 不按采样号去重，每份投递副本都计。
   * 切勿用于任何对外产物。
   */
  function legacyDirectAggregate(rows) {
    if (!Array.isArray(rows)) {
      throw new TypeError('reports must be an array of delivery records');
    }
    const identity = { rawK: 'K', rawL: 'L', rawM: 'M' };
    const totals = emptyTotals();
    for (const row of rows) {
      if (!isPlainObject(row) || !isPlainObject(row.calls)) {
        continue;
      }
      const release = RELEASES.includes(row.release) ? row.release : 'A';
      for (const action of INTERNAL_ACTIONS) {
        if (Object.prototype.hasOwnProperty.call(row.calls, action)) {
          totals[release][identity[action]] += 1;
        }
      }
    }
    return totals;
  }

  /**
   * 边界差分演示（浏览器入口与共享测试用例同一份）：
   * 同属 A 版、都调用 rawK 的两条最小记录，第一条只调用单项（rawM=0），
   * 第二条调用两项（rawM=1）。未执行能力 M 的计数必须确实由 0 变为 1。
   */
  function differentialDemo() {
    const singleRows = [
      {
        deliveryId: 'EDGE-SINGLE-D',
        sampleId: 'EDGE-SINGLE',
        release: 'A',
        windowId: 'EDGE-WIN-1',
        reportedAt: '2026-12-11T00:00:00Z',
        calls: { rawK: 1, rawL: 0, rawM: 0 },
      },
    ];
    const doubleRows = [
      {
        deliveryId: 'EDGE-DOUBLE-D',
        sampleId: 'EDGE-DOUBLE',
        release: 'A',
        windowId: 'EDGE-WIN-2',
        reportedAt: '2026-12-11T00:01:00Z',
        calls: { rawK: 1, rawL: 0, rawM: 1 },
      },
    ];
    const singleTotals = aggregateReports(singleRows).totals;
    const doubleTotals = aggregateReports(doubleRows).totals;
    const before = singleTotals.A.M;
    const after = doubleTotals.A.M;
    return {
      singleRows: singleRows,
      doubleRows: doubleRows,
      singleTotals: singleTotals,
      doubleTotals: doubleTotals,
      capability: 'M',
      before: before,
      after: after,
      changed: before === 0 && after === 1,
    };
  }

  return {
    RELEASES: RELEASES,
    CAPABILITIES: CAPABILITIES,
    INTERNAL_ACTIONS: INTERNAL_ACTIONS,
    PUBLIC_JSON_MAX_BYTES: PUBLIC_JSON_MAX_BYTES,
    CAP_TO_ACTION: CAP_TO_ACTION,
    ACTION_TO_CAPABILITY: ACTION_TO_CAPABILITY,
    isPositiveIntegerCall: isPositiveIntegerCall,
    utf8ByteLength: utf8ByteLength,
    dedupeBySample: dedupeBySample,
    executedCapabilities: executedCapabilities,
    aggregateReports: aggregateReports,
    serializePublicJson: serializePublicJson,
    inspectPublicJson: inspectPublicJson,
    legacyDirectAggregate: legacyDirectAggregate,
    differentialDemo: differentialDemo,
  };
});
