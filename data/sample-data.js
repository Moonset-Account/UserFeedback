/*
 * 合成样例数据（全部为本地构造，无任何真实来源）。
 *
 * 场景设定：两个独立构建 build-a / build-b 中，同一处业务诊断的行号
 * 发生了移动；同一条消息文字与同名文件可能来自不同业务分支，必须
 * 分别计数。每条记录还携带 stack/userId/ts 等冗余字段，用于验证
 * 导出摘要的数据最小化（朴素导出会因此膨胀到数千字节）。
 *
 * 数据集：
 *   buildDataset32() —— 32 条诊断，6 个业务诊断点。
 *   buildDataset45() —— 45 条乱序重复记录，同一批诊断点。
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.SampleData = factory();
  }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  // 6 个业务诊断点。注意第 1、3 条：消息文字与文件名完全相同，
  // 但业务分支不同，必须分别计数。
  var POINTS = [
    { branch: 'payment-core', file: 'src/settle/clearing.js', message: 'clearing timeout after retry budget exhausted', count32: 7, count45: 10, lineA: 120, lineB: 387 },
    { branch: 'payment-core', file: 'src/settle/ledger.js',   message: 'ledger balance mismatch detected',                          count32: 5, count45: 7,  lineA: 88,  lineB: 91 },
    { branch: 'order-flow',   file: 'src/settle/clearing.js', message: 'clearing timeout after retry budget exhausted',             count32: 4, count45: 6,  lineA: 120, lineB: 402 },
    { branch: 'order-flow',   file: 'src/order/saga.js',      message: 'saga compensation failed for step reserve-stock',           count32: 6, count45: 8,  lineA: 210, lineB: 233 },
    { branch: 'risk-control', file: 'src/risk/score.js',      message: 'score provider returned NaN',                               count32: 6, count45: 8,  lineA: 45,  lineB: 45 },
    { branch: 'risk-control', file: 'src/risk/score.js',      message: 'score provider circuit open',                               count32: 4, count45: 6,  lineA: 45,  lineB: 47 }
  ];

  // 确定性伪随机（mulberry32），保证乱序结果可复现，非安全用途。
  function mulberry32(seed) {
    var a = seed >>> 0;
    return function () {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function shuffle(arr, seed) {
    var rand = mulberry32(seed);
    var out = arr.slice();
    for (var i = out.length - 1; i > 0; i--) {
      var j = Math.floor(rand() * (i + 1));
      var tmp = out[i]; out[i] = out[j]; out[j] = tmp;
    }
    return out;
  }

  // 冗余字段：模拟真实故障卡负载，验证导出时不被携带。
  function noiseFields(seq) {
    return {
      ts: 1780000000000 + seq * 137,
      userId: 'u-' + (100000 + seq),
      stack: 'Error: synthetic\n    at fn' + seq + ' (heavy/frames/' + seq + '.js:' + (10 + seq) + ':7)',
      device: 'synthetic-device-' + (seq % 5),
      region: 'local-test'
    };
  }

  function buildRecords(countKey, seed) {
    var records = [];
    var seq = 0;
    POINTS.forEach(function (p, pi) {
      var total = p[countKey];
      for (var k = 0; k < total; k++) {
        // 交替来自两个构建：行号移动，但业务诊断点不变。
        var build = (k % 2 === 0) ? 'a' : 'b';
        var line = (build === 'a') ? p.lineA : p.lineB;
        var rec = {
          branch: p.branch,
          file: p.file,
          message: p.message,
          build: 'build-' + build,
          line: line,
          col: 3 + ((seq + pi) % 40)
        };
        var noise = noiseFields(seq);
        for (var key in noise) rec[key] = noise[key];
        records.push(rec);
        seq++;
      }
    });
    return shuffle(records, seed);
  }

  function buildDataset32() {
    return buildRecords('count32', 20261209);
  }

  function buildDataset45() {
    return buildRecords('count45', 97531);
  }

  // 期望分组（供页面与测试共同核对，避免两边各写一份）。
  function expectedCounts(countKey) {
    return POINTS.map(function (p) {
      return [p.branch, p.file, p.message, p[countKey]];
    }).sort(function (a, b) {
      var ka = JSON.stringify(a), kb = JSON.stringify(b);
      return ka < kb ? -1 : ka > kb ? 1 : 0;
    });
  }

  return {
    POINTS: POINTS,
    buildDataset32: buildDataset32,
    buildDataset45: buildDataset45,
    expectedCounts32: function () { return expectedCounts('count32'); },
    expectedCounts45: function () { return expectedCounts('count45'); },
    shuffle: shuffle
  };
});
