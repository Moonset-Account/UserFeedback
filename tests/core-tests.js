/*
 * core-tests.js — merger 纯逻辑核心的浏览器版测试（与 tests/node-tests.mjs
 * 的 14 项断言一一对应），用于在无法执行 Node 命令的环境下直接用浏览器核验。
 */
import { mergeFragments, scopeId } from '../src/merger.js';

const results = [];
function test(name, fn) {
  try {
    fn();
    results.push({ name, ok: true });
  } catch (err) {
    results.push({ name, ok: false, message: err && err.message ? err.message : String(err) });
  }
}
function assert(cond, message) {
  if (!cond) throw new Error(message || '断言失败');
}
function assertStrictEqual(actual, expected, message) {
  if (actual !== expected) throw new Error(message || `期望 ${expected}，实际 ${actual}`);
}
function assertDeepEqual(actual, expected, message) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(message || `深度不等：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
}
function assertThrows(fn, pattern) {
  let threw = false;
  try { fn(); } catch (err) {
    threw = true;
    if (pattern && !pattern.test(err.message)) throw new Error(`报错信息不匹配 ${pattern}：${err.message}`);
  }
  if (!threw) throw new Error('期望抛错但未抛错');
}
function assertOk(cond, message) { assert(cond, message); }

function descriptor(id, fieldIds, { privateCount = 1, noteOrder = [1, 2] } = {}) {
  return {
    id,
    fields: fieldIds.map((fid) => ({
      id: fid,
      name: fid,
      type: fid === 'amount' ? 'number' : 'text',
      label: `${id}-${fid}`,
      required: fid === 'q'
    })),
    helpNotes: noteOrder.map((order, i) => ({ order, text: `${id} 辅助说明${i + 1}` })),
    privateNotes: Array.from({ length: privateCount }, (_, i) => ({
      text: `${id} 私有校验备注 ${i}（不应出现在公开结果中）`
    }))
  };
}
function manyDescriptors(n) {
  return Array.from({ length: n }, (_, i) =>
    descriptor(`vendor${String(i + 1).padStart(2, '0')}`, ['q', 'amount'])
  );
}

test('基础合并：两个首字段都叫 q 的片段，重写后 id 唯一', () => {
  const merged = mergeFragments([descriptor('v01', ['q']), descriptor('v02', ['q'])]);
  assertStrictEqual(merged.allControlIds.length, 2);
  assertStrictEqual(new Set(merged.allControlIds).size, 2);
  assertOk(merged.allControlIds.every((id) => id !== 'q'), '原始裸 id 不应保留');
  assertStrictEqual(merged.pages[0].fragments[0].fields[0].originalId, 'q');
  assertStrictEqual(merged.pages[0].fragments[1].fields[0].originalId, 'q');
});

test('labelFor 与重写后的字段 id 完全一致', () => {
  const merged = mergeFragments([descriptor('v01', ['q', 'amount'])]);
  const field = merged.pages[0].fragments[0].fields[0];
  assertStrictEqual(field.labelFor, field.id);
  assertOk(field.id.startsWith('p0-v01-q'));
});

test('辅助说明保持供应商给出的先后顺序（order 升序）', () => {
  const merged = mergeFragments([descriptor('v01', ['q'], { noteOrder: [2, 1] })]);
  const notes = merged.pages[0].fragments[0].helpNotes;
  assertDeepEqual(notes.map((n) => n.order), [1, 2]);
  assertOk(notes[0].text.endsWith('辅助说明2'));
  assertOk(notes[1].text.endsWith('辅助说明1'));
});

test('数据最小化：私有校验备注被剥离且计数正确，结果对象不含其文本', () => {
  const merged = mergeFragments([
    descriptor('v01', ['q'], { privateCount: 2 }),
    descriptor('v02', ['q'], { privateCount: 1 })
  ]);
  assertStrictEqual(merged.droppedPrivateNotes, 3);
  assertOk(!JSON.stringify(merged).includes('私有校验备注'), '私有备注文本泄漏');
  assertStrictEqual(merged.pages[0].fragments[0].droppedPrivateNotes, 2);
});

test('边界：单片段单字段也能正常作用域化', () => {
  const merged = mergeFragments([descriptor('only', ['q'])]);
  assertStrictEqual(merged.totalFragments, 1);
  assertStrictEqual(merged.allControlIds.length, 1);
  assertStrictEqual(merged.pages.length, 1);
});

test('边界：空片段集合返回空页结构而不抛错', () => {
  const merged = mergeFragments([]);
  assertStrictEqual(merged.totalFragments, 0);
  assertDeepEqual(merged.allControlIds, []);
  assertDeepEqual(merged.pages, []);
  assertStrictEqual(merged.droppedPrivateNotes, 0);
});

test('边界：无辅助说明、无私有备注的片段正常合并', () => {
  const bare = { id: 'bare', fields: [{ id: 'q', name: 'q', type: 'text', label: 'q' }], helpNotes: [], privateNotes: [] };
  const merged = mergeFragments([bare]);
  assertDeepEqual(merged.pages[0].fragments[0].helpNotes, []);
  assertStrictEqual(merged.droppedPrivateNotes, 0);
});

test('边界：缺少 id 的字段直接报错（防御性失败，不静默吞掉）', () => {
  const bad = { id: 'bad', fields: [{ name: 'q', type: 'text', label: 'q' }], helpNotes: [], privateNotes: [] };
  assertThrows(() => mergeFragments([bad]), /缺少 id/);
});

test('32 片段：所有公开控件 id 与 name 各自唯一（共 64 个控件）', () => {
  const merged = mergeFragments(manyDescriptors(32));
  assertStrictEqual(merged.totalFragments, 32);
  assertStrictEqual(merged.allControlIds.length, 64);
  assertStrictEqual(new Set(merged.allControlIds).size, 64);
  assertStrictEqual(new Set(merged.allControlNames).size, 64);
  assertStrictEqual(merged.droppedPrivateNotes, 32);
});

test('45 片段分页（每页 15）：跨页 id 仍全局唯一，不串邻页', () => {
  const merged = mergeFragments(manyDescriptors(45), { pageSize: 15 });
  assertStrictEqual(merged.pages.length, 3);
  assertDeepEqual(merged.pages.map((p) => p.fragments.length), [15, 15, 15]);
  assertStrictEqual(new Set(merged.allControlIds).size, merged.allControlIds.length);
  const page0Id = merged.pages[0].fragments[0].fields[0].id;
  const page1Id = merged.pages[1].fragments[0].fields[0].id;
  const page2Id = merged.pages[2].fragments[0].fields[0].id;
  assertOk(page0Id.startsWith('p0-'));
  assertOk(page1Id.startsWith('p1-'));
  assertOk(page2Id.startsWith('p2-'));
  assert(page0Id !== page1Id);
  assert(page1Id !== page2Id);
});

test('45 片段每页两个辅助说明，顺序全部正确', () => {
  const merged = mergeFragments(manyDescriptors(45), { pageSize: 15 });
  merged.pages.forEach((page) => {
    page.fragments.forEach((frag) => {
      assertStrictEqual(frag.helpNotes.length, 2);
      assertStrictEqual(frag.helpNotes[0].order, 1);
      assertStrictEqual(frag.helpNotes[1].order, 2);
    });
  });
});

test('scopeId 对特殊字符做归一化，防止命名注入', () => {
  const id = scopeId('q"onclick=alert(1)//', 'v1', 0);
  assertOk(!/["./<>\s]/.test(id), `归一化失败：${id}`);
  assertOk(id.startsWith('p0-v1-'));
});

test('同一片段内的不同字段保持各自作用域 id', () => {
  const merged = mergeFragments([descriptor('v01', ['q', 'amount'])]);
  const [q, amount] = merged.pages[0].fragments[0].fields;
  assertOk(q.id.endsWith('-q'));
  assertOk(amount.id.endsWith('-amount'));
  assert(q.id !== amount.id);
  assert(q.name !== amount.name);
});

test('极端规模：200 片段（400 控件）仍全部唯一', () => {
  const merged = mergeFragments(manyDescriptors(200), { pageSize: 50 });
  assertStrictEqual(merged.allControlIds.length, 400);
  assertStrictEqual(new Set(merged.allControlIds).size, 400);
  assertStrictEqual(merged.pages.length, 4);
});

const passed = results.filter((r) => r.ok).length;
const failed = results.length - passed;
const root = document.getElementById('results');
root.innerHTML = '';
const h = document.createElement('h2');
h.textContent = `核心逻辑测试结果：${passed} / ${results.length} 通过`;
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
document.title = failed === 0
  ? `CORE_TESTS_PASS ${passed}/${results.length}`
  : `CORE_TESTS_FAIL ${passed}/${results.length}`;
