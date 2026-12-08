import { Document } from './document.js';
import { batchLocate, naiveBatchLocate } from './locate.js';
import {
  SEGMENTS,
  ANNOTATIONS_32,
  EXTRA_13,
  withEmptyNodes,
} from './fixture.js';
import { runTests } from '../tests/tests.mjs';

const $ = (sel) => document.querySelector(sel);

let domTextNodes = []; // 与节点数组一一对应的 DOM Text 节点
let lastResults = null;

function currentSegments() {
  return $('#empty-nodes').checked ? withEmptyNodes() : SEGMENTS;
}
function currentAnnotations() {
  return $('input[name="count"]:checked').value === '45'
    ? ANNOTATIONS_32.concat(EXTRA_13)
    : ANNOTATIONS_32;
}

/** 把每个节点渲染成一个 <span>，空节点也保留空 Text 节点，保持下标一一对应 */
function renderDoc(segments) {
  const p = $('#doc-paragraph');
  p.textContent = '';
  domTextNodes = segments.map((text) => {
    const span = document.createElement('span');
    if (text === '') span.className = 'empty';
    const tn = document.createTextNode(text);
    span.appendChild(tn);
    p.appendChild(span);
    return tn;
  });
}

function esc(s) {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function runLocate() {
  const segments = currentSegments();
  const annotations = currentAnnotations();
  renderDoc(segments);

  const doc = new Document(segments);
  const results = batchLocate(doc, annotations);
  lastResults = results;

  const naiveDoc = new Document(segments);
  naiveBatchLocate(naiveDoc, annotations);

  const budget = 3 * doc.nodeCount;
  const ok = doc.visits <= budget;
  $('#stats').innerHTML =
    `<span class="stat">节点总数 <b>${doc.nodeCount}</b></span>` +
    `<span class="stat">访问预算（3×节点数） <b>${budget}</b></span>` +
    `<span class="stat">高效实现访问 <b class="${ok ? 'ok' : 'bad'}">${doc.visits}</b></span>` +
    `<span class="stat">朴素实现访问 <b class="bad">${naiveDoc.visits}</b>` +
    `（超预算 ${naiveDoc.visits - budget} 次）</span>`;

  const rows = results.map((r, i) => {
    if (!r.found) {
      return `<tr data-i="${i}"><td>${i + 1}</td><td class="mono">${esc(r.annotation.term)}</td>` +
        `<td>${r.annotation.occurrence}</td><td class="bad">未命中（${r.reason}）</td>` +
        '<td>-</td><td>-</td><td>-</td></tr>';
    }
    return `<tr data-i="${i}"><td>${i + 1}</td><td class="mono">${esc(r.annotation.term)}</td>` +
      `<td>${r.annotation.occurrence}</td><td class="ok">命中</td>` +
      `<td class="mono">节点${r.start.node} : ${r.start.offset}</td>` +
      `<td class="mono">节点${r.end.node} : ${r.end.offset}</td>` +
      `<td class="mono">${esc(r.text)}</td></tr>`;
  }).join('');

  $('#result-table').innerHTML =
    '<table><thead><tr><th>#</th><th>检索词</th><th>第几次</th><th>结果</th>' +
    '<th>起点（节点:偏移）</th><th>终点（节点:偏移）</th><th>复制出的原文</th></tr></thead>' +
    `<tbody>${rows}</tbody></table>`;
  $('#result-view').hidden = false;

  $('#result-table').querySelectorAll('tr[data-i]').forEach((tr) => {
    tr.addEventListener('click', () => selectResult(Number(tr.dataset.i)));
  });
}

/** 用真实 DOM Range 设置选区，并核对 range.toString() 与检索词一致 */
function selectResult(i) {
  const r = lastResults[i];
  if (!r || !r.found) return;
  const range = document.createRange();
  range.setStart(domTextNodes[r.start.node], r.start.offset);
  range.setEnd(domTextNodes[r.end.node], r.end.offset);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
  const copied = range.toString();
  const ok = copied === r.annotation.term;
  $('#hint').textContent =
    `批注#${i + 1} 选区复制文本 ${ok ? '✓' : '✗'}：「${copied}」` +
    `（起点 节点${r.start.node}:${r.start.offset}，终点 节点${r.end.node}:${r.end.offset}）`;
}

function runAllTests() {
  const results = runTests();

  // 浏览器专属测试：用真实 DOM Range 核对每条选区复制出的原文
  for (const useEmpty of [false, true]) {
    for (const use45 of [false, true]) {
      const segments = useEmpty ? withEmptyNodes() : SEGMENTS;
      const annotations = use45 ? ANNOTATIONS_32.concat(EXTRA_13) : ANNOTATIONS_32;
      const label = `DOM Range 核对（${annotations.length}条${useEmpty ? '＋空节点' : ''}）`;
      try {
        renderDoc(segments);
        const doc = new Document(segments);
        const rs = batchLocate(doc, annotations);
        for (const r of rs) {
          if (!r.found) throw new Error(`「${r.annotation.term}」未命中`);
          const range = document.createRange();
          range.setStart(domTextNodes[r.start.node], r.start.offset);
          range.setEnd(domTextNodes[r.end.node], r.end.offset);
          if (range.toString() !== r.annotation.term) {
            throw new Error(`「${r.annotation.term}」Range 复制文本为「${range.toString()}」`);
          }
        }
        results.push({ name: label, pass: true });
      } catch (e) {
        results.push({ name: label, pass: false, error: e.message });
      }
    }
  }

  const failed = results.filter((r) => !r.pass).length;
  const rows = results.map((r) =>
    `<tr><td class="${r.pass ? 'ok' : 'bad'}">${r.pass ? 'PASS' : 'FAIL'}</td>` +
    `<td>${esc(r.name)}</td><td class="mono">${r.pass ? '' : esc(r.error || '')}</td></tr>`
  ).join('');
  $('#test-table').innerHTML =
    `<p>${results.length - failed}/${results.length} 通过</p>` +
    '<table><thead><tr><th>结果</th><th>用例</th><th>错误</th></tr></thead>' +
    `<tbody>${rows}</tbody></table>`;
  $('#test-view').hidden = false;
  runLocate(); // 测试过程中重绘过正文，恢复与结果表一致的展示
}

$('#run-locate').addEventListener('click', runLocate);
$('#run-tests').addEventListener('click', runAllTests);
$('#empty-nodes').addEventListener('change', runLocate);
document.querySelectorAll('input[name="count"]').forEach((el) =>
  el.addEventListener('change', runLocate)
);

// 初始渲染
renderDoc(SEGMENTS);
runLocate();
