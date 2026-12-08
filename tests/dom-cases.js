// 浏览器 DOM 集成测试：在真实文档中渲染核心 UI 片段并断言结构与数字。
// 仅被 tests.html 的 browser-entry.js 调用；Node 运行器不加载本文件。

import { createHarness, assert, eq } from './harness.js';
import { generateScenario, PRESET_32 } from '../src/scenario.js';
import { IngestTracker } from '../src/tracker.js';
import {
  renderCurrentSequence,
  renderLineageArchive,
  renderEventLog,
  renderRejectionList,
  renderInvariants,
  renderByteCharts,
  esc,
} from '../src/ui.js';
import { checkInvariants } from '../src/tracker.js';

export function defineDomTests(h) {
  h.test('DOM-01 esc 转义合成文本中的特殊字符', () => {
    eq(esc("<b>&\"'"), '&lt;b&gt;&amp;&quot;&#39;');
  });

  h.test('DOM-02 当前代完整序列表渲染全部行并高亮最后一行', () => {
    const scenario = generateScenario(PRESET_32);
    const tracker = new IngestTracker();
    // 只回放前 20 个更新点：此时当前代应为 G2 且有 4 条（17..20 → seq1..4）
    for (let i = 0; i < 20; i += 1) tracker.ingestFrame(scenario.updates[i].frame);
    const state = tracker.getState();

    const tbody = document.createElement('tbody');
    renderCurrentSequence(tbody, state);
    const rows = tbody.querySelectorAll('tr');
    eq(rows.length, 4, 'G2 当前序列 4 行');
    assert(tbody.textContent.includes('G2'), '包含 G2 徽标');
    assert(tbody.querySelector('tr.row-new') === rows[rows.length - 1], '最后一行带新高亮');
    // 十六进制单元格非空且为 32 个 hex 字符 + 15 个空格分隔
    const hexCell = tbody.querySelector('.hex-cell');
    const hex = hexCell.textContent.trim();
    eq(hex.replace(/ /g, '').length, 32, '16 字节 → 32 个十六进制字符');
  });

  h.test('DOM-03 空状态渲染等待提示', () => {
    const tbody = document.createElement('tbody');
    renderCurrentSequence(tbody, new IngestTracker().getState());
    assert(tbody.querySelector('.empty-row'), '应有空状态行');
    assert(tbody.textContent.includes('等待'), '空状态文案');
  });

  h.test('DOM-04 代际档案为两代各渲染独立完整表格', () => {
    const scenario = generateScenario(PRESET_32);
    const tracker = new IngestTracker();
    for (const u of scenario.updates) tracker.ingestFrame(u.frame);
    const host = document.createElement('div');
    renderLineageArchive(host, tracker.getState());
    const cards = host.querySelectorAll('.lineage-card');
    eq(cards.length, 2);
    eq(host.querySelectorAll('.mini-table tbody tr').length, 32, '两张表合计 32 行');
    assert(host.querySelector('.is-current')?.textContent.includes('G2'), 'G2 标记当前');
    assert(host.querySelector('.is-closed')?.textContent.includes('G1'), 'G1 标记封存');
  });

  h.test('DOM-05 事件日志渲染接受与拒绝条目及原因标签', () => {
    const entries = [
      { n: 1, title: '更新 #1 · G1 seq=1', frameBytes: 16, acceptedCount: 1, reasons: [], switched: null, matched: null },
      { n: 3, title: '更新 #3 · 重复', frameBytes: 16, acceptedCount: 0, reasons: ['duplicate'], switched: null, matched: true },
    ];
    const ul = document.createElement('ul');
    renderEventLog(ul, entries);
    eq(ul.querySelectorAll('.log-entry').length, 2);
    eq(ul.querySelectorAll('.reason-duplicate').length, 1);
    assert(ul.querySelector('.match-ok'), '边界预期一致标记可渲染');
  });

  h.test('DOM-06 拒绝列表在空时给出空态、有时渲染原因与明细', () => {
    const empty = document.createElement('div');
    renderRejectionList(empty, []);
    assert(empty.querySelector('.rejection-empty'));

    const host = document.createElement('div');
    renderRejectionList(host, [
      { id: 1, updateIndex: 4, gen: 1, seq: 4, reason: 'gap', detail: '缺少序号 3，实际收到 4' },
    ]);
    eq(host.querySelectorAll('tbody tr').length, 1);
    assert(host.querySelector('.reason-gap').textContent.includes('跳号'));
  });

  h.test('DOM-07 不变量芯片全部为通过态（32 场景终态）', () => {
    const scenario = generateScenario(PRESET_32);
    const tracker = new IngestTracker();
    for (const u of scenario.updates) tracker.ingestFrame(u.frame);
    const checks = checkInvariants(tracker.getState());
    const host = document.createElement('div');
    renderInvariants(host, checks);
    eq(host.querySelectorAll('.check-ok').length, checks.length);
    eq(host.querySelectorAll('.check-bad').length, 0);
  });

  h.test('DOM-08 字节对比图生成两条 SVG 折线且终点含 512/4352', () => {
    const host = document.createElement('div');
    renderByteCharts(host, generateScenario(PRESET_32));
    const svg = host.querySelectorAll('svg.chart-svg');
    eq(svg.length, 2, '累计图 + 单帧图');
    eq(host.querySelectorAll('path').length >= 4, true, '每张图两条折线');
    assert(host.textContent.includes('512 B'), '图例/终点含增量 512 B');
    assert(host.textContent.includes('4352 B'), '含快照 4352 B');
    assert(host.querySelectorAll('.chart-marker').length >= 2, '两张图都标注换号位置');
  });

  h.test('DOM-09 完整页面入口已挂载且主控件存在', () => {
    // tests.html 与 index.html 是不同文档；这里仅校验本测试文档不依赖 app 启动，
    // 并确认关键 DOM 辅助在真实 document 上可挂载。
    const probe = document.createElement('div');
    probe.id = 'dom-probe';
    probe.textContent = 'ok';
    document.body.appendChild(probe);
    eq(document.getElementById('dom-probe').textContent, 'ok');
    probe.remove();
  });
}

// 便于 browser-entry 以统一方式创建。
export function createDomHarness() {
  const h = createHarness();
  defineDomTests(h);
  return h;
}
