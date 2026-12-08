/* 页面逻辑：加载合成数据集 -> 聚类 -> 渲染分组与导出摘要。 */
(function () {
  'use strict';

  var G = window.FaultGrouping;
  var D = window.SampleData;

  var DATASETS = {
    '32': { label: '32 条诊断（两个独立构建，行号已移动）', load: D.buildDataset32, expected: D.expectedCounts32 },
    '45': { label: '45 条乱序重复记录', load: D.buildDataset45, expected: D.expectedCounts45 }
  };

  var currentKey = '32';

  function el(tag, text) {
    var node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // 朴素导出（故障复现对照）：把原始记录整包导出，含 stack/userId 等冗余字段。
  function naiveExport(records) {
    return JSON.stringify(records);
  }

  function render() {
    var ds = DATASETS[currentKey];
    var records = ds.load();
    var groups = G.groupRecords(records);
    var summaryRows = G.buildSummary(records);
    var summaryJson = G.exportSummary(records);
    var summaryBytes = G.byteLength(summaryJson);
    var naiveJson = naiveExport(records);
    var naiveBytes = G.byteLength(naiveJson);

    document.getElementById('dataset-desc').textContent =
      ds.label + '：共回放 ' + records.length + ' 条记录，聚成 ' + groups.size + ' 个业务诊断点。';

    // 分组表
    var tbody = document.getElementById('groups-body');
    tbody.innerHTML = '';
    summaryRows.forEach(function (row) {
      var tr = el('tr');
      [row[0], row[1], row[2], String(row[3])].forEach(function (cell) {
        tr.appendChild(el('td', cell));
      });
      tbody.appendChild(tr);
    });

    // 导出面板
    document.getElementById('summary-json').textContent = summaryJson;
    document.getElementById('summary-size').textContent = summaryBytes + ' 字节';
    var verdict = document.getElementById('summary-verdict');
    var ok = summaryBytes <= G.SUMMARY_BYTE_LIMIT;
    verdict.textContent = ok
      ? 'PASS：≤ 1 KiB（' + G.SUMMARY_BYTE_LIMIT + ' 字节）'
      : 'FAIL：超过 1 KiB 上限';
    verdict.className = ok ? 'pass' : 'fail';
    document.getElementById('naive-size').textContent =
      '对照：朴素导出（整包原始记录）为 ' + naiveBytes + ' 字节 —— 即“分组计数正确但摘要膨胀”的故障形态。';

    // 数据最小化检查
    var leaks = ['userId', 'stack', 'device', 'region', 'ts'].filter(function (k) {
      return summaryJson.indexOf(k) !== -1;
    });
    var minim = document.getElementById('minimization');
    minim.textContent = leaks.length === 0
      ? 'PASS：摘要不含 userId / stack / device / region / ts 等原始字段。'
      : 'FAIL：摘要泄漏字段 ' + leaks.join(', ');
    minim.className = leaks.length === 0 ? 'pass' : 'fail';

    // 顺序无关性检查：换随机种子重排后导出串必须一致
    var reshuffled = D.shuffle(records, 1);
    var same = G.exportSummary(reshuffled) === summaryJson;
    var order = document.getElementById('order-check');
    order.textContent = same
      ? 'PASS：重排回放顺序后导出摘要逐字节一致（顺序无关）。'
      : 'FAIL：回放顺序影响了导出结果。';
    order.className = same ? 'pass' : 'fail';
  }

  document.getElementById('dataset-select').addEventListener('change', function (e) {
    currentKey = e.target.value;
    render();
  });

  document.getElementById('download-btn').addEventListener('click', function () {
    var records = DATASETS[currentKey].load();
    var blob = new Blob([G.exportSummary(records)], { type: 'application/json' });
    var a = el('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'cluster-summary-' + currentKey + '.json';
    a.click();
    URL.revokeObjectURL(a.href);
  });

  render();
})();
