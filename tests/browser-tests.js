/*
 * browser-tests.js — 真实浏览器 DOM 行为测试（零依赖）
 * 在 tests/browser-tests.html 中以 ES module 加载，结果渲染到页面并写入
 * document.title，供 headless Chrome --dump-dom 自动核验。
 *
 * 覆盖：
 *  1. 标签点击 -> 焦点落在本片段输入框（label.control 与真实 focus 事件）
 *  2. 辅助说明先后顺序
 *  3. 私有备注不出现在 DOM（含 naive 复现版）
 *  4. 32 片段控件/说明 id 全部唯一
 *  5. 45 片段分页：跨页不串焦点，非当前页不挂载
 *  6. naive 复现：原样拼接确实焦点跳错（证明修复针对真实问题）
 *  7. 性能：32/45 片段渲染耗时
 *  8. 防御性：特殊字符 id 归一化、aria-describedby 指向存在的节点
 */
import { mergeFragments, scopeId } from '../src/merger.js';
import { renderMergedPreview, renderNaiveMerge, parseFragment } from '../src/renderer.js';
import { RAW_32, RAW_45, buildRawSet } from '../src/fixtures.js';

const results = [];
function check(name, fn) {
  try {
    fn();
    results.push({ name, ok: true });
  } catch (err) {
    results.push({ name, ok: false, message: err && err.message ? err.message : String(err) });
  }
}
function assert(cond, message) {
  if (!cond) throw new Error(message);
}

/* ---------- 1. 解析层：私有备注剥离、辅助说明顺序 ---------- */
const parsed = RAW_32.map(parseFragment);
check('解析：每个片段识别出 2 个字段（q、amount）', () => {
  assert(parsed.length === 32, '应解析 32 个片段');
  parsed.forEach((p) => assert(p.fields.length === 2, `${p.id} 字段数应为 2`));
});

check('解析：私有备注仅用于计数，描述对象不含私有节点', () => {
  parsed.forEach((p) => {
    assert(p.privateNotes.length === 2, `${p.id} 应有 2 条私有备注被计数`);
    const serialized = JSON.stringify(p);
    assert(!serialized.includes('禁止公开'), `${p.id} 私有文本泄漏`);
  });
});

check('解析：辅助说明按 order 1→2 排序', () => {
  parsed.forEach((p) => {
    assert(p.helpNotes.length === 2, `${p.id} 应有两条说明`);
    assert(p.helpNotes[0].order === 1 && p.helpNotes[1].order === 2, `${p.id} 顺序错误`);
  });
});

/* ---------- 2. 32 片段安全合并渲染 ---------- */
const host32 = document.createElement('div');
document.body.appendChild(host32);
const t32Start = performance.now();
const merged32 = renderMergedPreview(host32, RAW_32);
const t32 = performance.now() - t32Start;

check('渲染：32 片段全部挂载，每个片段 2 个控件', () => {
  const sections = host32.querySelectorAll('.fragment');
  assert(sections.length === 32, `片段 section 数=${sections.length}`);
  assert(host32.querySelectorAll('input').length === 64, '应有 64 个 input');
});

check('唯一性：DOM 中所有控件 id 全局唯一', () => {
  const ids = Array.from(host32.querySelectorAll('input')).map((el) => el.id);
  assert(new Set(ids).size === ids.length && ids.length === 64, 'id 存在重复');
});

check('唯一性：所有辅助说明节点 id 全局唯一', () => {
  const ids = Array.from(host32.querySelectorAll('.help-note')).map((el) => el.id);
  assert(ids.length === 128, `说明节点数=${ids.length}`);
  assert(new Set(ids).size === ids.length, '说明 id 存在重复');
});

check('标签关联：每个 label.control 精确指向本片段的 input', () => {
  host32.querySelectorAll('.fragment').forEach((section) => {
    const labels = section.querySelectorAll('label');
    labels.forEach((label) => {
      const control = label.control;
      assert(control && section.contains(control), `${label.textContent} 的 control 不在本片段内`);
      assert(control.id === label.getAttribute('for'), 'for 与 control.id 不一致');
    });
  });
});

check('真实焦点：逐一点击 64 个标签，activeElement 必须是本片段控件', () => {
  const labels = host32.querySelectorAll('label');
  labels.forEach((label) => {
    label.click();
    const active = document.activeElement;
    assert(active === label.control, `点击「${label.textContent}」后焦点未落在对应控件`);
    assert(active.closest('.fragment') === label.closest('.fragment'), '焦点跳到了其他片段');
  });
});

check('辅助说明顺序：DOM 中 order=1 始终在 order=2 之前', () => {
  host32.querySelectorAll('.row').forEach((row) => {
    const notes = row.querySelectorAll('.help-note');
    assert(notes.length === 2, '每行应有两条说明');
    assert(notes[0].dataset.order === '1' && notes[1].dataset.order === '2', '说明先后错误');
  });
});

check('数据最小化：渲染后的 DOM 不存在任何私有备注或 data-private', () => {
  assert(host32.querySelectorAll('[data-private], .private-note').length === 0, '发现私有节点');
  assert(!host32.innerHTML.includes('禁止公开'), '私有文本出现在 innerHTML');
  assert(!host32.innerHTML.includes('data-private-regex'), '私有属性泄漏');
});

check('可访问性：aria-describedby 指向的说明节点真实存在且在同一行', () => {
  host32.querySelectorAll('input').forEach((input) => {
    const refs = input.getAttribute('aria-describedby').split(/\s+/);
    refs.forEach((ref) => {
      const target = document.getElementById(ref);
      assert(target && input.closest('.row').contains(target), `aria 引用 ${ref} 无效`);
    });
  });
});

check(`性能：32 片段（64 控件）合并+渲染耗时 ${t32.toFixed(2)} ms，小于 200 ms`, () => {
  assert(t32 < 200, `耗时 ${t32}ms 超出阈值`);
});

/* ---------- 3. 45 片段分页：跨页不串焦点 ---------- */
const host45 = document.createElement('div');
document.body.appendChild(host45);
const t45Start = performance.now();
const merged45 = renderMergedPreview(host45, RAW_45, { pageSize: 15, activePage: 0 });
const t45First = performance.now() - t45Start;

check('分页：45 片段分为 3 页，首页 15 片段 / 30 控件', () => {
  assert(merged45.pages.length === 3, `页数=${merged45.pages.length}`);
  assert(host45.querySelectorAll('.fragment').length === 15, '首页片段数错误');
  assert(host45.querySelectorAll('input').length === 30, '首页控件数错误');
});

check('跨页隔离：切换到第 2 页后，第 1 页节点完全脱离文档', () => {
  const page0FirstId = host45.querySelector('input').id;
  renderMergedPreview(host45, RAW_45, { pageSize: 15, activePage: 1 });
  assert(document.getElementById(page0FirstId) === null, '上一页节点仍在文档中');
  assert(host45.querySelectorAll('.fragment').length === 15, '第 2 页片段数错误');
});

check('跨页隔离：第 2 页标签点击只聚焦第 2 页控件，且 id 前缀为 p1-', () => {
  const firstLabel = host45.querySelector('label');
  firstLabel.click();
  const active = document.activeElement;
  assert(active === firstLabel.control, '第 2 页标签焦点错误');
  assert(active.id.startsWith('p1-'), `控件 id 未带页码前缀：${active.id}`);
});

check('跨页隔离：切到第 3 页再切回第 1 页，标签焦点依然正确（不串邻页）', () => {
  renderMergedPreview(host45, RAW_45, { pageSize: 15, activePage: 2 });
  assert(host45.querySelector('input').id.startsWith('p2-'), '第 3 页前缀错误');
  renderMergedPreview(host45, RAW_45, { pageSize: 15, activePage: 0 });
  const label = host45.querySelector('label');
  label.click();
  assert(document.activeElement === label.control, '切回第 1 页后焦点串页');
  assert(document.activeElement.id.startsWith('p0-'), '第 1 页前缀错误');
});

check('45 片段：合并结果中全部 90 个控件 id 全局唯一（跨页）', () => {
  assert(merged45.allControlIds.length === 90);
  assert(new Set(merged45.allControlIds).size === 90, '跨页 id 冲突');
  assert(new Set(merged45.allControlNames).size === 90, '跨页 name 冲突');
});

check(`性能：45 片段首页渲染 ${t45First.toFixed(2)} ms，小于 200 ms`, () => {
  assert(t45First < 200, `耗时 ${t45First}ms 超出阈值`);
});

/* ---------- 4. naive 原样拼接复现：证明问题真实存在 ---------- */
const naiveHost = document.createElement('div');
document.body.appendChild(naiveHost);
renderNaiveMerge(naiveHost, RAW_32.slice(0, 4));

check('问题复现：原样拼接产生 4 个重复 id="q"', () => {
  assert(naiveHost.querySelectorAll('input#q').length === 4, '重复 id 数量不符');
});

check('问题复现：点击第 4 份片段的标签，焦点错误跳到文档第 1 个 q', () => {
  const labels = naiveHost.querySelectorAll('label[for="q"]');
  assert(labels.length === 4, '应有 4 个 for=q 标签');
  const firstQ = naiveHost.querySelector('input#q');
  labels[3].click();
  assert(document.activeElement === firstQ, 'naive 场景未复现焦点跳错');
  const fourthSection = labels[3].closest('.vendor-fragment');
  assert(!fourthSection.contains(document.activeElement), '焦点竟然留在本片段，复现失败');
});

check('问题复现：naive 容器同样不含私有备注', () => {
  assert(naiveHost.querySelectorAll('[data-private], .private-note').length === 0, '复现页泄漏私有节点');
});

/* ---------- 5. 防御性边界 ---------- */
check('防御：scopeId 归一化引号/尖括号等特殊字符', () => {
  const id = scopeId('q" onclick="alert(1)', 'v<x>', 0);
  assert(!/["<>\\\s]/.test(id), `归一化失败：${id}`);
});

check('防御：空集合渲染不抛错并给出提示', () => {
  const emptyHost = document.createElement('div');
  document.body.appendChild(emptyHost);
  const merged = renderMergedPreview(emptyHost, []);
  assert(merged.totalFragments === 0, '空集合计数错误');
  assert(emptyHost.textContent.includes('没有可渲染的片段'), '空态提示缺失');
});

check('防御：合并核心对缺少 id 的字段直接抛错而非静默吞掉', () => {
  let threw = false;
  try {
    mergeFragments([
      { id: 'v', fields: [{ name: 'q', type: 'text', label: 'x' }], helpNotes: [], privateNotes: [] }
    ]);
  } catch (_) {
    threw = true;
  }
  assert(threw, '缺 id 字段未被拒绝');
});

check('规模压力：200 片段（400 控件）渲染并逐标签核验焦点', () => {
  const bigHost = document.createElement('div');
  document.body.appendChild(bigHost);
  const start = performance.now();
  renderMergedPreview(bigHost, buildRawSet(200), { pageSize: 50, activePage: 0 });
  const elapsed = performance.now() - start;
  const labels = bigHost.querySelectorAll('label');
  assert(labels.length === 100, '首页应有 100 个标签');
  labels.forEach((label) => {
    label.click();
    assert(document.activeElement === label.control, '压力规模下焦点错误');
  });
  assert(elapsed < 500, `压力渲染耗时 ${elapsed}ms 超阈值`);
});

/* ---------- 汇总输出 ---------- */
const passed = results.filter((r) => r.ok).length;
const failed = results.length - passed;
const summary = { total: results.length, passed, failed, t32, t45First };

const root = document.getElementById('results');
root.innerHTML = '';
const h = document.createElement('h2');
h.textContent = `浏览器测试结果：${passed} / ${results.length} 通过`;
h.className = failed === 0 ? 'pass' : 'fail';
root.appendChild(h);

const ul = document.createElement('ul');
results.forEach((r) => {
  const li = document.createElement('li');
  li.className = r.ok ? 'pass' : 'fail';
  li.textContent = `${r.ok ? '✓' : '✗'} ${r.name}${r.ok ? '' : ` —— ${r.message}`}`;
  ul.appendChild(li);
});
root.appendChild(ul);

const meta = document.createElement('pre');
meta.id = 'summary';
meta.textContent = JSON.stringify(summary);
root.appendChild(meta);

document.title = failed === 0
  ? `BROWSER_TESTS_PASS ${passed}/${results.length}`
  : `BROWSER_TESTS_FAIL ${passed}/${results.length}`;
window.__BROWSER_TEST_SUMMARY__ = summary;
