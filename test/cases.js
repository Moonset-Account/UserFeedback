/*!
 * 共享测试用例（UMD）：Node 测试入口与浏览器测试页执行同一份断言，避免两边漂移。
 * 所有期望数值均由 data/reports.json 的 37 条合成记录逐条手工推导后固化。
 */
(function (global, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports !== undefined) {
    module.exports = api;
  }
  if (global) {
    global.ReportCases = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const EXPECTED_TOTALS = Object.freeze({
    A: Object.freeze({ K: 7, L: 6, M: 6 }),
    B: Object.freeze({ K: 5, L: 7, M: 8 }),
  });
  const EXPECTED_JSON = '{"A":{"K":7,"L":6,"M":6},"B":{"K":5,"L":7,"M":8}}';
  const EXPECTED_JSON_BYTES = 49;
  const EXPECTED_SHAPE_A = Object.freeze({ samples: 14, zero: 2, single: 6, double: 5, triple: 1 });
  const EXPECTED_SHAPE_B = Object.freeze({ samples: 14, zero: 2, single: 5, double: 6, triple: 1 });
  const EXPECTED_LEGACY = Object.freeze({
    A: Object.freeze({ K: 19, L: 19, M: 19 }),
    B: Object.freeze({ K: 18, L: 18, M: 18 }),
  });

  function deepEqual(actual, expected) {
    if (Object.is(actual, expected)) return true;
    if (typeof actual !== typeof expected) return false;
    if (actual === null || expected === null || typeof actual !== 'object') {
      return false;
    }
    if (Array.isArray(actual) || Array.isArray(expected)) {
      return Array.isArray(actual) && Array.isArray(expected) &&
        actual.length === expected.length && actual.every((v, i) => deepEqual(v, expected[i]));
    }
    const ak = Object.keys(actual);
    const ek = Object.keys(expected);
    return ak.length === ek.length && ek.every((k) => Object.prototype.hasOwnProperty.call(actual, k) && deepEqual(actual[k], expected[k]));
  }

  function formatValue(value) {
    try {
      return JSON.stringify(value);
    } catch (e) {
      return String(value);
    }
  }

  function createAssert() {
    return {
      ok(condition, message) {
        if (!condition) throw new Error(message || 'expected truthy value');
      },
      equal(actual, expected, message) {
        if (!Object.is(actual, expected)) {
          throw new Error((message || 'strict equal failed') + ' | expected=' + formatValue(expected) + ' actual=' + formatValue(actual));
        }
      },
      deepEqual(actual, expected, message) {
        if (!deepEqual(actual, expected)) {
          throw new Error((message || 'deepEqual failed') + ' | expected=' + formatValue(expected) + ' actual=' + formatValue(actual));
        }
      },
      throws(fn, message) {
        let threw = null;
        try {
          fn();
        } catch (error) {
          threw = error;
        }
        if (!threw) throw new Error(message || 'expected function to throw');
      },
    };
  }

  function seededShuffle(items, seed) {
    const out = items.slice();
    let state = seed >>> 0;
    function rand() {
      // xorshift32，仅用于测试重排顺序
      state ^= state << 13;
      state ^= state >>> 17;
      state ^= state << 5;
      return (state >>> 0) / 4294967296;
    }
    for (let i = out.length - 1; i > 0; i -= 1) {
      const j = Math.floor(rand() * (i + 1));
      const tmp = out[i];
      out[i] = out[j];
      out[j] = tmp;
    }
    return out;
  }

  const CASES = [
    {
      name: 'C01 输入规模：37 份混合报告 / 28 个采样号 / 9 份重复副本 / 8 组重传',
      run(Core, rows, A) {
        A.equal(Array.isArray(rows), true, 'fixture is an array');
        A.equal(rows.length, 37, 'delivery rows = 37');
        const result = Core.aggregateReports(rows);
        A.equal(result.deliveryRows, 37);
        A.equal(result.uniqueSamples, 28, 'unique sample ids = 28');
        A.equal(result.duplicateCopies, 9, 'suppressed duplicate copies = 9');
        A.equal(result.duplicateGroups.length, 8, 'duplicate groups = 8');
        const groupMap = {};
        for (const g of result.duplicateGroups) groupMap[g.sampleId] = g.copies;
        A.deepEqual(groupMap, { S03: 2, S05: 2, S07: 3, S12: 2, S15: 2, S19: 2, S24: 2, S28: 2 });
      },
    },
    {
      name: 'C02 主结果：按发布号 × 能力的六计数与手工推导完全一致',
      run(Core, rows, A) {
        const totals = Core.aggregateReports(rows).totals;
        A.deepEqual(totals, EXPECTED_TOTALS, 'six counts');
      },
    },
    {
      name: 'C03 六项均可独立读取（A.K=7 A.L=6 A.M=6 B.K=5 B.L=7 B.M=8）',
      run(Core, rows, A) {
        const t = Core.aggregateReports(rows).totals;
        A.equal(t.A.K, 7, 'A.K');
        A.equal(t.A.L, 6, 'A.L');
        A.equal(t.A.M, 6, 'A.M');
        A.equal(t.B.K, 5, 'B.K');
        A.equal(t.B.L, 7, 'B.L');
        A.equal(t.B.M, 8, 'B.M');
        // 序列化后仍可按路径独立读取
        const parsed = JSON.parse(Core.serializePublicJson(t));
        A.equal(parsed.A.K, 7);
        A.equal(parsed.B.M, 8);
      },
    },
    {
      name: 'C04 对外 JSON 为确定性紧凑字符串且 UTF-8 字节数为 49（≤160 预算）',
      run(Core, rows, A) {
        const json = Core.serializePublicJson(Core.aggregateReports(rows).totals);
        A.equal(json, EXPECTED_JSON, 'exact serialized bytes content');
        A.equal(Core.utf8ByteLength(json), EXPECTED_JSON_BYTES, 'utf-8 bytes = 49');
        A.ok(Core.utf8ByteLength(json) <= 160, 'within 160-byte budget');
        const again = Core.serializePublicJson(Core.aggregateReports(rows).totals);
        A.equal(again, json, 'deterministic across runs');
      },
    },
    {
      name: 'C05 合规检查器：产物通过 160 字节 / 禁词 / 六项 schema 全部检查',
      run(Core, rows, A) {
        const json = Core.serializePublicJson(Core.aggregateReports(rows).totals);
        const report = Core.inspectPublicJson(json);
        A.equal(report.ok, true, 'inspect ok');
        A.equal(report.withinBudget, true);
        A.equal(report.bytes, 49);
        A.equal(report.forbiddenHits.length, 0, 'no forbidden tokens/patterns');
        A.equal(report.schemaOk, true);
        A.deepEqual(Object.keys(report.parsed), ['A', 'B']);
        A.deepEqual(Object.keys(report.parsed.A), ['K', 'L', 'M']);
        A.deepEqual(Object.keys(report.parsed.B), ['K', 'L', 'M']);
      },
    },
    {
      name: 'C06 公开文件不含内部函数名 rawK/rawL/rawM、URL、脚本地址或生成路径',
      run(Core, rows, A) {
        const json = Core.serializePublicJson(Core.aggregateReports(rows).totals);
        for (const banned of ['rawK', 'rawL', 'rawM', 'http://', 'https://', 'file://', '/Users/', '/workspace/', '.js', '<script']) {
          A.equal(json.indexOf(banned), -1, 'artifact must not contain ' + banned);
        }
      },
    },
    {
      name: 'C07 顺序无关：确定性重排（含完全反转）37 行后六计数不变',
      run(Core, rows, A) {
        const expected = Core.serializePublicJson(Core.aggregateReports(rows).totals);
        const shuffled = seededShuffle(rows, 20261211);
        A.equal(Core.serializePublicJson(Core.aggregateReports(shuffled).totals), expected);
        const reversed = rows.slice().reverse();
        A.equal(Core.serializePublicJson(Core.aggregateReports(reversed).totals), expected);
      },
    },
    {
      name: 'C08 去重边界：同一采样号三份不同窗口副本只计一次，且命中一次',
      run(Core, _rows, A) {
        const dupRows = [
          { deliveryId: 'X1', sampleId: 'SX', release: 'A', windowId: 'W1', reportedAt: 't1', calls: { rawK: 2, rawL: 0, rawM: 0 } },
          { deliveryId: 'X2', sampleId: 'SX', release: 'A', windowId: 'W2', reportedAt: 't2', calls: { rawK: 2, rawL: 0, rawM: 0 } },
          { deliveryId: 'X3', sampleId: 'SX', release: 'A', windowId: 'W3', reportedAt: 't3', calls: { rawK: 2, rawL: 0, rawM: 0 } },
        ];
        const r = Core.aggregateReports(dupRows);
        A.equal(r.deliveryRows, 3);
        A.equal(r.uniqueSamples, 1);
        A.equal(r.duplicateCopies, 2);
        A.deepEqual(r.totals, { A: { K: 1, L: 0, M: 0 }, B: { K: 0, L: 0, M: 0 } });
      },
    },
    {
      name: 'C09 零调用边界：全零报告不产生任何命中；显式 0 与正值并存时只计正值能力',
      run(Core, _rows, A) {
        const zeroOnly = [
          { deliveryId: 'Z1', sampleId: 'Z0', release: 'A', windowId: 'W', calls: { rawK: 0, rawL: 0, rawM: 0 } },
        ];
        A.deepEqual(Core.aggregateReports(zeroOnly).totals, { A: { K: 0, L: 0, M: 0 }, B: { K: 0, L: 0, M: 0 } });
        const mixed = [
          { deliveryId: 'Z2', sampleId: 'ZM', release: 'A', windowId: 'W', calls: { rawK: 0, rawL: 1, rawM: 0 } },
        ];
        A.deepEqual(Core.aggregateReports(mixed).totals, { A: { K: 0, L: 1, M: 0 }, B: { K: 0, L: 0, M: 0 } });
      },
    },
    {
      name: 'C10 A 版映射：rawK/rawL/rawM 分别归属 K/L/M',
      run(Core, _rows, A) {
        const one = function (action) {
          const calls = { rawK: 0, rawL: 0, rawM: 0 };
          calls[action] = 1;
          return Core.aggregateReports([
            { deliveryId: 'A-' + action, sampleId: 'A-' + action, release: 'A', windowId: 'W', calls: calls },
          ]).totals.A;
        };
        A.deepEqual(one('rawK'), { K: 1, L: 0, M: 0 }, 'A rawK -> K');
        A.deepEqual(one('rawL'), { K: 0, L: 1, M: 0 }, 'A rawL -> L');
        A.deepEqual(one('rawM'), { K: 0, L: 0, M: 1 }, 'A rawM -> M');
      },
    },
    {
      name: 'C11 B 版互换：rawK→M、rawL→L、rawM→K（方向逐格验证）',
      run(Core, _rows, A) {
        const oneB = function (action) {
          const calls = { rawK: 0, rawL: 0, rawM: 0 };
          calls[action] = 1;
          return Core.aggregateReports([
            { deliveryId: 'B-' + action, sampleId: 'B-' + action, release: 'B', windowId: 'W', calls: calls },
          ]).totals.B;
        };
        A.deepEqual(oneB('rawK'), { K: 0, L: 0, M: 1 }, 'B rawK -> M');
        A.deepEqual(oneB('rawL'), { K: 0, L: 1, M: 0 }, 'B rawL -> L');
        A.deepEqual(oneB('rawM'), { K: 1, L: 0, M: 0 }, 'B rawM -> K');
      },
    },
    {
      name: 'C12 关键差分：只调用单项 vs 调用两项时，未执行能力 M 的计数确实 0→1 改变',
      run(Core, _rows, A) {
        const demo = Core.differentialDemo();
        A.equal(demo.before, 0, 'single-item record: unexecuted M count = 0');
        A.equal(demo.after, 1, 'two-item record: M now executed, count = 1');
        A.equal(demo.changed, true, 'the count must genuinely change');
        A.equal(demo.singleTotals.A.K, 1, 'already-executed K stays 1 in both');
        A.equal(demo.doubleTotals.A.K, 1);
        // 反向同样成立：新增 rawL 时 L 由 0 变 1
        const addL = Core.aggregateReports([
          { deliveryId: 'E-L', sampleId: 'E-L', release: 'A', windowId: 'W', calls: { rawK: 1, rawL: 1, rawM: 0 } },
        ]).totals.A;
        A.equal(addL.L, 1);
        A.equal(addL.M, 0);
      },
    },
    {
      name: 'C13 形态审计与手工统计一致（单项/两项/三项/全零窗口数）',
      run(Core, rows, A) {
        const audit = Core.aggregateReports(rows).shapeAudit;
        A.deepEqual(audit.A, EXPECTED_SHAPE_A, 'A shapes');
        A.deepEqual(audit.B, EXPECTED_SHAPE_B, 'B shapes');
        // 每版 样本数 = 各形态之和
        for (const release of ['A', 'B']) {
          const s = audit[release];
          A.equal(s.samples, s.zero + s.single + s.double + s.triple);
        }
      },
    },
    {
      name: 'C14 空输入边界：六计数全 0，产物仍合法且远低于预算',
      run(Core, _rows, A) {
        const result = Core.aggregateReports([]);
        A.deepEqual(result.totals, { A: { K: 0, L: 0, M: 0 }, B: { K: 0, L: 0, M: 0 } });
        const json = Core.serializePublicJson(result.totals);
        const report = Core.inspectPublicJson(json);
        A.equal(report.ok, true);
        A.equal(Core.utf8ByteLength(json), 49);
      },
    },
    {
      name: 'C15 防御性数值边界：负整数/0/小数/布尔/缺字段均不算命中，正整数才算',
      run(Core, _rows, A) {
        const weird = [
          { deliveryId: 'W1', sampleId: 'W1', release: 'A', windowId: 'w', calls: { rawK: -3, rawL: 0, rawM: 1.5 } },
          { deliveryId: 'W2', sampleId: 'W2', release: 'A', windowId: 'w', calls: { rawK: true, rawL: 2, rawM: undefined } },
          { deliveryId: 'W3', sampleId: 'W3', release: 'A', windowId: 'w', calls: { rawK: 0.0, rawL: 0, rawM: 42 } },
        ];
        const totals = Core.aggregateReports(weird).totals.A;
        // W1 全不命中；W2 仅 rawL=2 命中 L；W3 仅 rawM=42 命中 M
        A.deepEqual(totals, { K: 0, L: 1, M: 1 }, 'strict positive-integer gating');
      },
    },
    {
      name: 'C16 非法输入显式报错（非数组 / 缺采样号 / 未知发布号 / 缺 calls）',
      run(Core, _rows, A) {
        A.throws(function () { Core.aggregateReports(null); });
        A.throws(function () { Core.aggregateReports([{ release: 'A', calls: {} }]); });
        A.throws(function () { Core.aggregateReports([{ sampleId: 'X', release: 'C', calls: {} }]); });
        A.throws(function () { Core.aggregateReports([{ sampleId: 'X', release: 'A' }]); });
      },
    },
    {
      name: 'C17 错误基线对照：直接汇总得到 111 次槽位计数（A 每格19/B 每格18），与正确六值明显不同',
      run(Core, rows, A) {
        const legacy = Core.legacyDirectAggregate(rows);
        A.deepEqual(legacy, EXPECTED_LEGACY, 'naive baseline counts slots/rows, ignores swap & zeros & dupes');
        const correct = Core.aggregateReports(rows).totals;
        A.equal(JSON.stringify(legacy) !== JSON.stringify(correct), true, 'correct result differs from naive baseline');
        // 正确口径下总命中窗口-能力次数为 39（A：7+6+6=19；B：5+7+8=20），远小于基线 111
        const incidence = ['A', 'B'].reduce(function (sum, r) {
          return sum + Core.CAPABILITIES.reduce(function (s, c) { return s + correct[r][c]; }, 0);
        }, 0);
        A.equal(incidence, 39, 'correct hit incidences = A19 + B20 = 39');
      },
    },
    {
      name: 'C18 合规检查器对脏产物能报警（含内部名 / URL / 非六项 schema）',
      run(Core, _rows, A) {
        const dirty = Core.inspectPublicJson('{"A":{"rawK":1,"L":0,"M":0},"B":{"K":0,"L":0,"M":0},"src":"http://x/y.js"}');
        A.equal(dirty.ok, false);
        A.ok(dirty.forbiddenHits.length >= 2, 'flags internal name and url/script');
        A.equal(dirty.schemaOk, false);
        const overBudget = Core.inspectPublicJson('{"note":"' + 'x'.repeat(200) + '"}');
        A.equal(overBudget.withinBudget, false);
        A.equal(overBudget.ok, false);
      },
    },
    {
      name: 'C19 真实夹具端到端：序列化产物合规且六个计数均有界',
      run(Core, rows, A) {
        const result = Core.aggregateReports(rows);
        const json = Core.serializePublicJson(result.totals);
        const checked = Core.inspectPublicJson(json);
        A.equal(checked.ok, true);
        // 六个叶子都必须是非负整数且总量不超过去重窗口数
        for (const r of Core.RELEASES) {
          for (const c of Core.CAPABILITIES) {
            const v = result.totals[r][c];
            A.equal(Number.isInteger(v) && v >= 0 && v <= result.uniqueSamples, true, r + '.' + c + ' bounded');
          }
        }
      },
    },
  ];

  function runAll(Core, rows) {
    return CASES.map(function (testCase) {
      const assert = createAssert();
      try {
        testCase.run(Core, rows, assert);
        return { name: testCase.name, ok: true, error: null };
      } catch (error) {
        return { name: testCase.name, ok: false, error: error && error.message ? error.message : String(error) };
      }
    });
  }

  return {
    CASES: CASES,
    runAll: runAll,
    EXPECTED_TOTALS: EXPECTED_TOTALS,
    EXPECTED_JSON: EXPECTED_JSON,
    EXPECTED_JSON_BYTES: EXPECTED_JSON_BYTES,
    seededShuffle: seededShuffle,
  };
});
