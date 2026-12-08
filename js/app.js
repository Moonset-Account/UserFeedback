/* 演示页装配：默认 32x32，可切换 45x45；实时展示逻辑行数与挂载峰值。 */
(function () {
  'use strict';

  const HierTree = window.HierTree;
  let model = null;
  let tree = null;
  let peakMounted = 0;
  let observer = null;

  const els = {
    host: document.getElementById('tree-host'),
    logical: document.getElementById('stat-logical'),
    mounted: document.getElementById('stat-mounted'),
    peak: document.getElementById('stat-peak'),
    limit: document.getElementById('stat-limit'),
    selected: document.getElementById('stat-selected'),
    mode32: document.getElementById('mode-32'),
    mode45: document.getElementById('mode-45'),
    expandThree: document.getElementById('btn-expand-three'),
    expandAll: document.getElementById('btn-expand-all'),
    collapseAll: document.getElementById('btn-collapse-all'),
    log: document.getElementById('demo-log')
  };

  function logLine(text) {
    const li = document.createElement('li');
    li.textContent = text;
    els.log.prepend(li);
  }

  function startPeakObserver() {
    if (observer) {
      observer.disconnect();
    }
    peakMounted = 0;
    observer = new MutationObserver(function () {
      const count = tree.rowLayer.querySelectorAll(':scope > .vt-row').length;
      if (count > peakMounted) {
        peakMounted = count;
      }
      if (count > HierTree.MAX_MOUNTED) {
        logLine('!! 挂载行数 ' + count + ' 超过上限 ' + HierTree.MAX_MOUNTED);
      }
    });
    observer.observe(tree.rowLayer, { childList: true });
    peakMounted = tree.rowLayer.querySelectorAll(':scope > .vt-row').length;
  }

  function refreshStats() {
    const rows = model.rows;
    els.logical.textContent = String(rows.length);
    els.mounted.textContent = String(tree.mountedCount);
    els.peak.textContent = String(peakMounted);
    els.limit.textContent = String(HierTree.MAX_MOUNTED);
    const sel = model.selectedRow;
    els.selected.textContent = sel ? (sel.id + '（' + sel.name + '）') : '（无）';
  }

  function build(mode) {
    const groupCount = mode === 45 ? 45 : 32;
    const itemsPerGroup = groupCount;
    model = new HierTree.TreeModel(HierTree.buildData(groupCount, itemsPerGroup));
    tree = new HierTree.VirtualTree(els.host, model, {
      onRender: refreshStats
    });
    els.mode32.classList.toggle('active', mode === 32);
    els.mode45.classList.toggle('active', mode === 45);
    // 题面初始场景：32 组，展开 3 组 -> 32*3=96 条子项同时在数据区
    model.expand('g0');
    model.expand('g1');
    model.expand('g2');
    model.select('g0');
    tree.render();
    startPeakObserver();
    refreshStats();
    logLine('构建 ' + groupCount + ' 组 × ' + itemsPerGroup +
      ' 条；展开 g0/g1/g2，逻辑行 ' + model.rows.length +
      '（含分组头），子项 ' + (3 * itemsPerGroup) + ' 条');
  }

  els.mode32.addEventListener('click', function () {
    build(32);
  });
  els.mode45.addEventListener('click', function () {
    build(45);
  });

  els.expandThree.addEventListener('click', function () {
    model.collapseAll();
    model.expand('g0');
    model.expand('g1');
    model.expand('g2');
    tree.render();
    refreshStats();
    logLine('重置为仅展开前三组，子项 ' + (3 * model.data.itemsPerGroup) + ' 条');
  });

  els.expandAll.addEventListener('click', function () {
    model.data.groups.forEach(function (g) {
      model.expand(g.id);
    });
    tree.render();
    refreshStats();
    logLine('全部展开，逻辑行 ' + model.rows.length);
  });

  els.collapseAll.addEventListener('click', function () {
    model.collapseAll();
    tree.render();
    refreshStats();
    logLine('全部折叠，逻辑行 ' + model.rows.length);
  });

  build(32);
})();
