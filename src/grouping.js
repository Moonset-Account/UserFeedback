/*
 * 故障卡聚类核心逻辑（纯函数，无依赖，浏览器与 Node 均可加载）。
 *
 * 归并规则（按原始诊断点）：
 *   分组键 = 业务分支 branch + 文件 file + 消息文字 message。
 *   - 相同消息文字、同名文件但来自不同业务分支 => 分别计数（键内含 branch）。
 *   - 行号/列号不参与分组：两个独立构建中同一处业务诊断移动了行数，
 *     回放后仍聚成原来的业务点。
 *
 * 导出摘要：只包含发生过的组及计数（紧凑 JSON），不含任何原始记录字段
 * （stack、userId、ts 等在录入时即被丢弃 —— 防御性数据最小化）。
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.FaultGrouping = factory();
  }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var MAX_FIELD_LEN = 200; // 单字段防御性截断上限
  var SUMMARY_BYTE_LIMIT = 1024; // 导出摘要总量上限：1 KiB

  function sanitizeString(value) {
    if (typeof value !== 'string') {
      if (value === null || value === undefined) return '';
      value = String(value);
    }
    var trimmed = value.trim();
    if (trimmed.length > MAX_FIELD_LEN) {
      trimmed = trimmed.slice(0, MAX_FIELD_LEN);
    }
    return trimmed;
  }

  // 数据最小化：只保留定义诊断点的三个字段，其余一律丢弃。
  function sanitizeRecord(raw) {
    if (raw === null || raw === undefined || typeof raw !== 'object') {
      return { branch: '', file: '', message: '' };
    }
    return {
      branch: sanitizeString(raw.branch),
      file: sanitizeString(raw.file),
      message: sanitizeString(raw.message)
    };
  }

  // 分组键。行号/列号被有意排除。用 JSON 编码避免字段含分隔符导致键碰撞。
  function groupKey(rec) {
    return JSON.stringify([rec.branch, rec.file, rec.message]);
  }

  // 回放记录并聚类。返回 Map: key -> {branch, file, message, count}
  function groupRecords(rawRecords) {
    if (!Array.isArray(rawRecords)) {
      throw new TypeError('records must be an array');
    }
    var groups = new Map();
    for (var i = 0; i < rawRecords.length; i++) {
      var rec = sanitizeRecord(rawRecords[i]);
      var key = groupKey(rec);
      var entry = groups.get(key);
      if (entry) {
        entry.count += 1;
      } else {
        groups.set(key, {
          branch: rec.branch,
          file: rec.file,
          message: rec.message,
          count: 1
        });
      }
    }
    return groups;
  }

  // 生成摘要行 [branch, file, message, count]，排序保证与回放顺序无关。
  function buildSummary(rawRecords) {
    var groups = groupRecords(rawRecords);
    var rows = [];
    groups.forEach(function (g) {
      rows.push([g.branch, g.file, g.message, g.count]);
    });
    rows.sort(function (a, b) {
      var ka = JSON.stringify(a);
      var kb = JSON.stringify(b);
      return ka < kb ? -1 : ka > kb ? 1 : 0;
    });
    return rows;
  }

  // 导出紧凑摘要：只含发生过的组及计数。
  function exportSummary(rawRecords) {
    return JSON.stringify(buildSummary(rawRecords));
  }

  function byteLength(str) {
    if (typeof TextEncoder !== 'undefined') {
      return new TextEncoder().encode(str).length;
    }
    return unescape(encodeURIComponent(str)).length;
  }

  return {
    MAX_FIELD_LEN: MAX_FIELD_LEN,
    SUMMARY_BYTE_LIMIT: SUMMARY_BYTE_LIMIT,
    sanitizeRecord: sanitizeRecord,
    groupRecords: groupRecords,
    buildSummary: buildSummary,
    exportSummary: exportSummary,
    byteLength: byteLength
  };
});
