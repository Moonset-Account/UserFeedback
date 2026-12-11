// tests/shared-tests.mjs
// Node 与浏览器共用的真实测试体。注入平台相关的 IO 与计时原语，测试逻辑只有一份。
import assert from './assert-shim.mjs';
import { DraftLocator, buildUtf8Index, ingestSamples } from '../js/locator.js';

export async function runSharedTests({ readText, now }) {
  const results = [];
  let passed = 0;
  let failed = 0;
  const test = (name, fn) => {
    try {
      fn();
      passed += 1;
      results.push({ name, ok: true });
    } catch (err) {
      failed += 1;
      results.push({ name, ok: false, error: err.message });
    }
  };
  const section = (name) => results.push({ section: name });

  const enc = new TextEncoder();

  section('1. 题面给定输入示例（A🙂é#，查询 # 与 A 的起点，顺序可逆）');
  // 显式字节：A(1) + 🙂(4) + e(1) + 组合重音 U+0301(2) + #(1) = 9 字节；# 起点即题面给定的偏移 8。
  const sampleBytes = Uint8Array.from([65, 240, 159, 153, 130, 101, 204, 129, 35]);
  assert.equal(sampleBytes.length, 9, '样例行总长应为 9 字节（1+4+1+2+1）');
  const sampleIndex = buildUtf8Index(sampleBytes);
  test('UTF-8 偏移 8（# 的起点）-> UTF-16 列 5', () => {
    assert.deepEqual(sampleIndex.offsetToColumn.get(8), 5);
  });
  test('UTF-8 偏移 0（A 的起点）-> UTF-16 列 0', () => {
    assert.deepEqual(sampleIndex.offsetToColumn.get(0), 0);
  });
  test('补充平面字 🙂：偏移 1->列 1，代理对内部列 2 无字节边界', () => {
    assert.deepEqual(sampleIndex.columnToOffset.get(1), 1);
    assert.equal(sampleIndex.columnToOffset.has(2), false);
    assert.deepEqual(sampleIndex.columnToOffset.get(3), 5);
  });
  test('组合重音 = e + U+0301：码点边界不合并，e 在偏移5/列3，重音在偏移6/列4', () => {
    assert.deepEqual(sampleIndex.offsetToColumn.get(5), 3);
    assert.deepEqual(sampleIndex.offsetToColumn.get(6), 4);
    assert.equal(sampleIndex.offsetToColumn.has(7), false); // 重音第二字节非边界
  });
  test('单次扫描：实际解码字节合计恰等于行长度一次', () => {
    assert.equal(sampleIndex.decodedBytes, sampleBytes.length);
    assert.equal(sampleIndex.decodedBytes, 9);
  });
  test('重建文本与原始字符串一致', () => {
    assert.equal(sampleIndex.text, new TextDecoder().decode(sampleBytes));
  });

  section('2. 合成样例文件摄取与两台构建机稿件');
  const locator = new DraftLocator();
  ingestSamples(locator, await readText('../data/samples.json'));
  test('四篇稿件全部登记，稿号唯一', () => {
    assert.deepEqual(locator.listDrafts().map((d) => d.id),
      ['A-001', 'B-001', 'C-EMPTY', 'D-MALFORMED']);
  });
  test('A-001 正向定位（题面结果，直接顺序）', () => {
    assert.deepEqual(locator.locate('A-001', 8), { line: 1, column: 5 });
    assert.deepEqual(locator.locate('A-001', 0), { line: 1, column: 0 });
  });
  test('查询顺序反转后结果完全相同', () => {
    const normal = [locator.locate('A-001', 8), locator.locate('A-001', 0)];
    const reversed = [locator.locate('A-001', 0), locator.locate('A-001', 8)];
    assert.deepEqual([...reversed].reverse(), normal);
    const markers = locator.listMarkers('B-001');
    const shuffled = markers.slice().reverse();
    for (const m of markers) {
      const a = locator.locate('B-001', m.byteOffset);
      const other = shuffled.find((s) => s.byteOffset === m.byteOffset);
      assert.deepEqual(a, locator.locate('B-001', other.byteOffset));
    }
  });
  test('B-001（第二台构建机，非 1 行号 7，稿首补充平面字）', () => {
    assert.deepEqual(locator.locate('B-001', 0), { line: 7, column: 0 });
    assert.deepEqual(locator.locate('B-001', 8), { line: 7, column: 5 });
    assert.deepEqual(locator.locate('B-001', 10), { line: 7, column: 7 });
  });

  section('3. 调试点必须能定位回原始标记（反向定位）');
  test('由诊断列反查回字节偏移与标记 ID', () => {
    const diag = locator.toDiagnostic('M-A-HASH');
    const back = locator.locateBack(diag.draft, diag.column);
    assert.equal(back.offset, 8);
    assert.deepEqual(back.markerIds, ['M-A-HASH']);
  });
  test('同一偏移多个标记时全部返回', () => {
    const loc2 = new DraftLocator();
    loc2.addDraft('X', enc.encode('ab'));
    loc2.addMarker('m1', 'X', 1);
    loc2.addMarker('m2', 'X', 1);
    assert.deepEqual(loc2.locateBack('X', 1).markerIds.sort(), ['m1', 'm2']);
  });
  test('所有标记做 正向->反向 往返，回到原偏移', () => {
    for (const d of locator.listDrafts()) {
      for (const m of locator.listMarkers(d.id)) {
        const { column } = locator.locate(d.id, m.byteOffset);
        const back = locator.locateBack(d.id, column);
        assert.equal(back.offset, m.byteOffset, `${d.id}/${m.markerId} 往返失败`);
        assert.ok(back.markerIds.includes(m.markerId));
      }
    }
  });

  section('4. 公开诊断表数据最小化：只含行、列、稿号');
  test('诊断记录字段白名单恰好三个', () => {
    const diag = locator.toDiagnostic('M-A-HASH');
    assert.deepEqual(Object.keys(diag).sort(), ['column', 'draft', 'line']);
    assert.deepEqual(diag, { draft: 'A-001', line: 1, column: 5 });
  });
  test('诊断表不含字节偏移、标记 ID、机器名等内部信息', () => {
    const text = JSON.stringify(locator.toDiagnostic('M-B-HASH'));
    for (const secret of ['offset', 'marker', 'M-B-HASH', 'build-beta', 'machine']) {
      assert.ok(!text.includes(secret), `诊断泄漏内部字段: ${secret}`);
    }
  });
  test('诊断对象与内部状态隔离，外部修改不回流', () => {
    const diag = locator.toDiagnostic('M-A-HEAD');
    diag.column = 999;
    diag.evil = true;
    assert.deepEqual(locator.toDiagnostic('M-A-HEAD'), { draft: 'A-001', line: 1, column: 0 });
  });

  section('5. 边界条件：空行、行尾、代理对内部、非边界偏移、越界');
  test('空行：唯一边界是偏移 0 / 列 0', () => {
    const empty = buildUtf8Index(new Uint8Array(0));
    assert.equal(empty.columnCount, 0);
    assert.deepEqual([...empty.boundaries], [0]);
    assert.deepEqual(empty.offsetToColumn.get(0), 0);
    assert.deepEqual(empty.columnToOffset.get(0), 0);
  });
  test('行尾偏移 n 是合法标记点', () => {
    const loc3 = new DraftLocator();
    loc3.addDraft('E', enc.encode('A🙂'));
    assert.doesNotThrow(() => loc3.addMarker('end', 'E', 5));
    assert.deepEqual(loc3.locate('E', 5), { line: 1, column: 3 });
    assert.deepEqual(loc3.locateBack('E', 3), { offset: 5, markerIds: ['end'] });
  });
  test('拒绝落在多字节序列内部的偏移；码点起点（含补充平面字起点）允许', () => {
    const loc4 = new DraftLocator();
    loc4.addDraft('F', sampleBytes);
    assert.doesNotThrow(() => loc4.addMarker('ok-head', 'F', 0));
    assert.doesNotThrow(() => loc4.addMarker('ok-smp', 'F', 1)); // 🙂 的码点起点，合法
    assert.throws(() => loc4.addMarker('bad1', 'F', 2), RangeError); // 🙂 内部
    assert.throws(() => loc4.addMarker('bad2', 'F', 3), RangeError); // 🙂 内部
    assert.throws(() => loc4.addMarker('bad3', 'F', 4), RangeError); // 🙂 内部
    assert.throws(() => loc4.addMarker('bad4', 'F', 7), RangeError); // 组合重音第二字节
  });
  test('拒绝代理对后项列（没有对应字节边界）', () => {
    assert.throws(() => locator.locateBack('A-001', 2), RangeError);
  });
  test('越界偏移与越界列均被拒绝', () => {
    assert.throws(() => locator.locate('A-001', 99), RangeError);
    assert.throws(() => locator.locate('A-001', -1), RangeError);
    assert.throws(() => locator.locateBack('A-001', 99), RangeError);
    assert.throws(() => locator.addMarker('oob', 'A-001', 100), RangeError);
  });
  test('拒绝非整数/非 Uint8Array 输入', () => {
    assert.throws(() => buildUtf8Index([65, 66]), TypeError);
    assert.throws(() => locator.locate('A-001', 1.5), RangeError);
  });
  test('重复稿号/重复标记/未知稿号均报错', () => {
    const loc5 = new DraftLocator();
    loc5.addDraft('G', enc.encode('z'));
    assert.throws(() => loc5.addDraft('G', enc.encode('z')), /已存在/);
    loc5.addMarker('g1', 'G', 0);
    assert.throws(() => loc5.addMarker('g1', 'G', 0), /已存在/);
    assert.throws(() => loc5.addMarker('g2', 'NOPE', 0), /未知稿件/);
  });

  section('6. 非法 UTF-8 防御：WHATWG 语义、U+FFFD 替换、字节仍只消费一次');
  const stdDecoder = new TextDecoder('utf-8', { fatal: false });
  const cases = [
    { name: '截断双字节', hex: [65, 194] },
    { name: '截断三字节', hex: [224, 160, 65] },
    { name: '截断四字节于行尾', hex: [240, 159, 153] },
    { name: '孤立续字节', hex: [128, 129, 191] },
    { name: '过长编码 C0/C1', hex: [192, 161, 193, 128] },
    { name: '超界 F4 续字节 / F5-FF', hex: [244, 144, 128, 128, 245, 250, 255] },
    { name: '代理区 ED A0-9F', hex: [237, 160, 128, 237, 159, 191] },
    { name: '样例 D-MALFORMED 全量', hex: [65, 194, 66, 224, 160, 128, 240, 159, 153] },
    { name: '合法与非法混合', hex: [240, 159, 153, 130, 240, 159, 153, 130, 35] },
  ];
  for (const c of cases) {
    test(`${c.name}：替换文本与 TextDecoder 一致且字节恰好消费一次`, () => {
      const bytes = Uint8Array.from(c.hex);
      const idx = buildUtf8Index(bytes);
      assert.equal(idx.text, stdDecoder.decode(bytes));
      assert.equal(idx.decodedBytes, bytes.length);
      assert.equal(idx.boundaries.has(bytes.length), true);
    });
  }
  test('随机字节流 200 组：本实现与平台 TextDecoder 输出逐字符一致', () => {
    let seed = 0x2f6e2b1;
    const rnd = () => {
      seed = (seed * 1103515245 + 12345) >>> 0;
      return seed / 0x100000000;
    };
    for (let t = 0; t < 200; t += 1) {
      const len = 1 + Math.floor(rnd() * 80);
      const bytes = new Uint8Array(len);
      for (let k = 0; k < len; k += 1) bytes[k] = Math.floor(rnd() * 256);
      const idx = buildUtf8Index(bytes);
      assert.equal(idx.text, stdDecoder.decode(bytes), `第 ${t} 组随机流不一致`);
      assert.equal(idx.decodedBytes, len);
      for (const off of idx.boundaries) {
        assert.equal(idx.columnToOffset.get(idx.offsetToColumn.get(off)), off);
      }
    }
  });

  section('7. 解码预算：查询不触发二次解码，全库合计 ≤ 行长一次');
  test('大量正反向查询后解码字节计数不变', () => {
    const before = locator.budget();
    for (let k = 0; k < 500; k += 1) {
      locator.locate('A-001', k % 2 === 0 ? 0 : 8);
      locator.locateBack('A-001', k % 2 === 0 ? 0 : 5);
    }
    const after = locator.budget();
    assert.equal(after.decodedBytes, before.decodedBytes);
    assert.equal(after.exactOnePass, true);
    assert.equal(after.forwardQueries, before.forwardQueries + 500);
    assert.equal(after.reverseQueries, before.reverseQueries + 500);
  });
  test('全库预算：decodedBytes === 各单行长度之和', () => {
    const b = locator.budget();
    const expected = locator.listDrafts().reduce((s, d) => s + d.byteLength, 0);
    assert.equal(b.lineLength, expected);
    assert.equal(b.decodedBytes, expected);
    assert.equal(b.withinOnePass, true);
  });

  section('8. 防御性数据摄取：原型污染与畸形输入');
  test('JSON 中 __proto__/constructor 危险键名被拒绝', () => {
    assert.throws(() => ingestSamples(new DraftLocator(),
      JSON.stringify({ drafts: [{ id: '__proto__', text: 'x' }] })), /保留键名/);
    assert.throws(() => ingestSamples(new DraftLocator(),
      JSON.stringify({ drafts: [{ id: 'P', text: 'x', markers: [{ id: 'constructor', offset: 0 }] }] })),
      /保留键名/);
    assert.equal({}.polluted, undefined, '原型链未被污染');
  });
  test('畸形形状（非数组、坏 hex、缺 offset、根节点非对象）被拒绝', () => {
    assert.throws(() => ingestSamples(new DraftLocator(), '[]'), TypeError);
    assert.throws(() => ingestSamples(new DraftLocator(),
      JSON.stringify({ drafts: [{ id: 'H', hex: [999] }] })), TypeError);
    assert.throws(() => ingestSamples(new DraftLocator(),
      JSON.stringify({ drafts: [{ id: 'H', markers: [{}] }] })), TypeError);
    assert.throws(() => ingestSamples(new DraftLocator(),
      JSON.stringify({ drafts: [{ id: 'H' }] })), TypeError);
  });
  test('原型上的内置属性不会被当作稿件（Map 不受原型污染影响）', () => {
    const l = new DraftLocator();
    assert.throws(() => l.locate('toString', 0), /未知稿件/);
    assert.throws(() => l.toDiagnostic('__proto__'), /未知标记/);
  });

  section('9. 性能：大单行（合成 2 MiB，含补充平面字与组合音标）单次扫描');
  const bigParts = [];
  let bigBytes = 0;
  const alphabet = ['a', 'Z', '🙂', '😀', 'é', 'b̧', '#', '中', '𩸽'];
  while (bigBytes < 2 * 1024 * 1024) {
    const ch = alphabet[bigParts.length % alphabet.length];
    bigParts.push(ch);
    bigBytes += enc.encode(ch).length;
  }
  const bigText = bigParts.join('');
  const big = enc.encode(bigText);
  const t0 = now();
  const bigIndex = buildUtf8Index(big);
  const elapsed = now() - t0;
  test(`扫描 ${big.length} 字节耗时 ${elapsed.toFixed(1)} ms（阈值 1000 ms）`, () => {
    assert.ok(elapsed < 1000, `性能不达标: ${elapsed}ms`);
  });
  test('大行解码字节数精确、文本长度与 UTF-16 码元数一致', () => {
    assert.equal(bigIndex.decodedBytes, big.length);
    assert.equal(bigIndex.text.length, bigIndex.columnCount);
    assert.equal(bigIndex.text, bigText);
  });
  test('大行随机边界往返 1000 次为快速查询（仅查索引不解码）', () => {
    const offsets = [...bigIndex.boundaries];
    const q0 = now();
    for (let k = 0; k < 1000; k += 1) {
      const off = offsets[(k * 7919) % offsets.length];
      assert.equal(bigIndex.columnToOffset.get(bigIndex.offsetToColumn.get(off)), off);
    }
    assert.ok(now() - q0 < 200, '查询过慢');
  });

  return { results, passed, failed };
}
