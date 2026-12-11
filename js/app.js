/*!
 * 浏览器入口脚本：加载合成报告 -> ReportCore 聚合 -> 渲染核验面板 -> 本地生成/下载公开 JSON。
 * 全部 DOM 文本通过 textContent / createElement 写入，不使用 innerHTML 拼接数据。
 */
(function () {
  'use strict';

  const Core = window.ReportCore;
  if (!Core) {
    document.getElementById('banner').className = 'banner error';
    document.getElementById('banner').textContent = '核心模块 js/core.js 未能加载，请通过本地静态服务器打开 index.html。';
    return;
  }

  const state = { result: null, json: null, inspection: null, rows: null };

  function $(id) {
    return document.getElementById(id);
  }

  function el(tag, options, children) {
    const node = document.createElement(tag);
    if (options) {
      Object.keys(options).forEach(function (key) {
        if (key === 'class') node.className = options[key];
        else if (key === 'text') node.textContent = options[key];
        else if (key === 'style') node.setAttribute('style', options[key]);
        else if (key.startsWith('data-')) node.setAttribute(key, options[key]);
        else node[key] = options[key];
      });
    }
    (Array.isArray(children) ? children : children ? [children] : []).forEach(function (child) {
      node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
    });
    return node;
  }

  function showError(message) {
    const banner = $('banner');
    banner.className = 'banner error';
    banner.textContent = message;
  }

  function renderScale(result) {
    $('stat-rows').textContent = String(result.deliveryRows);
    $('stat-unique').textContent = String(result.uniqueSamples);
    $('stat-dup').textContent = String(result.duplicateCopies);
    $('stat-groups').textContent = String(result.duplicateGroups.length);

    const box = $('dup-groups');
    box.textContent = '';
    result.duplicateGroups.forEach(function (g) {
      box.appendChild(el('span', { class: 'dupgroup', text: g.sampleId + ' ×' + g.copies }));
    });
  }

  function renderCards(totals) {
    Core.RELEASES.forEach(function (release) {
      Core.CAPABILITIES.forEach(function (cap) {
        const node = $('count-' + release + '-' + cap);
        const value = totals[release][cap];
        node.textContent = String(value);
        node.setAttribute('data-hit-windows', String(value));
        const card = node.closest('.cap-card');
        if (card) card.setAttribute('data-hit-windows', String(value));
      });
    });
  }

  function renderShapeTable(audit) {
    const tbody = $('shape-table').querySelector('tbody');
    tbody.textContent = '';
    Core.RELEASES.forEach(function (release) {
      const s = audit[release];
      const tr = el('tr');
      tr.appendChild(el('td', null, el('span', { class: 'tag release-' + release, text: release + ' 版' })));
      tr.appendChild(el('td', { class: 'num', text: String(s.samples) }));
      tr.appendChild(el('td', { class: 'num', text: String(s.zero) }));
      tr.appendChild(el('td', { class: 'num', text: String(s.single) }));
      tr.appendChild(el('td', { class: 'num', text: String(s.double) }));
      tr.appendChild(el('td', { class: 'num', text: String(s.triple) }));
      tbody.appendChild(tr);
    });
  }

  function renderCompliance(json, inspection) {
    $('json-preview').textContent = json;
    const meter = $('budget-meter');
    const fill = $('budget-fill');
    const text = $('budget-text');
    const ratio = Math.min(1, inspection.bytes / inspection.maxBytes);
    fill.style.width = (ratio * 100).toFixed(1) + '%';
    text.textContent = inspection.bytes + ' / ' + inspection.maxBytes + ' UTF-8 字节（占预算 ' + (ratio * 100).toFixed(0) + '%）';
    meter.classList.toggle('over', !inspection.withinBudget);

    const checks = [
      {
        pass: inspection.withinBudget,
        title: '字节预算：' + inspection.bytes + ' ≤ ' + inspection.maxBytes,
        detail: '按 UTF-8 编码逐字节计算，下载文件与预览内容完全一致。',
      },
      {
        pass: !inspection.forbiddenHits.some(function (h) { return h.kind === 'internal-action-name'; }),
        title: '无内部函数名 rawK / rawL / rawM',
        detail: '对外文件只使用发行清单公布的 K、L、M。',
      },
      {
        pass: !inspection.forbiddenHits.some(function (h) { return /URL|脚本地址|脚本标签/.test(h.kind); }),
        title: '无 URL、脚本地址或 <script> 引用',
        detail: '独立 JSON 不含任何网络地址或脚本路径。',
      },
      {
        pass: !inspection.forbiddenHits.some(function (h) { return /生成位置|绝对路径/.test(h.kind); }),
        title: '无生成位置或本机绝对路径',
        detail: '不含 workspace、/Users 等路径信息。',
      },
      {
        pass: inspection.schemaOk,
        title: 'Schema 严格为 A/B × K/L/M 六个非负整数',
        detail: inspection.parseError ? 'JSON 解析错误：' + inspection.parseError : '六个叶子均可按 发布号.能力 独立读取，无多余字段。',
      },
    ];

    const list = $('compliance-checks');
    list.textContent = '';
    checks.forEach(function (check) {
      const li = el('li');
      li.appendChild(el('span', { class: 'badge ' + (check.pass ? 'pass' : 'fail'), text: check.pass ? '✓' : '✕' }));
      const body = el('div');
      body.appendChild(el('div', { text: check.title }));
      body.appendChild(el('div', { class: 'detail', text: check.detail }));
      li.appendChild(body);
      list.appendChild(li);
    });
  }

  function renderDifferential() {
    const demo = Core.differentialDemo();
    const grid = $('diff-grid');
    grid.textContent = '';

    function card(title, rows, totals, note) {
      const node = el('div', { class: 'diff-card' });
      node.appendChild(el('h4', { text: title }));
      node.appendChild(el('div', { class: 'mini-json', text: JSON.stringify(rows[0].calls) }));
      const t = totals.A;
      node.appendChild(el('p', { style: 'margin:10px 0 0;font-size:13px;color:var(--muted)', text: note }));
      node.appendChild(el('div', { class: 'mini-json', style: 'margin-top:8px', text: 'A = {K:' + t.K + ', L:' + t.L + ', M:' + t.M + '}' }));
      return node;
    }

    grid.appendChild(card(
      '记录一：浏览器只调用单项（rawK=1，rawL=0，rawM=0）',
      demo.singleRows,
      demo.singleTotals,
      '未执行能力 M 的计数：' + demo.before + '（零调用不计命中）'
    ));
    grid.appendChild(card(
      '记录二：同一窗口调用两项（rawK=1，rawM=1）',
      demo.doubleRows,
      demo.doubleTotals,
      '新增正整数调用后，能力 M 的计数：' + demo.after
    ));

    const verdict = el('div', { class: 'diff-result' });
    verdict.appendChild(document.createTextNode('未执行能力 ' + demo.capability + ' 的计数变化：'));
    verdict.appendChild(el('span', { class: 'delta', text: ' ' + demo.before + ' → ' + demo.after }));
    verdict.appendChild(el('div', {
      class: 'diff-verdict',
      text: demo.changed
        ? '核验通过：计数确实改变（增量 +1），证明零调用项不会被当作命中，且聚合随真实执行变化。'
        : '核验失败：计数未按执行情况改变。',
    }));
    const wrap = el('div', { style: 'grid-column:1 / -1;' });
    wrap.appendChild(verdict);
    grid.appendChild(wrap);
  }

  function renderBaseline(result) {
    const tbody = $('baseline-body');
    tbody.textContent = '';

    const correct = result.totals;
    const legacy = Core.legacyDirectAggregate(state.rows);

    function countRow(label, totals, cls, issue) {
      const tr = el('tr');
      tr.appendChild(el('td', { class: 'mono', text: label }));
      Core.RELEASES.forEach(function (r) {
        Core.CAPABILITIES.forEach(function (c) {
          tr.appendChild(el('td', { class: 'num ' + cls, text: String(totals[r][c]) }));
        });
      });
      tr.appendChild(el('td', { text: issue }));
      return tr;
    }

    tbody.appendChild(countRow(
      '正确口径（去重 + 正调用 + B 互换）',
      correct, 'good-num',
      '37 份副本 → 28 个采样号；零调用排除；B 版 K/M 互换。'
    ));
    tbody.appendChild(countRow(
      '当前直接汇总（错误基线）',
      legacy, 'bad-num',
      '零调用槽位照计（111 个槽位）、9 份重复副本重复计数、B 版未换归属 → A 每格 19、B 每格 18。'
    ));
  }

  function shapeTag(shape) {
    const labelMap = { zero: '全零', single: '单项', double: '两项', triple: '三项' };
    return el('span', { class: 'tag shape-' + shape, text: labelMap[shape] });
  }

  function renderAuditTable(perSample) {
    const tbody = $('audit-table').querySelector('tbody');
    tbody.textContent = '';
    perSample.forEach(function (item) {
      const tr = el('tr');
      tr.appendChild(el('td', { class: 'mono', text: item.sampleId }));
      tr.appendChild(el('td', null, el('span', { class: 'tag release-' + item.release, text: item.release + ' 版' })));

      ['rawK', 'rawL', 'rawM'].forEach(function (action) {
        const value = item.rawCalls[action];
        const td = el('td', { class: 'num ' + (Core.isPositiveIntegerCall(value) ? 'pos-cell' : 'zero-cell'), text: String(value) });
        tr.appendChild(td);
      });

      const capsTd = el('td');
      if (item.executed.length === 0) {
        capsTd.textContent = '—（无命中）';
        capsTd.style.color = 'var(--muted)';
      } else {
        item.executed.forEach(function (cap, i) {
          if (i > 0) capsTd.appendChild(document.createTextNode(' '));
          capsTd.appendChild(el('span', { class: 'tag ' + cap, text: cap }));
        });
      }
      tr.appendChild(capsTd);
      tr.appendChild(el('td', null, shapeTag(item.shape)));
      tr.appendChild(el('td', { class: 'num', text: String(item.deliveryCount) }));
      tr.appendChild(el('td', { class: 'mono', text: item.windowIds.join(', ') }));
      tbody.appendChild(tr);
    });
  }

  function setupDownloads() {
    $('btn-download').addEventListener('click', function () {
      const blob = new Blob([state.json], { type: 'application/json;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = 'hit-windows.json';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
      $('download-note').textContent = '已在本地生成下载：hit-windows.json（' + state.inspection.bytes + ' 字节，UTF-8，无任何网络发送）。';
    });

    $('btn-copy').addEventListener('click', async function () {
      const note = $('download-note');
      try {
        if (navigator.clipboard && window.isSecureContext) {
          await navigator.clipboard.writeText(state.json);
        } else {
          const ta = document.createElement('textarea');
          ta.value = state.json;
          ta.style.position = 'fixed';
          ta.style.opacity = '0';
          document.body.appendChild(ta);
          ta.select();
          document.execCommand('copy');
          ta.remove();
        }
        note.textContent = 'JSON 已复制到剪贴板（' + state.inspection.bytes + ' 字节）。';
      } catch (error) {
        note.textContent = '复制失败，请直接选择预览文本复制，或使用下载按钮。';
      }
    });
  }

  async function loadData() {
    const response = await fetch('data/reports.json', { cache: 'no-store' });
    if (!response.ok) {
      throw new Error('HTTP ' + response.status + ' ' + response.statusText);
    }
    const rows = await response.json();
    if (!Array.isArray(rows)) throw new Error('data/reports.json 不是数组');
    return rows;
  }

  async function init() {
    setupDownloads();
    let rows;
    try {
      rows = await loadData();
    } catch (error) {
      const isFile = window.location.protocol === 'file:';
      showError(
        '无法加载 data/reports.json：' + error.message +
        (isFile
          ? '。当前是 file:// 直接打开，请在 workspace 目录运行 python3 scripts/serve.py，再访问 http://127.0.0.1:8123/index.html'
          : '。请确认静态服务器根目录为 workspace，且 data/reports.json 存在。')
      );
      return;
    }

    try {
      state.rows = rows;
      state.result = Core.aggregateReports(rows);
      state.json = Core.serializePublicJson(state.result.totals);
      state.inspection = Core.inspectPublicJson(state.json);

      renderScale(state.result);
      renderCards(state.result.totals);
      renderShapeTable(state.result.shapeAudit);
      renderCompliance(state.json, state.inspection);
      renderDifferential();
      renderBaseline(state.result);
      renderAuditTable(state.result.perSample);

      window.VerificationApp = {
        Core: Core,
        rows: rows,
        result: state.result,
        publicJson: state.json,
        inspection: state.inspection,
      };

      if (!state.inspection.ok) {
        showError('公开 JSON 合规检查未通过，请查看第 ③ 区清单与 test/run-tests.cjs 输出。');
      }
    } catch (error) {
      showError('聚合失败：' + (error && error.message ? error.message : String(error)));
      throw error;
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
