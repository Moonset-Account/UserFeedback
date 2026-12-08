// test/checks.js
// 与运行环境无关的断言集合：Node（test/run-tests.mjs）与浏览器
// （web/selftest.html -> web/selftest.js）执行同一份真实测试。
// 只依赖 src/ 下的纯模块与全局 TextEncoder/Worker（Worker 用例仅浏览器运行）。

import {
  MAGIC,
  BUDGET_ROUND32_BYTES,
  encodePackage,
  decodePackage,
  utf8Bytes,
  graphStats,
  FdcError,
} from '../src/protocol.js';
import { toPublicGraph, findDeniedKeys, scanPackageText } from '../src/redact.js';
import { exportGraph } from '../src/export-core.js';
import { naiveExport } from '../src/naive.js';
import {
  buildRound32,
  buildRound45,
  buildEmptyGraph,
  buildSingleUnicodeGraph,
  TWIN_CAUSE_IDS,
  TWIN_CAUSE_NAME,
  BACKS_32,
} from '../src/dataset.js';

function normalize(value) {
  if (Array.isArray(value)) return value.map(normalize);
  if (value !== null && typeof value === 'object') {
    const out = {};
    for (const key of Object.keys(value).sort()) out[key] = normalize(value[key]);
    return out;
  }
  return value;
}

function deepEqual(a, b) {
  return JSON.stringify(normalize(a)) === JSON.stringify(normalize(b));
}

function assert(cond, message) {
  if (!cond) throw new Error(message || '断言失败');
}

function assertEq(actual, expected, message) {
  if (!deepEqual(actual, expected)) {
    throw new Error(`${message || 'deepEqual'}：\n  expected=${JSON.stringify(expected)}\n  actual  =${JSON.stringify(actual)}`);
  }
}

function expectFdcError(fn, codePart) {
  try {
    fn();
  } catch (err) {
    if (err instanceof FdcError && err.code.startsWith('FDC_') && (!codePart || err.code === codePart || err.code.includes(codePart))) {
      return err;
    }
    throw new Error(`期望抛出 FdcError(${codePart})，实际得到：${err && err.name}: ${err && err.message}`);
  }
  throw new Error(`期望抛出 FdcError(${codePart})，但没有抛出`);
}

function entryMap(graph) {
  return new Map(graph.entries.map((e) => [e.id, e]));
}
function causeMap(graph) {
  return new Map(graph.causes.map((c) => [c.id, c]));
}

/** 执行全部检查，返回 { results, passed, failed }。 */
export async function runChecks() {
  const cases = [];
  const test = (name, fn) => cases.push({ name, fn });

  // ---------- round32 结构与关系（正常路径） ----------

  test('R32 结构：32 个入口且 id 按原顺序为 1..32', () => {
    const g = buildRound32();
    assert(g.entries.length === 32, `入口数应为 32，实际 ${g.entries.length}`);
    assertEq(g.entries.map((e) => e.id), Array.from({ length: 32 }, (_, i) => i + 1), '入口 id 顺序');
  });

  test('R32 共用原因：恰好 4 个，每个入口都引用同样的 [1,2,3,4]', () => {
    const g = buildRound32();
    assert(g.causes.length === 4, `原因数应为 4，实际 ${g.causes.length}`);
    assertEq(g.causes.map((c) => c.id), [1, 2, 3, 4], '原因 id');
    g.entries.forEach((e) => {
      assertEq(e.causes, [1, 2, 3, 4], `入口 #${e.id} 的四个共用原因`);
    });
    const stats = graphStats(g);
    assert(stats.causeEdges === 128, `因果边应为 32*4=128，实际 ${stats.causeEdges}`);
    assertEq(stats.sharedCauseIds, [1, 2, 3, 4], '四个原因均被 >=2 张卡共用');
  });

  test('R32 回指：21 条回指全部指向先前入口且可解析', () => {
    const g = buildRound32();
    const map = entryMap(g);
    let count = 0;
    for (const e of g.entries) {
      for (const backId of e.back) {
        count += 1;
        assert(backId < e.id, `入口 #${e.id} 的回指 #${backId} 必须指向先前卡`);
        assert(map.has(backId), `回指目标 #${backId} 不存在`);
      }
    }
    assert(count === 21, `回指边应为 21，实际 ${count}`);
    assert(graphStats(g).backEdges === 21, 'stats.backEdges');
    assertEq(Object.keys(BACKS_32).map(Number).sort((a, b) => a - b),
      g.entries.filter((e) => e.back.length > 0).map((e) => e.id).sort((a, b) => a - b),
      '带 back 的入口集合与回指表一致');
  });

  test('R32 长回指链可按关系逐跳读回：32→31→27→23→19→15→11→7→3→1', () => {
    const g = buildRound32();
    const chain = [32, 31, 27, 23, 19, 15, 11, 7, 3, 1];
    const map = entryMap(g);
    for (let i = 0; i < chain.length - 1; i += 1) {
      const from = chain[i];
      const to = chain[i + 1];
      assert(map.get(from).back.includes(to), `链上 ${from} 应回指 ${to}`);
    }
    assert(map.get(32).back.includes(1), '入口 32 还有一条直接回指 #1');
  });

  // ---------- 编码 / 解码 / 尺寸预算 ----------

  test('FDC1 往返：32 入口公开图编码后解码，字段与顺序完全一致', () => {
    const g = buildRound32();
    const text = encodePackage(toPublicGraph(g));
    const decoded = decodePackage(text);
    assert(decoded.format === MAGIC, '魔数');
    assertEq({ key: decoded.key, causes: decoded.causes, entries: decoded.entries },
      toPublicGraph(g), '公开图往返深相等');
  });

  test('预算：round32 整份 UTF-8 包 <= 6144 字节（实测值写入详情）', () => {
    const g = buildRound32();
    const result = exportGraph(g, { budgetLimit: BUDGET_ROUND32_BYTES });
    const bytes = utf8Bytes(result.text);
    assert(bytes === result.bytes, 'TextEncoder 字节统计一致');
    assert(bytes <= BUDGET_ROUND32_BYTES, `包 ${bytes} 字节超过 6144`);
    // 严格 UTF-8 可解码。
    const reparsed = new TextDecoder('utf-8', { fatal: true }).decode(new TextEncoder().encode(result.text));
    assert(reparsed === result.text, 'UTF-8 往返');
    return `round32 FDC1 = ${bytes} B / 6144 B（余量 ${BUDGET_ROUND32_BYTES - bytes} B，${(100 * bytes / BUDGET_ROUND32_BYTES).toFixed(1)}%）`;
  });

  test('确定性：同一图两次编码字节完全相同（无时间戳/随机量）', () => {
    const g = buildRound32();
    const a = encodePackage(toPublicGraph(g));
    const b = encodePackage(toPublicGraph(g));
    assertEq(a, b, '两次编码一致');
  });

  test('导出流水线：投影无禁字段、外泄扫描 0 命中、导出自检通过', () => {
    const g = buildRound32();
    const publicGraph = toPublicGraph(g);
    assertEq(findDeniedKeys(publicGraph), [], '公开投影不含 DENY_KEYS');
    const result = exportGraph(g);
    assertEq(result.leaks, [], `包文本不应泄漏内部值，命中：${JSON.stringify(result.leaks)}`);
    assertEq(result.deniedKeys, [], '流水线投影检查');
    assert(result.budget.ok === true, '无预算限制时 ok');
  });

  test('防御：包文本不含堆栈帧、主机备注、内部标记与主机名', () => {
    const g = buildRound32();
    const text = encodePackage(toPublicGraph(g));
    const forbidden = [
      'SYNTH_INTERNAL_ONLY',
      '禁止外发',
      'parallelPool.js',
      'bridge.js',
      'synth-host-',
      'stackTrace',
      'hostNote',
      'internalMarker',
    ];
    for (const token of forbidden) {
      assert(!text.includes(token), `包中出现禁止内容：${token}`);
    }
    const hits = scanPackageText(text, g);
    assertEq(hits, [], 'scanPackageText 必须零命中');
  });

  test('对照基线：朴素全量 JSON 明显大于 6KiB 且确实携带内部字段', () => {
    const g = buildRound32();
    const naive = naiveExport(g);
    const bytes = utf8Bytes(naive);
    assert(bytes > BUDGET_ROUND32_BYTES, `朴素包 ${bytes} 应大于 6144`);
    assert(naive.includes('SYNTH_INTERNAL_ONLY'), '朴素包含内部标记（对照用途）');
    assert(naive.includes('parallelPool.js'), '朴素包含堆栈帧（对照用途）');
    return `朴素 verbose JSON = ${bytes} B；紧凑 FDC1 = ${exportGraph(g).bytes} B`;
  });

  // ---------- round45 同名原因身份与次序互换 ----------

  test('R45 规模：45 入口、10 原因、180 条因果边，回指全部合法', () => {
    const g = buildRound45();
    assert(g.entries.length === 45, `入口数 ${g.entries.length}`);
    assert(g.causes.length === 10, `原因数 ${g.causes.length}`);
    assert(graphStats(g).causeEdges === 180, '45*4=180 因果边');
    const map = entryMap(g);
    for (const e of g.entries) {
      for (const b of e.back) {
        assert(b < e.id && map.has(b), `非法回指 #${b}（来自 #${e.id}）`);
      }
    }
  });

  test('R45 同名原因：id 5 与 id 9 同名但身份属性不同', () => {
    const g = buildRound45();
    const map = causeMap(g);
    const a = map.get(TWIN_CAUSE_IDS[0]);
    const b = map.get(TWIN_CAUSE_IDS[1]);
    assert(a && b, '两个同名原因都存在');
    assert(a.name === TWIN_CAUSE_NAME && b.name === TWIN_CAUSE_NAME, '两者名称相同');
    assert(a.id !== b.id, 'id 不同');
    assert(a.tag !== b.tag && a.detail !== b.detail, 'tag/detail 不同（身份可区分）');
    const refs5 = g.entries.filter((e) => e.causes.includes(5)).map((e) => e.id);
    const refs9 = g.entries.filter((e) => e.causes.includes(9)).map((e) => e.id);
    assert(refs5.length > 0 && refs9.length > 0, '两个原因都有关联卡');
    assert(!deepEqual(refs5, refs9), '两个同名原因的关联卡集合不同');
    const both = g.entries.filter((e) => e.causes.includes(5) && e.causes.includes(9)).map((e) => e.id);
    assertEq(both, [5, 15, 25, 35, 45], '同时引用两个同名原因的卡');
  });

  test('R45 互换：swapTwins 真的交换了 C 行次序，但解码后语义图一致', () => {
    const a = buildRound45({ swapTwins: false });
    const b = buildRound45({ swapTwins: true });
    assertEq(a.causes.map((c) => c.id), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 'A 序：5 在 9 前');
    assertEq(b.causes.map((c) => c.id), [1, 2, 3, 4, 9, 6, 7, 8, 5, 10], 'B 序：9 在 5 前');

    const textA = encodePackage(toPublicGraph(a));
    const textB = encodePackage(toPublicGraph(b));
    assert(textA !== textB, '两种次序的包文本应有差异');
    const decA = decodePackage(textA);
    const decB = decodePackage(textB);

    // 行序确实互换：文本中 C|5 与 C|9 的先后相反。
    const pos = (text, id) => text.indexOf(`C|${id}|`);
    assert(pos(textA, 5) < pos(textA, 9), 'A 包内 C|5 行在前');
    assert(pos(textB, 9) < pos(textB, 5), 'B 包内 C|9 行在前');

    // 身份保持：按 id 建立映射后，两个快照的原因属性与每张卡的引用完全一致。
    const mapA = causeMap(decA);
    const mapB = causeMap(decB);
    for (const id of [5, 9]) {
      assertEq(mapA.get(id), mapB.get(id), `同名原因 #${id} 互换后属性一致`);
    }
    assertEq(decA.entries, decB.entries, '所有入口及其引用/回指在互换后完全一致');
    assertEq(decA.causes.map((c) => [c.id, c.name, c.tag]),
      decB.causes.map((c) => [c.id, c.name, c.tag]).sort((x, y) => x[0] - y[0]),
      '按 id 对齐后的原因表一致');

    // 每张卡解析到的原因身份在两种次序下相同。
    for (const ea of decA.entries) {
      const eb = decB.entries.find((e) => e.id === ea.id);
      assertEq(ea.causes, eb.causes, `入口 #${ea.id} 的原因 id 引用不变`);
      const namesA = ea.causes.map((cid) => mapA.get(cid).name);
      const namesB = eb.causes.map((cid) => mapB.get(cid).name);
      assertEq(namesA, namesB, `入口 #${ea.id} 解析出的原因名称序列不变`);
    }
  });

  test('R45 导出包同样无泄漏且可独立读回 45 项', () => {
    const g = buildRound45({ swapTwins: true });
    const result = exportGraph(g);
    assertEq(result.leaks, [], 'round45 包零泄漏');
    assert(result.bytes < 12000, `round45 紧凑包应远小于朴素包，实测 ${result.bytes}`);
    assert(result.stats.entries === 45 && result.stats.causeEdges === 180, '读回统计');
  });

  // ---------- 边界条件 ----------

  test('边界：空图（0 入口 0 原因）可编码并往返', () => {
    const g = buildEmptyGraph();
    const text = encodePackage(g);
    assert(text.startsWith(`${MAGIC}\nD|empty|0|0\n`), '空图头部');
    const decoded = decodePackage(text);
    assertEq(decoded.entries, [], '空入口');
    assertEq(decoded.causes, [], '空原因');
    assert(graphStats(decoded).causeEdges === 0, '无边');
  });

  test('边界：单条 Unicode + emoji 卡往返字节级一致', () => {
    const g = buildSingleUnicodeGraph();
    const result = exportGraph(g);
    const decoded = decodePackage(result.text);
    assertEq(decoded.entries[0].title, g.entries[0].title, '标题 Unicode 一致');
    assert(decoded.entries[0].title.includes('🧪'), 'emoji 保留');
    assertEq(decoded.entries[0].summary, g.entries[0].summary, '摘要一致');
    assert(result.leaks.length === 0, '单卡包零泄漏');
  });

  test('边界：CRLF 换行的包可被宽容解码', () => {
    const text = encodePackage(toPublicGraph(buildRound32())).replace(/\n/g, '\r\n');
    const decoded = decodePackage(text);
    assert(decoded.entries.length === 32, 'CRLF 下仍读回 32 项');
  });

  test('边界：超长文本（2000 汉字标题）不截断、可往返', () => {
    const g = buildEmptyGraph();
    g.key = 'long';
    g.causes = [{ id: 1, name: '长文本原因', tag: 'long', detail: '' }];
    const longTitle = '长'.repeat(2000);
    g.entries = [{ id: 1, title: longTitle, level: 'info', metric: 1, causes: [1], back: [], summary: 'x'.repeat(500) }];
    const text = encodePackage(g);
    const decoded = decodePackage(text);
    assert(decoded.entries[0].title === longTitle, '2000 字标题完整');
    assert(utf8Bytes(text) > 6000, '确实按 UTF-8 多字节计量');
  });

  // ---------- 畸形输入 / 防御性解析 ----------

  test('畸形：非 FDC1 魔数抛出 FDC_MAGIC', () => {
    expectFdcError(() => decodePackage('JSON\n{}'), 'FDC_MAGIC');
  });

  test('畸形：E 记录字段不足抛出 FDC_RECORD', () => {
    const bad = `${MAGIC}\nD|x|1|0\nE|1|标题|warn|1\nEND\n`;
    expectFdcError(() => decodePackage(bad), 'FDC_RECORD');
  });

  test('畸形：头部计数与实际不符抛出 FDC_COUNT', () => {
    const good = encodePackage(toPublicGraph(buildEmptyGraph()));
    expectFdcError(() => decodePackage(good.replace('D|empty|0|0', 'D|empty|9|9')), 'FDC_COUNT');
  });

  test('畸形：引用不存在的原因抛出 FDC_REFERENCE', () => {
    const bad = `${MAGIC}\nD|x|1|1\nC|1|原因|t|d\nE|1|标题|info|1|99||\nEND\n`;
    expectFdcError(() => decodePackage(bad), 'FDC_REFERENCE');
  });

  test('畸形：回指不存在的入口抛出 FDC_REFERENCE', () => {
    const bad = `${MAGIC}\nD|x|1|0\nE|1|标题|info|1||7|\nEND\n`;
    expectFdcError(() => decodePackage(bad), 'FDC_REFERENCE');
  });

  test('畸形：重复原因 id 抛出 FDC_DUP（编码与解码两侧）', () => {
    const bad = `${MAGIC}\nD|x|0|2\nC|1|甲|t|d\nC|1|乙|t|d\nEND\n`;
    expectFdcError(() => decodePackage(bad), 'FDC_DUP');
    expectFdcError(() => encodePackage({
      key: 'x',
      causes: [{ id: 1, name: '甲', tag: 't' }, { id: 1, name: '乙', tag: 't' }],
      entries: [],
    }), 'FDC_DUP');
  });

  test('畸形：缺少 END 抛出 FDC_TAIL；END 后多余内容同样报错', () => {
    expectFdcError(() => decodePackage(`${MAGIC}\nD|x|0|0\n`), 'FDC_TAIL');
    expectFdcError(() => decodePackage(`${MAGIC}\nD|x|0|0\nEND\nGARBAGE\n`), 'FDC_TAIL');
  });

  test('畸形：未知记录类型与空行抛出 FDC_RECORD', () => {
    expectFdcError(() => decodePackage(`${MAGIC}\nD|x|0|0\nX|1\nEND\n`), 'FDC_RECORD');
    expectFdcError(() => decodePackage(`${MAGIC}\nD|x|0|0\n\nEND\n`), 'FDC_RECORD');
  });

  test('畸形：文本字段含分隔符 | 在编码侧被拒绝', () => {
    expectFdcError(() => encodePackage({
      key: 'x',
      causes: [{ id: 1, name: '含|管道', tag: 't' }],
      entries: [],
    }), 'FDC_FIELD');
  });

  // ---------- 浏览器 Worker 端到端（仅浏览器环境执行） ----------

  if (typeof Worker !== 'undefined' && typeof window !== 'undefined') {
    cases.push({
      name: '浏览器 Worker：export.worker 真实线程导出 round32，回传包 <=6KiB 且可读回',
      fn: async () => {
        const workerUrl = new URL('../web/export.worker.js', import.meta.url);
        const worker = new Worker(workerUrl, { type: 'module' });
        try {
          const result = await new Promise((resolve, reject) => {
            const timer = setTimeout(() => reject(new Error('Worker 超时（10s）')), 10000);
            worker.onmessage = (event) => {
              clearTimeout(timer);
              if (event.data?.ok) resolve(event.data.result);
              else reject(new Error(event.data?.error || 'worker 返回失败'));
            };
            worker.onerror = (event) => {
              clearTimeout(timer);
              reject(new Error(event.message || 'worker error'));
            };
            worker.postMessage({ type: 'export', requestId: 'selftest', graph: buildRound32(), budgetLimit: BUDGET_ROUND32_BYTES });
          });
          assert(result.bytes <= BUDGET_ROUND32_BYTES, `Worker 包 ${result.bytes} 超预算`);
          assertEq(result.leaks, [], 'Worker 产物零泄漏');
          const decoded = decodePackage(result.text);
          assert(decoded.entries.length === 32, 'Worker 包读回 32 项');
          assert(decoded.entries.every((e) => e.causes.length === 4), '每项 4 原因');
          return `Worker 回传 ${result.bytes} B，leaks=0，读回 ${decoded.entries.length} 项`;
        } finally {
          worker.terminate();
        }
      },
    });
  }

  const results = [];
  for (const c of cases) {
    const started = Date.now();
    try {
      const detail = await c.fn();
      results.push({ name: c.name, ok: true, detail: typeof detail === 'string' ? detail : '', ms: Date.now() - started });
    } catch (err) {
      results.push({ name: c.name, ok: false, error: err && err.message ? err.message : String(err), ms: Date.now() - started });
    }
  }

  const passed = results.filter((r) => r.ok).length;
  return { results, passed, failed: results.length - passed, total: results.length };
}
