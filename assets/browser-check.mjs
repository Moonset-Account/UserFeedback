/*
 * browser-check.mjs —— 真实浏览器端到端自检（真实 localStorage + 真实 StorageEvent + 真实 DOM 交互）
 *
 * 在同一个源下并排加载主校样页与副页两个 iframe：
 *  - 通过主校样页的真实输入框、真实按钮驱动编辑与确认
 *  - 在父窗口监听真实的 storage 事件，统计副页实际收到的值事件
 *  - 从副页真实渲染出的表格里读取每轮确认后的 A/B 最终值
 *
 * 结果直接渲染到页面，并写到 window.__checkResult 供人工或脚本查看。
 */

import { CONFIRM_KEY, MARKER_A_KEY, MARKER_B_KEY } from '../assets/core.mjs';

const frameMain = document.querySelector('#frame-main');
const frameSide = document.querySelector('#frame-side');
const out = document.querySelector('#results');
const summary = document.querySelector('#summary');

const results = [];
const events = [];

function record(name, ok, detail) {
  results.push({ name, ok, detail });
  const row = document.createElement('div');
  row.className = `row ${ok ? 'ok' : 'fail'}`;
  row.innerHTML = `<span class="mark">${ok ? '通过' : '失败'}</span><strong>${name}</strong>` +
    (detail ? `<div class="detail">${detail}</div>` : '');
  out.appendChild(row);
}

function valueEvents() {
  return events.filter((e) => e.key === MARKER_A_KEY || e.key === MARKER_B_KEY);
}
function confirmEvents() {
  return events.filter((e) => e.key === CONFIRM_KEY);
}

function waitLoad(frame) {
  return new Promise((resolve) => {
    if (frame.contentDocument?.readyState === 'complete') resolve();
    else frame.addEventListener('load', resolve, { once: true });
  });
}
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

function mainDoc() {
  return frameMain.contentDocument;
}
function sideDoc() {
  return frameSide.contentDocument;
}

async function typeInto(field, text) {
  const el = mainDoc().querySelector(`#marker-${field}`);
  el.value = text;
  el.dispatchEvent(new frameMain.contentWindow.InputEvent('input', { bubbles: true }));
  await wait(0);
}

async function click(id) {
  mainDoc().querySelector(`#${id}`).click();
  await wait(0);
}

/** 读取副页表格：返回 [{round, a, b, valueEvents}]，缺席记作 null。 */
function readSideRounds() {
  const rows = [...sideDoc().querySelectorAll('#round-list table tbody tr')];
  return rows.map((tr) => {
    const cells = [...tr.querySelectorAll('td')].map((td) => td.textContent.trim());
    const parse = (text) => (text.includes('缺席') ? null : text);
    return {
      round: Number(cells[0].replace(/[^0-9]/g, '')),
      a: parse(cells[1]),
      b: parse(cells[2]),
      valueEvents: Number(cells[3]),
    };
  });
}

function assertRounds(actual, expected) {
  const norm = (list) => list.map((r) => ({ round: r.round, a: r.a, b: r.b }));
  return JSON.stringify(norm(actual)) === JSON.stringify(expected);
}

async function run() {
  // ---- 准备：清空本机存储，载入两个真实页面 ----
  window.localStorage.clear();
  events.length = 0;

  // 父窗口与副页窗口都能收到 storage 事件；这里统一在父窗口统计（同源）。
  window.addEventListener('storage', (e) => {
    events.push({ key: e.key, oldValue: e.oldValue, newValue: e.newValue });
  });

  frameMain.src = '../index.html?check=1';
  await waitLoad(frameMain);
  frameSide.src = '../side.html?check=1';
  await waitLoad(frameSide);
  await wait(50);

  record('打开两页后没有产生任何存储事件', events.length === 0, `实际事件数：${events.length}`);

  // 副页初始表格为空
  const initialRows = readSideRounds();
  record('副页初始无归档轮次', initialRows.length === 0, `行数：${initialRows.length}`);

  // ---- 第 1 轮：A/B 交错改动 26 次，然后确认 ----
  const interleaved = [];
  for (let i = 1; i <= 13; i += 1) {
    interleaved.push(['a', `批注A第${i}版`]);
    interleaved.push(['b', `批注B第${i}版`]);
  }
  for (const [field, text] of interleaved) await typeInto(field, text);

  record(
    '第 1 轮编辑期间副页收不到存储事件',
    valueEvents().length === 0,
    `26 次输入后值事件数：${valueEvents().length}`,
  );

  await click('confirm');
  await wait(20);

  const after1 = readSideRounds();
  record(
    '第 1 轮：副页读到 A/B 最终值',
    assertRounds(after1, [{ round: 1, a: '批注A第13版', b: '批注B第13版' }]),
    `实际：${JSON.stringify(after1)}`,
  );

  // ---- 第 2 轮：撤掉 B ----
  const evBefore2 = valueEvents().length;
  await typeInto('b', '');
  await click('confirm');
  await wait(20);

  const after2 = readSideRounds();
  record(
    '第 2 轮：B 缺席（存储中为 null），A 保持',
    assertRounds(after2, [
      { round: 1, a: '批注A第13版', b: '批注B第13版' },
      { round: 2, a: '批注A第13版', b: null },
    ]),
    `实际：${JSON.stringify(after2)}`,
  );
  record(
    '第 2 轮只产生 1 个值变更事件',
    valueEvents().length - evBefore2 === 1,
    `实际新增：${valueEvents().length - evBefore2}`,
  );

  // ---- 第 3 轮：从空状态重新录入两项 ----
  const evBefore3 = valueEvents().length;
  await click('clear-draft');
  await typeInto('a', '复核A');
  await typeInto('b', '复核B');
  await click('confirm');
  await wait(20);

  const after3 = readSideRounds();
  record(
    '第 3 轮：从空状态重新录入两项，副页读到新值',
    assertRounds(after3, [
      { round: 1, a: '批注A第13版', b: '批注B第13版' },
      { round: 2, a: '批注A第13版', b: null },
      { round: 3, a: '复核A', b: '复核B' },
    ]),
    `实际：${JSON.stringify(after3)}`,
  );

  // ---- 总计 ----
  const totalValue = valueEvents().length;
  record(
    '三轮实际更改事件合计不超过 6 个',
    totalValue <= 6,
    `实际值事件 ${totalValue} 个（第 1 轮 2，第 2 轮 1，第 3 轮 2）`,
  );
  record(
    '确认结束标记 3 个，单独计数',
    confirmEvents().length === 3,
    `实际确认事件：${confirmEvents().length}`,
  );
  record(
    '副页三轮的“本轮值事件”分别为 2 / 1 / 2',
    after3.map((r) => r.valueEvents).join(',') === '2,1,2',
    `实际：${after3.map((r) => r.valueEvents).join(',')}`,
  );

  // ---- 边界一：没有改动直接确认，零值事件，副页仍归档 ----
  const evBefore4 = valueEvents().length;
  await click('confirm');
  await wait(20);
  const after4 = readSideRounds();
  record(
    '边界：无改动确认只写确认标记，副页仍归档正确最终值',
    after4.length === 4 &&
      assertRounds(after4.slice(3), [{ round: 4, a: '复核A', b: '复核B' }]) &&
      valueEvents().length === evBefore4,
    `值事件新增 ${valueEvents().length - evBefore4}，第 4 轮：${JSON.stringify(after4[3])}`,
  );

  // ---- 边界二：纯空白视为缺席 ----
  await typeInto('b', '   \n\t ');
  await click('confirm');
  await wait(20);
  const after5 = readSideRounds();
  record(
    '边界：纯空白输入按缺席处理（B 移除）',
    after5.length === 5 && after5[4].b === null,
    `第 5 轮：${JSON.stringify(after5[4])}`,
  );
  record(
    '边界：该轮只产生 1 个值事件',
    after5[4].valueEvents === 1,
    `本轮值事件：${after5[4].valueEvents}`,
  );

  // ---- 边界三：连续两次确认同一状态 ----
  const evBefore6 = valueEvents().length;
  await click('confirm');
  await wait(20);
  const after6 = readSideRounds();
  record(
    '边界：连续重复确认不产生值事件且每轮都归档',
    after6.length === 6 && valueEvents().length === evBefore6 && after6[5].valueEvents === 0,
    `第 6 轮值事件：${after6[5]?.valueEvents}`,
  );

  // ---- 边界四：含标记语言特殊字符与换行的内容按原样存储、按文本显示 ----
  const specialA = '<标题> & "引号" \'撇号\'';
  const specialB = '第一行\n第二行';
  await typeInto('a', specialA);
  await typeInto('b', specialB);
  await click('confirm');
  await wait(20);
  const after7 = readSideRounds();
  const round7 = after7[after7.length - 1];
  record(
    '边界：特殊字符与换行按原样归档',
    round7 && round7.round === 7 && round7.a === specialA && round7.b === specialB,
    `第 7 轮：${JSON.stringify(round7)}`,
  );
  const sideCellsHtml = sideDoc().querySelector('#round-list table tbody tr:last-child td:nth-child(2)').innerHTML;
  record(
    '边界：副页把内容当文本渲染，未注入新元素',
    !sideCellsHtml.includes('<标题>') && sideCellsHtml.includes('&lt;标题&gt;'),
    `单元格 HTML：${sideCellsHtml}`,
  );

  // ---- 边界五：重新载入副页，只同步当前值，不伪造轮次 ----
  frameSide.src = '../side.html?check=2';
  await waitLoad(frameSide);
  await wait(50);
  const reloadedRows = readSideRounds();
  record(
    '边界：副页刷新后不伪造历史轮次，但显示当前值',
    reloadedRows.length === 0,
    `刷新后表格行数：${reloadedRows.length}`,
  );

  const failed = results.filter((r) => !r.ok).length;
  summary.textContent = failed === 0
    ? `全部通过：${results.length} 项检查`
    : `${failed} 项失败 / 共 ${results.length} 项`;
  summary.className = failed === 0 ? 'summary ok' : 'summary fail';

  window.__checkResult = {
    total: results.length,
    failed,
    results: results.map((r) => ({ name: r.name, ok: r.ok, detail: r.detail })),
    valueEvents: totalValue,
    confirmEvents: confirmEvents().length,
  };
  document.body.dataset.checkDone = failed === 0 ? 'pass' : 'fail';
}

run().catch((err) => {
  record('自检脚本异常', false, String(err && err.stack ? err.stack : err));
  summary.textContent = '自检脚本异常，见下方';
  summary.className = 'summary fail';
  document.body.dataset.checkDone = 'error';
});
