/*
 * node-tests.mjs — 纯逻辑核心测试（零依赖，Node 16+ 可直接运行）
 * 运行：node tests/node-tests.mjs
 * 覆盖：正常路径、边界条件、数据最小化、32/45 规模、跨页唯一性。
 */
import assert from 'assert';
import { mergeFragments, scopeId } from '../src/merger.js';

let passed = 0;
let failed = 0;
const failures = [];

async function test(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (err) {
    failed += 1;
    failures.push({ name, err });
    console.log(`  ✗ ${name}\n    ${err.message}`);
  }
}

/** 构造合成片段描述对象（与 fixtures 的结构一致，不使用任何真实数据） */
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
    helpNotes: noteOrder.map((order, i) => ({
      order,
      text: `${id} 辅助说明${i + 1}`
    })),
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

console.log('merger 核心测试：');

await test('基础合并：两个首字段都叫 q 的片段，重写后 id 唯一', () => {
  const merged = mergeFragments([descriptor('v01', ['q']), descriptor('v02', ['q'])]);
  assert.strictEqual(merged.allControlIds.length, 2);
  assert.strictEqual(new Set(merged.allControlIds).size, 2);
  assert.ok(merged.allControlIds.every((id) => id !== 'q'), '原始裸 id 不应保留');
  assert.strictEqual(merged.pages[0].fragments[0].fields[0].originalId, 'q');
  assert.strictEqual(merged.pages[0].fragments[1].fields[0].originalId, 'q');
});

await test('labelFor 与重写后的字段 id 完全一致', () => {
  const merged = mergeFragments([descriptor('v01', ['q', 'amount'])]);
  const field = merged.pages[0].fragments[0].fields[0];
  assert.strictEqual(field.labelFor, field.id);
  assert.ok(field.id.startsWith('p0-v01-q'));
});

await test('辅助说明保持供应商给出的先后顺序（order 升序）', () => {
  const merged = mergeFragments([descriptor('v01', ['q'], { noteOrder: [2, 1] })]);
  const notes = merged.pages[0].fragments[0].helpNotes;
  assert.deepStrictEqual(notes.map((n) => n.order), [1, 2]);
  assert.ok(notes[0].text.endsWith('辅助说明2'));
  assert.ok(notes[1].text.endsWith('辅助说明1'));
});

await test('数据最小化：私有校验备注被剥离且计数正确，结果对象不含其文本', () => {
  const merged = mergeFragments([
    descriptor('v01', ['q'], { privateCount: 2 }),
    descriptor('v02', ['q'], { privateCount: 1 })
  ]);
  assert.strictEqual(merged.droppedPrivateNotes, 3);
  const serialized = JSON.stringify(merged);
  assert.ok(!serialized.includes('私有校验备注'), '私有备注文本泄漏到合并结果');
  assert.strictEqual(merged.pages[0].fragments[0].droppedPrivateNotes, 2);
});

await test('边界：单片段单字段也能正常作用域化', () => {
  const merged = mergeFragments([descriptor('only', ['q'])]);
  assert.strictEqual(merged.totalFragments, 1);
  assert.strictEqual(merged.allControlIds.length, 1);
  assert.strictEqual(merged.pages.length, 1);
});

await test('边界：空片段集合返回空页结构而不抛错', () => {
  const merged = mergeFragments([]);
  assert.strictEqual(merged.totalFragments, 0);
  assert.deepStrictEqual(merged.allControlIds, []);
  assert.deepStrictEqual(merged.pages, []);
  assert.strictEqual(merged.droppedPrivateNotes, 0);
});

await test('边界：无辅助说明、无私有备注的片段正常合并', () => {
  const bare = { id: 'bare', fields: [{ id: 'q', name: 'q', type: 'text', label: 'q' }], helpNotes: [], privateNotes: [] };
  const merged = mergeFragments([bare]);
  assert.deepStrictEqual(merged.pages[0].fragments[0].helpNotes, []);
  assert.strictEqual(merged.droppedPrivateNotes, 0);
});

await test('边界：缺少 id 的字段直接报错（防御性失败，不静默吞掉）', () => {
  const bad = { id: 'bad', fields: [{ name: 'q', type: 'text', label: 'q' }], helpNotes: [], privateNotes: [] };
  assert.throws(() => mergeFragments([bad]), /缺少 id/);
});

await test('32 片段：所有公开控件 id 与 name 各自唯一（共 64 个控件）', () => {
  const merged = mergeFragments(manyDescriptors(32));
  assert.strictEqual(merged.totalFragments, 32);
  assert.strictEqual(merged.allControlIds.length, 64);
  assert.strictEqual(new Set(merged.allControlIds).size, 64);
  assert.strictEqual(new Set(merged.allControlNames).size, 64);
  assert.strictEqual(merged.droppedPrivateNotes, 32);
});

await test('45 片段分页（每页 15）：跨页 id 仍全局唯一，不串邻页', () => {
  const merged = mergeFragments(manyDescriptors(45), { pageSize: 15 });
  assert.strictEqual(merged.pages.length, 3);
  assert.deepStrictEqual(merged.pages.map((p) => p.fragments.length), [15, 15, 15]);
  assert.strictEqual(new Set(merged.allControlIds).size, merged.allControlIds.length);
  // 页码必须进入作用域，确保不同页的同名字段不会撞 id
  const page0Id = merged.pages[0].fragments[0].fields[0].id;
  const page1Id = merged.pages[1].fragments[0].fields[0].id;
  const page2Id = merged.pages[2].fragments[0].fields[0].id;
  assert.ok(page0Id.startsWith('p0-'));
  assert.ok(page1Id.startsWith('p1-'));
  assert.ok(page2Id.startsWith('p2-'));
  assert.notStrictEqual(page0Id, page1Id);
  assert.notStrictEqual(page1Id, page2Id);
});

await test('45 片段每页两个辅助说明，顺序全部正确', () => {
  const merged = mergeFragments(manyDescriptors(45), { pageSize: 15 });
  merged.pages.forEach((page) => {
    page.fragments.forEach((frag) => {
      assert.strictEqual(frag.helpNotes.length, 2);
      assert.strictEqual(frag.helpNotes[0].order, 1);
      assert.strictEqual(frag.helpNotes[1].order, 2);
    });
  });
});

await test('scopeId 对特殊字符做归一化，防止命名注入', () => {
  const id = scopeId('q"onclick=alert(1)//', 'v1', 0);
  assert.ok(!/["./<>\s]/.test(id));
  assert.ok(id.startsWith('p0-v1-'));
});

await test('同一片段内的不同字段保持各自作用域 id', () => {
  const merged = mergeFragments([descriptor('v01', ['q', 'amount'])]);
  const [q, amount] = merged.pages[0].fragments[0].fields;
  assert.ok(q.id.endsWith('-q'));
  assert.ok(amount.id.endsWith('-amount'));
  assert.notStrictEqual(q.id, amount.id);
  assert.notStrictEqual(q.name, amount.name);
});

await test('极端规模：200 片段（400 控件）仍全部唯一', () => {
  const merged = mergeFragments(manyDescriptors(200), { pageSize: 50 });
  assert.strictEqual(merged.allControlIds.length, 400);
  assert.strictEqual(new Set(merged.allControlIds).size, 400);
  assert.strictEqual(merged.pages.length, 4);
});

console.log(`\n结果：${passed} 通过，${failed} 失败`);
if (failed > 0) {
  process.exitCode = 1;
}
