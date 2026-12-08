// tests/cases.js
// 同一份用例：tests/run-node.mjs 与 tests.html 共同调用。
import {
  analyzeDocument,
  buildPublicExport,
  buildPublicSummary,
  utf8ByteLength,
  SUMMARY_LIMIT_BYTES,
} from '../src/graph.js';
import { renderPublicView, footnoteAnchorId } from '../src/render.js';
import { makeHarness, buildDeepChainDoc, hasDom } from './harness.js';

export async function runAllCases(sampleDoc) {
  const { results, run } = makeHarness();

  // ---------- 正常条件 1：主样例可达性统计 ----------
  await run('正常-主样例：两条根引用，获准链 5 条，未公开 45 条全部不可达', (assert) => {
    const a = analyzeDocument(sampleDoc);
    assert.eq(a.roots, ['fn-1', 'fn-2'], '根引用应为 fn-1、fn-2（去重保序）');
    assert.eq(a.reachablePublic, ['fn-1', 'fn-2', 'fn-3', 'fn-4', 'fn-5'], '获准链顺序与去重');
    const privateNodes = [...a.footnoteMap.values()].filter((n) => n.visibility === 'private');
    // 主数据 45 条(fn-100..fn-144) + 防御样本 fn-200/fn-201 两条 = 去重后 47 条唯一私有脚注。
    const inMainRange = (id) => {
      const num = Number(id.slice(3));
      return Number.isInteger(num) && num >= 100 && num <= 144;
    };
    const mainPrivate = privateNodes.filter((n) => inMainRange(n.id));
    assert.eq(mainPrivate.length, 45, '未公开章节脚注必须为 45 条（32 扩容到 45）');
    assert.eq(privateNodes.length, 47, '含防御性畸形样本时唯一私有脚注为 47 条');
    const privateLeak = privateNodes.filter((n) => a.reachablePublic.includes(n.id));
    assert.eq(privateLeak.length, 0, '获准链中不得出现任何未公开脚注');
    assert(a.excluded.includes('fn-90') && a.excluded.includes('fn-91'), '公开孤儿脚注也必须剔除');
    assert(a.excluded.length >= 45, '剔除集合至少包含 45 条未公开脚注');
  });

  // ---------- 正常条件 2：引用环 / 自环可终止且不重复 ----------
  await run('正常-引用环：fn-1↔fn-2 互指、fn-5 自环，遍历终止且每条仅一次', (assert) => {
    const cyclic = {
      paragraphs: [{ id: 'p', segments: [{ type: 'ref', footnoteId: 'fn-1' }] }],
      footnotes: [
        { id: 'fn-1', visibility: 'public', body: 'a', refs: ['fn-2'] },
        { id: 'fn-2', visibility: 'public', body: 'b', refs: ['fn-1'] },
        { id: 'fn-3', visibility: 'public', body: 'c', refs: ['fn-3'] },
      ],
    };
    const a = analyzeDocument(cyclic);
    assert.eq(a.reachablePublic, ['fn-1', 'fn-2', 'fn-3'], '环上节点各保留一次');
  });

  // ---------- 边界 1：悬空引用 ----------
  await run('边界-悬空引用：目标缺失不抛异常，记录 missingTargets 且不进入导出', (assert) => {
    const dangling = {
      paragraphs: [{ id: 'p', segments: [{ type: 'ref', footnoteId: 'fn-1' }, { type: 'ref', footnoteId: 'fn-404' }] }],
      footnotes: [{ id: 'fn-1', visibility: 'public', body: 'x', refs: ['fn-404'] }],
    };
    const a = analyzeDocument(dangling);
    assert.eq(a.missingTargets, ['fn-404']);
    const ex = buildPublicExport(dangling);
    assert.eq(ex.footnotes.map((f) => f.id), ['fn-1']);
    const serialized = JSON.stringify(ex);
    assert.notIncludes(serialized, 'fn-404', '悬空目标标识不得出现在导出脚注区');
  });

  // ---------- 边界 2：获准链触达未公开脚注，拦截不扩展 ----------
  await run('边界-链上未公开脚注：拦截、告警，且不沿私有节点继续外扩', (assert) => {
    const doc = {
      paragraphs: [{ id: 'p', segments: [{ type: 'ref', footnoteId: 'fn-1' }] }],
      footnotes: [
        { id: 'fn-1', visibility: 'public', body: '公开', refs: ['fn-2'] },
        { id: 'fn-2', visibility: 'private', body: '未公开', refs: ['fn-3'] },
        { id: 'fn-3', visibility: 'public', body: '仅经私有节点可达', refs: [] },
      ],
    };
    const a = analyzeDocument(doc);
    assert.eq(a.blockedPrivate, ['fn-2']);
    assert.eq(a.reachablePublic, ['fn-1'], '私有节点之后的 fn-3 不得借道进入获准链');
    const ex = buildPublicExport(doc);
    assert.notIncludes(JSON.stringify(ex), 'fn-3');
  });

  // ---------- 边界 3：正文重复引用，脚注区只保留一次，回指保留多处 ----------
  await run('边界-重复引用：fn-5 正文两处，脚注区一条且 citations 记录两处回指', (assert) => {
    const ex = buildPublicExport(sampleDoc);
    const fn5 = ex.footnotes.find((f) => f.id === 'fn-5');
    assert.eq(ex.footnotes.filter((f) => f.id === 'fn-5').length, 1);
    assert.eq(fn5.citations.length, 2, '回指入口应记录正文两处引用');
  });

  // ---------- 正常条件 3：DOM 锚点双向互跳（仅浏览器）----------
  await run('正常-DOM：正文引用锚点与脚注锚点双向可达，href 均为页内 # 锚点', (assert) => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    try {
      const ex = buildPublicExport(sampleDoc);
      renderPublicView(ex, host);
      for (const fn of ex.footnotes) {
        const note = host.querySelector(`#${footnoteAnchorId(fn.id)}`);
        assert(!!note, `脚注锚点存在: ${fn.id}`);
        const cites = host.querySelectorAll(`a.cite[href="#${footnoteAnchorId(fn.id)}"]`);
        assert(cites.length >= 1, `正文至少一处引用指向 ${fn.id}`);
        const back = note.querySelector('a.backlink');
        assert(!!back && back.getAttribute('href').startsWith('#cite-'), `脚注 ${fn.id} 可回指正文`);
      }
      const allHrefs = [...host.querySelectorAll('a[href]')].map((x) => x.getAttribute('href'));
      assert(allHrefs.every((h) => h.startsWith('#')), '所有链接必须是页内锚点');
    } finally {
      host.remove();
    }
  }, true);

  // ---------- 防御 1：导出零泄漏（不可达脚注标识与正文一律不得出现）----------
  await run('防御-零泄漏：45 条未公开脚注与 2 条孤儿的标识/正文均不在导出中', (assert) => {
    const a = analyzeDocument(sampleDoc);
    const ex = buildPublicExport(sampleDoc);
    const serialized = JSON.stringify(ex);
    for (const id of a.excluded) assert.notIncludes(serialized, id, `不可达标识 ${id} 泄漏`);
    for (const node of a.footnoteMap.values()) {
      if (node.visibility === 'private') assert.notIncludes(serialized, node.body, '未公开正文泄漏');
    }
    assert.eq(ex.footnotes.length, 5);
  });

  // ---------- 正常条件 4：摘要 UTF-8 < 2 KiB（含多字节中文）----------
  await run('正常-摘要：真实 UTF-8 字节计量，小于 2048 字节且不含任何脚注正文', (assert) => {
    const a = analyzeDocument(sampleDoc);
    const ex = buildPublicExport(sampleDoc);
    const info = buildPublicSummary(ex, a);
    assert(info.bytes < SUMMARY_LIMIT_BYTES, `摘要 ${info.bytes}B 应 < ${SUMMARY_LIMIT_BYTES}B`);
    assert.eq(info.bytes, utf8ByteLength(info.summary), '字节计量与 TextEncoder 结果一致');
    for (const node of a.footnoteMap.values()) assert.notIncludes(info.summary, node.body);
    // 多字节 sanity check：纯中文 3 字节/字。
    assert.eq(utf8ByteLength('中文'), 6);
  });

  // ---------- 边界 4：32→45 扩容后摘要仍稳定小于 2 KiB ----------
  await run('边界-扩容稳定性：未公开脚注 32→45，摘要仅计数变化，仍远低于 2 KiB', (assert) => {
    const grow = (count) => {
      const extra = [];
      for (let i = 0; i < count; i += 1) {
        extra.push({ id: `fn-${300 + i}`, visibility: 'private', chapter: '未公开章节', body: `扩容内部内容 ${i} `.repeat(50), refs: [] });
      }
      return { ...sampleDoc, footnotes: [...sampleDoc.footnotes, ...extra] };
    };
    const grownDoc = grow(13);
    const base = buildPublicSummary(buildPublicExport(sampleDoc), analyzeDocument(sampleDoc));
    const grown = buildPublicSummary(buildPublicExport(grownDoc), analyzeDocument(grownDoc));
    assert(grown.bytes < SUMMARY_LIMIT_BYTES);
    assert(grown.bytes - base.bytes < 16, '摘要只应出现计数级别的微小变化');
    const grownPrivate = [...analyzeDocument(grownDoc).footnoteMap.values()].filter((n) => n.visibility === 'private');
    // 基线 47 条唯一私有脚注（45 条主数据 + fn-200/fn-201 防御样本），再新增 13 条。
    assert.eq(grownPrivate.length, 47 + 13);
  });

  // ---------- 边界 5：空文档 / 仅未公开脚注 ----------
  await run('边界-空文档与纯未公开文档：不抛异常，导出为空且摘要仍合规', (assert) => {
    const empty = analyzeDocument({});
    assert.eq(empty.reachablePublic, []);
    assert.eq(empty.roots, []);
    const exEmpty = buildPublicExport({});
    const infoEmpty = buildPublicSummary(exEmpty, empty);
    assert(infoEmpty.withinLimit, '空文档摘要也必须小于 2 KiB');

    const privateOnlyDoc = {
      paragraphs: [{ id: 'p', segments: [{ type: 'ref', footnoteId: 'fn-1' }] }],
      footnotes: [{ id: 'fn-1', visibility: 'private', body: '密', refs: [] }],
    };
    const onlyPrivate = analyzeDocument(privateOnlyDoc);
    assert.eq(onlyPrivate.reachablePublic, []);
    assert.eq(onlyPrivate.blockedPrivate, ['fn-1']);
    assert.notIncludes(JSON.stringify(buildPublicExport(privateOnlyDoc)), '密');
  });

  // ---------- 性能：20000 节点深度链，迭代遍历不栈溢出 ----------
  await run('性能-20000 节点深度链：迭代 BFS 无栈溢出，2 秒内完成且全部可达', (assert) => {
    const deep = buildDeepChainDoc(20000);
    const t0 = Date.now();
    const a = analyzeDocument(deep);
    const elapsed = Date.now() - t0;
    assert.eq(a.reachablePublic.length, 20000);
    assert(a.reachablePublic[0] === 'fn-1' && a.reachablePublic[19999] === 'fn-20000');
    assert(elapsed < 2000, `遍历耗时 ${elapsed}ms 应低于 2000ms`);
  });

  // ---------- 防御 2：畸形 / 重复 / 非法标识输入不崩溃 ----------
  await run('防御-畸形输入：null、重复 id、非法标识、非法引用全部告警跳过', (assert) => {
    const a = analyzeDocument(sampleDoc);
    assert(a.warnings.length >= 3, '应至少产出 3 类防御告警');
    assert(a.warnings.some((w) => w.includes('fn-200')), '重复 id 告警');
    assert(a.warnings.some((w) => w.includes('not-a-valid-id')), '非法脚注 id 告警');
    assert(a.warnings.some((w) => w.includes('javascript:alert(1)')), '非法引用目标告警');
    assert(!a.footnoteMap.has('not-a-valid-id'));
    // 完全畸形的入参也不得抛异常。
    assert.eq(analyzeDocument(null).reachablePublic, []);
    assert.eq(analyzeDocument({ footnotes: 'nope', paragraphs: 42 }).reachablePublic, []);
  });

  // ---------- 防御 3：DOM 注入面（仅浏览器）----------
  await run('防御-DOM 注入：脚本样式数据只作为文本节点，不产生可执行标记', (assert) => {
    const evil = {
      paragraphs: [{
        id: 'p-x',
        segments: [
          { type: 'text', text: '<img src=x onerror=window.__xss=1>' },
          { type: 'ref', footnoteId: 'fn-1' },
        ],
      }],
      footnotes: [{ id: 'fn-1', visibility: 'public', body: '<script>window.__xss=1</script>', refs: [] }],
    };
    const host = document.createElement('div');
    document.body.appendChild(host);
    try {
      renderPublicView(buildPublicExport(evil), host);
      assert.eq(host.querySelectorAll('script').length, 0);
      assert.eq(host.querySelectorAll('img').length, 0);
      assert.eq(host.innerHTML.includes('onerror'), false);
      const text = host.textContent;
      assert(text.includes('<img src=x onerror=window.__xss=1>'), '恶意片段以纯文本展示');
      assert(text.includes('<script>'), '脚本标签以纯文本展示');
    } finally {
      host.remove();
    }
  }, true);

  // ---------- 边界 6：导出幂等 ----------
  await run('边界-幂等：对导出结果再次裁剪，脚注集合与摘要字节数不变', (assert) => {
    const ex1 = buildPublicExport(sampleDoc);
    const roundTrip = {
      paragraphs: ex1.paragraphs,
      footnotes: ex1.footnotes.map(({ id, body, refs }) => ({ id, body, refs, visibility: 'public' })),
    };
    const ex2 = buildPublicExport(roundTrip);
    assert.eq(ex2.footnotes.map((f) => f.id), ex1.footnotes.map((f) => f.id));
    const i1 = buildPublicSummary(ex1, analyzeDocument(sampleDoc));
    const i2 = buildPublicSummary(ex2, analyzeDocument(roundTrip));
    assert.eq(i2.bytes, i1.bytes);
  });

  return { results, hasDom };
}
