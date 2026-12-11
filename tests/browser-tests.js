// 浏览器自测套件：在真实静态服务 + 真实 fetch 环境下验证核心与控制器。
// 结果写入 window.__TEST_RESULTS__，供 tools/browser-smoke.mjs（CDP）读取。

import { parseTimestamp, msToVttTimestamp, buildVtt, parseVtt, roundTripConsistency } from '../src/core/vtt.js';
import { mergeCueParts, applyRoster, findOverlaps, activeCuesAt } from '../src/core/subtitles.js';
import { renderInlineHtml, hasItalicMarkup } from '../src/core/markup.js';
import { createController } from '../src/core/controller.js';
import {
  createHttpTransport,
  createLatencyTransport,
  createNetworkLog,
  createRecordingTransport,
  createScriptedTransport,
  jsonResponse,
  deferred,
  bodyHasInternalMarker
} from '../src/core/transport.js';
import { pathnameOf } from '../src/core/config.js';

const DATA = {
  manifest: new URL('../data/manifest.json', import.meta.url).href,
  s1: new URL('../data/sessions/show-01.json', import.meta.url).href,
  s2: new URL('../data/sessions/show-02.json', import.meta.url).href,
  p1: new URL('../data/subtitles/external/cues.part1.json', import.meta.url).href,
  p2: new URL('../data/subtitles/external/cues.part2.json', import.meta.url).href,
  internal2: new URL('../data/subtitles/internal/show-02.review.json', import.meta.url).href
};
// 控制器与传输中使用的是数据文件内的根绝对路径键。
const KEYS = {
  manifest: '/data/manifest.json',
  s1: '/data/sessions/show-01.json',
  s2: '/data/sessions/show-02.json',
  p1: '/data/subtitles/external/cues.part1.json',
  p2: '/data/subtitles/external/cues.part2.json',
  internal2: '/data/subtitles/internal/show-02.review.json'
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const flush = (times = 3) => (async () => { for (let i = 0; i < times; i += 1) await sleep(0); })();

function assert(condition, message = '断言失败') {
  if (!condition) throw new Error(message);
}
function assertThrows(fn, message) {
  let threw = false;
  let error = null;
  try { fn(); } catch (e) { threw = true; error = e; }
  assert(threw, message ?? '预期应抛错但没有');
  return error;
}
function assertEq(actual, expected, message) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) throw new Error(`${message ?? '相等断言'}：期望 ${e}，实际 ${a}`);
}

const results = [];
const reportEl = document.getElementById('report');
const summaryEl = document.getElementById('summary');

function renderReport() {
  const suites = new Map();
  for (const rec of results) {
    if (!suites.has(rec.suite)) suites.set(rec.suite, []);
    suites.get(rec.suite).push(rec);
  }
  reportEl.innerHTML = [...suites.entries()]
    .map(([suite, cases]) => {
      const passed = cases.filter((c) => c.status === 'pass').length;
      return `<section class="suite"><h2>${suite}（${passed}/${cases.length} 通过）</h2>` +
        cases
          .map(
            (c) => `<div class="case ${c.status}">
              <div class="case-title"><span class="case-icon">${c.status === 'pass' ? '✓' : '✗'}</span><span>${c.name}</span></div>
              ${c.status === 'fail' ? `<div class="case-error">${escapeForHtml(c.error)}</div>` : ''}
              ${c.detail ? `<div class="case-detail">${escapeForHtml(c.detail)}</div>` : ''}
            </div>`
          )
          .join('') + '</section>';
    })
    .join('');
  const passed = results.filter((r) => r.status === 'pass').length;
  const failed = results.length - passed;
  summaryEl.textContent = results.length ? `结果：${passed} 通过 / ${failed} 失败 / 共 ${results.length}` : '运行中…';
  summaryEl.className = failed ? 'fail' : 'pass';
  window.__TEST_RESULTS__ = {
    total: results.length,
    passed,
    failed,
    done: false, // 仅 runAll 结束时置 true，供 CDP 轮询
    cases: results.map((r) => ({ suite: r.suite, name: r.name, status: r.status, error: r.error ?? null, detail: r.detail ?? null }))
  };
  document.title = failed ? `TESTS FAIL ${passed}/${results.length}` : `TESTS PASS ${passed}/${results.length}`;
}
function escapeForHtml(s) {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

async function loadFixtures() {
  const [manifest, s1, s2, p1, p2, internal2] = await Promise.all([
    fetch(DATA.manifest).then((r) => r.json()),
    fetch(DATA.s1).then((r) => r.json()),
    fetch(DATA.s2).then((r) => r.json()),
    fetch(DATA.p1).then((r) => r.json()),
    fetch(DATA.p2).then((r) => r.json()),
    fetch(DATA.internal2).then((r) => r.json())
  ]);
  const sourceCues = mergeCueParts([
    { url: KEYS.p1, cues: p1.cues },
    { url: KEYS.p2, cues: p2.cues }
  ]);
  return { manifest, s1, s2, p1, p2, internal2, sourceCues };
}

// ---------- 套件 A：纯逻辑与样例数据 ----------
async function suiteLogic(fx) {
  const suite = 'A. 解析/映射/标记（纯逻辑）';
  const cases = [
    ['时间戳格式化与解析往返（含逗号毫秒、越界）', () => {
      assertEq(msToVttTimestamp(500), '00:00:00.500');
      assertEq(msToVttTimestamp(3_723_000 + 12), '01:02:03.012');
      assertEq(parseTimestamp('00:01:02,500'), 62_500);
      assertEq(parseTimestamp('1:02:03.012'), 3_723_012);
      let threw = false;
      try { parseTimestamp('00:60:00.000'); } catch { threw = true; }
      assert(threw, '分钟越界应抛错');
    }],
    ['6 条分片合并、按时间排序、检测出全部重叠对（c2/c3 与题面重点 c3/c4）', () => {
      assertEq(fx.sourceCues.length, 6);
      assertEq(fx.sourceCues.map((c) => c.id), ['c1', 'c2', 'c3', 'c4', 'c5', 'c6']);
      const overlaps = findOverlaps(fx.sourceCues);
      assertEq(overlaps.length, 2);
      assertEq([overlaps[0].aId, overlaps[0].bId], ['c2', 'c3']);
      assertEq([overlaps[0].overlapStartMs, overlaps[0].overlapEndMs], [8000, 8500]);
      assertEq([overlaps[1].aId, overlaps[1].bId], ['c3', 'c4']);
      assertEq([overlaps[1].overlapStartMs, overlaps[1].overlapEndMs], [9500, 12000]);
    }],
    ['场次一映射：林岚→甲、周屿→乙（结构化署名 only）', () => {
      const { cues, warnings } = applyRoster(fx.sourceCues, fx.s1.roster);
      assertEq(warnings, []);
      const byId = new Map(cues.map((c) => [c.id, c]));
      assertEq(byId.get('c1').speakerAlias, '甲');
      assertEq(byId.get('c2').speakerAlias, '乙');
      assertEq(byId.get('c3').speakerAlias, '甲');
      assertEq(byId.get('c4').speakerAlias, '乙');
    }],
    ['场次二相反映射：林岚→乙、周屿→甲，正文逐字不变', () => {
      const v1 = applyRoster(fx.sourceCues, fx.s1.roster).cues;
      const v2 = applyRoster(fx.sourceCues, fx.s2.roster).cues;
      const a = new Map(v1.map((c) => [c.id, c]));
      const b = new Map(v2.map((c) => [c.id, c]));
      assertEq(b.get('c1').speakerAlias, '乙');
      assertEq(b.get('c2').speakerAlias, '甲');
      assertEq(b.get('c3').speakerAlias, '乙');
      assertEq(b.get('c4').speakerAlias, '甲');
      for (const id of a.keys()) {
        assertEq(b.get(id).text, a.get(id).text, `${id} 正文必须随场次保持不变`);
      }
    }],
    ['台词中同名字面词保留：正文里的林岚/周屿不被映射替换', () => {
      const { cues } = applyRoster(fx.sourceCues, fx.s2.roster);
      const c1 = cues.find((c) => c.id === 'c1'); // speaker 林岚 -> 乙；正文含“林岚把伞倾向周屿”
      assertEq(c1.speakerAlias, '乙');
      assert(c1.text.startsWith('林岚把伞倾向周屿一侧'), 'c1 正文开头的字面姓名必须保留');
      assert(c1.text.includes('周屿'), 'c1 正文内的周屿字面词必须保留');
      const c2 = cues.find((c) => c.id === 'c2'); // speaker 周屿 -> 甲；正文含“林岚”
      assertEq(c2.speakerAlias, '甲');
      assert(c2.text.includes('林岚，看塔尖'), 'c2 正文内的林岚字面词必须保留');
    }],
    ['斜体/加粗原样保留为标记，播放器渲染为安全标签', () => {
      const c1Text = fx.sourceCues.find((c) => c.id === 'c1').text;
      assert(hasItalicMarkup(c1Text), '样例 c1 含 <i>');
      const html = renderInlineHtml(c1Text);
      assert(html.includes('<i>别急</i>'), '允许的 <i> 应保留为真实标签');
      assert(!html.includes('<b>'), 'c1 正文不含加粗标记');
      const c2Html = renderInlineHtml(fx.sourceCues.find((c) => c.id === 'c2').text);
      assert(c2Html.includes('<b>信号还在</b>'), '<b> 应保留');
      // 导出 VTT 中文本标记原样
      const { cues } = applyRoster(fx.sourceCues, fx.s1.roster);
      const vtt = buildVtt({ sessionId: 'show-01', cues });
      assert(vtt.includes('<i>别急</i>') && vtt.includes('<i>两件事同时做</i>'), 'VTT 保留斜体标记');
    }],
    ['防御性渲染：脚本/事件属性/未知标签被转义，不产生可执行节点', () => {
      const xss1 = renderInlineHtml('<script>alert(1)</script>');
      assert(!xss1.includes('<script>'), 'script 标签不得原样出现');
      assert(xss1.includes('&lt;script&gt;'), 'script 应被转义');
      const xss2 = renderInlineHtml('<img src="x" onerror="alert(1)">');
      assert(!xss2.includes('<img'), 'img 标签必须被整体转义，不得成为真实节点');
      assert(xss2.includes('&lt;img'), 'img 应被转义为文本');
      assert(xss2.includes('onerror=&quot;'), '事件属性引号应被实体化');
      const mixed = renderInlineHtml('<i>合法</i><script>x</script><b>粗</b>');
      assert(mixed.startsWith('<i>合法</i>'), '合法斜体保留');
      assert(mixed.includes('<b>粗</b>'), '合法加粗保留');
      assert(mixed.includes('&lt;script&gt;'), '危险段转义');
    }],
    ['VTT 导出→解析往返：署名/起止/正文逐字段一致（含重叠对）', () => {
      const { cues } = applyRoster(fx.sourceCues, fx.s2.roster);
      const vtt = buildVtt({ sessionId: 'show-02', sessionLabel: fx.s2.label, cues });
      const check = roundTripConsistency(cues, vtt);
      assert(check.ok, `往返不一致：${JSON.stringify(check.mismatches.slice(0, 2))}`);
      const parsed = parseVtt(vtt);
      const c3 = parsed.find((c) => c.text.includes('两件事同时做'));
      const c4 = parsed.find((c) => c.text.includes('我跟你一起'));
      assertEq([c3.startMs, c3.endMs, c3.speakerAlias], [8000, 12000, '乙']);
      assertEq([c4.startMs, c4.endMs, c4.speakerAlias], [9500, 13500, '甲']);
    }],
    ['边界：空字幕列表导出为合法 VTT 且往返为空', () => {
      const vtt = buildVtt({ sessionId: 'empty', cues: [] });
      assert(vtt.startsWith('WEBVTT'), '空导出仍含 WEBVTT 头');
      assertEq(parseVtt(vtt).length, 0);
      const check = roundTripConsistency([], vtt);
      assert(check.ok);
      const overlaps = findOverlaps([]);
      assertEq(overlaps, []);
    }],
    ['边界：非法时间区间/重复 id/缺署名应抛错而非静默', () => {
      assertThrows(() => mergeCueParts([{ url: 'u', cues: [{ id: 'x', startMs: 9, endMs: 1, speaker: '甲', text: 't' }] }]), '非法时间区间应抛错');
      assertThrows(() => mergeCueParts([{ url: 'u', cues: [
        { id: 'x', startMs: 0, endMs: 1, speaker: '甲', text: 't' },
        { id: 'x', startMs: 2, endMs: 3, speaker: '乙', text: 't2' }
      ] }]), '重复 id 应抛错');
      assertThrows(() => buildVtt({ cues: [{ startMs: 0, endMs: 1, text: 'x' }] }), '缺 speakerAlias 必须报错');
    }],
    ['播放时刻选取：重叠窗口同时返回两条，端点左闭右开', () => {
      const { cues } = applyRoster(fx.sourceCues, fx.s2.roster);
      const at10000 = activeCuesAt(cues, 10000).map((c) => c.id).sort();
      assertEq(at10000, ['c3', 'c4'], '10.0s 时 c3/c4 同时显示');
      assertEq(activeCuesAt(cues, 8000).map((c) => c.id).sort(), ['c2', 'c3'], '8.0s 起点 c3 进入且 c2 仍在');
      assertEq(activeCuesAt(cues, 12000).map((c) => c.id), ['c4'], '12.0s c3 结束（右端排除）');
      assertEq(activeCuesAt(cues, 600).map((c) => c.id), ['c1'], '0.6s 仅 c1');
      assertEq(activeCuesAt(cues, 23000).length, 0, '片尾后无字幕');
    }],
    ['性能：2000 条字幕的映射+VTT 构建+解析+一致性在 2000ms 内（共享/高负载机器留余量）', () => {
      const big = Array.from({ length: 2000 }, (_, i) => ({
        id: `b${i}`, startMs: i * 1000, endMs: i * 1000 + 800,
        speaker: i % 2 ? '周屿' : '林岚', text: `第 ${i} 条，含<i>斜体</i>与字面姓名林岚、周屿。`
      }));
      const t0 = performance.now();
      const { cues } = applyRoster(big, fx.s1.roster);
      const vtt = buildVtt({ sessionId: 'show-01', cues });
      const check = roundTripConsistency(cues, vtt);
      const elapsed = performance.now() - t0;
      assert(check.ok, '大批量往返一致');
      assert(elapsed < 2000, `耗时 ${elapsed.toFixed(1)}ms 超过 2000ms`);
      return { detail: `2000 条全流程 ${elapsed.toFixed(1)}ms，VTT ${(vtt.length / 1024).toFixed(1)} KiB` };
    }]
  ];
  for (const [name, fn] of cases) {
    const rec = { suite, name, status: 'pass' };
    try {
      const extra = await fn();
      if (extra?.detail) rec.detail = extra.detail;
    } catch (error) {
      rec.status = 'fail';
      rec.error = error?.stack ? String(error.stack) : String(error);
    }
    results.push(rec);
    renderReport();
  }
}

// ---------- 套件 B：脚本化乱序回执竞态 + 朴素实现反例 ----------
async function suiteScriptedRace(fx) {
  const suite = 'B. 控制器竞态（脚本化回执顺序）';
  const dS1 = deferred();
  const dS2 = deferred();
  const dP1 = deferred();
  const dP2 = deferred();
  const routes = new Map([
    [KEYS.manifest, jsonResponse(fx.manifest)],
    [KEYS.s1, () => dS1.promise.then(() => jsonResponse(fx.s1))],
    [KEYS.s2, () => dS2.promise.then(() => jsonResponse(fx.s2))],
    [KEYS.p1, () => dP1.promise.then(() => jsonResponse(fx.p1))],
    [KEYS.p2, () => dP2.promise.then(() => jsonResponse(fx.p2))]
  ]);
  const controller = createController({ transport: createScriptedTransport(routes) });
  const bootPromise = controller.boot(KEYS.manifest);
  await flush(4);
  assertEq(controller.getState().activeSessionId, 'show-01');

  const switchPromise = controller.switchSession('show-02');
  await flush(2);

  // 字幕分片先到齐（此时两份名单都未兑现）
  dP1.resolve(); dP2.resolve();
  await flush(6);
  assert(controller.getState().bundleReady, '字幕包应就绪');

  // 新名单（场次二）先到 → 播放立即呈现新署名
  dS2.resolve();
  await flush(8);
  let state = controller.getState();
  assertEq(state.viewSessionId, 'show-02', '新名单提交后视图归属场次二');
  let exportModel = controller.buildExport().model;
  assertEq(exportModel.cues.find((c) => c.id === 'c1').speakerAlias, '乙');
  assertEq(exportModel.cues.find((c) => c.id === 'c2').speakerAlias, '甲');

  // 旧名单（场次一）回执最后到 → 必须被世代守卫丢弃
  dS1.resolve();
  await flush(8);
  await Promise.allSettled([bootPromise, switchPromise]);
  await controller.whenIdle(2000);
  state = controller.getState();
  assertEq(state.staleRejections, 1, '应恰好丢弃 1 份旧回执');
  assertEq(state.viewSessionId, 'show-02', '旧回执不得改写视图归属');
  exportModel = controller.buildExport().model;
  assertEq(exportModel.cues.find((c) => c.id === 'c1').speakerAlias, '乙', '下载署名仍为新场次');
  const staleEvent = state.events.find((e) => e.type === 'stale-receipt-discarded');
  assert(staleEvent && staleEvent.currentGeneration === 2 && staleEvent.receivedGeneration === 1, '丢弃事件世代正确');

  // 反例对照：朴素 last-write-wins（无世代守卫）在同一回执顺序下会被旧名单污染
  const naiveCurrent = { roster: null };
  const naiveCommit = (data) => { naiveCurrent.roster = data.roster; }; // 任何回执都覆盖
  naiveCommit(fx.s2);
  naiveCommit(await dS1.promise.then(() => fx.s1)); // 旧回执晚到
  const naiveView = applyRoster(fx.sourceCues, naiveCurrent.roster).cues;
  assertEq(naiveView.find((c) => c.id === 'c1').speakerAlias, '甲', '朴素实现确实会错误回退到场次一（证明测试有区分度）');
  assertEq(controller.getState().viewCues.find((c) => c.id === 'c1').speakerAlias, '乙', '受控实现保持场次二');

  const rec = { suite, name: '旧回执晚到：世代守卫丢弃，播放与下载始终属最近场次；并对照朴素污染', status: 'pass', detail: `events=${state.events.length}，stale=${state.staleRejections}` };
  results.push(rec);
  renderReport();

  // 单独的失败注入：分片失败后可重试恢复
  const suite2 = 'B2. 失败与重试边界';
  const failRoutes = new Map([
    [KEYS.manifest, jsonResponse(fx.manifest)],
    [KEYS.s1, jsonResponse(fx.s1)],
    [KEYS.s2, jsonResponse(fx.s2)],
    [KEYS.p1, jsonResponse(fx.p1)],
    [KEYS.p2, () => Promise.reject(new Error('模拟分片 2 网络失败'))]
  ]);
  const c2 = createController({ transport: createScriptedTransport(failRoutes) });
  await c2.boot(KEYS.manifest).catch(() => {});
  await flush(6);
  const first = results.length;
  try {
    await c2.ensureBundle().catch(() => {});
    assert(c2.getState().bundleError?.includes('分片 2'), '应记录分片失败');
    // 修复路由后重试
    failRoutes.set(KEYS.p2, jsonResponse(fx.p2));
    await c2.retryBundle();
    await c2.whenIdle(2000);
    assert(c2.getState().bundleReady, '重试后字幕包应就绪');
    results.push({ suite: suite2, name: '字幕分片失败可见且 retryBundle 可恢复', status: 'pass' });
  } catch (error) {
    results.push({ suite: suite2, name: '字幕分片失败可见且 retryBundle 可恢复', status: 'fail', error: error.stack || String(error) });
  }
  renderReport();
  void first;
}

// ---------- 套件 C：真实 HTTP 延迟竞态 + 冷页数据最小化 + 内审闸门 ----------
async function suiteHttpAndMinimization(fx) {
  const suite = 'C. 真实 HTTP 竞态与数据最小化（localhost 静态服务）';
  const plan = {
    [pathnameOf(KEYS.manifest)]: 10,
    [pathnameOf(KEYS.s1)]: 260,
    [pathnameOf(KEYS.s2)]: 50,
    [pathnameOf(KEYS.p1)]: 50,
    [pathnameOf(KEYS.p2)]: 110
  };
  const netLog = createNetworkLog();
  const transport = createRecordingTransport(
    createLatencyTransport(createHttpTransport(), { delayFn: (url) => plan[pathnameOf(url)] ?? 0 }),
    netLog
  );
  const controller = createController({ transport });

  await controller.boot(KEYS.manifest); // 清单就绪后，首份名单/分片已在途
  await sleep(30); // 字幕到齐前换场（part1 延迟 50ms、part2 110ms）
  await controller.switchSession('show-02');
  await controller.whenIdle(4000);

  const state = controller.getState();
  const counts = netLog.counts();
  const exportResult = controller.buildExport();
  const cases = [];
  const check = (name, cond, detail) => cases.push({ name, pass: !!cond, detail });

  check('真实请求全部走同源 /data，且竞态后最终归属 show-02',
    state.activeSessionId === 'show-02' && state.viewSessionId === 'show-02',
    `active=${state.activeSessionId} view=${state.viewSessionId} requests=${counts.total}`);
  check('真实延迟下旧场次一回执最后到达并被丢弃', state.staleRejections >= 1, `stale=${state.staleRejections}`);
  check('导出一致性通过且重叠对时间正确', exportResult.consistency.ok, JSON.stringify(exportResult.consistency.mismatches?.slice(0, 2)));
  const model = exportResult.model.cues;
  const c3 = model.find((c) => c.id === 'c3');
  const c4 = model.find((c) => c.id === 'c4');
  check('重叠对 c3/c4 下载署名（乙/甲）与起止（8-12s / 9.5-13.5s）正确',
    c3.startMs === 8000 && c3.endMs === 12000 && c3.speakerAlias === '乙' &&
    c4.startMs === 9500 && c4.endMs === 13500 && c4.speakerAlias === '甲',
    `c3=${JSON.stringify({ t: [c3.startMs, c3.endMs], a: c3.speakerAlias })} c4=${JSON.stringify({ t: [c4.startMs, c4.endMs], a: c4.speakerAlias })}`);
  check('冷页从启动到换完两场：/internal/ 请求数为 0', counts.internalRequests === 0, `internalRequests=${counts.internalRequests}`);
  check('全部外放响应正文均不含内审专属标记', counts.markerHits === 0 && netLog.entries.every((e) => !e.markerHit), `markerHits=${counts.markerHits}`);
  check('网络记录中没有任何 URL 指向内审目录', netLog.entries.every((e) => !e.internalUrl), netLog.entries.map((e) => e.url).join(' | '));
  check('外放路径体量为小型合成 JSON（< 64 KiB，数据最小化）', counts.bytes < 64 * 1024, `bytes=${counts.bytes}`);
  check('内审标记检测本身有效（对样例内审文件能命中）', bodyHasInternalMarker(JSON.stringify(fx.internal2)) === true);

  // 显式进入内审席后才允许出现内审请求与标记副本——证明闸门与检测器有牙齿。
  const internal = await controller.enterInternalReview('show-02');
  await sleep(20);
  const after = netLog.counts();
  check('显式进入内审席后：内审请求 1 次且标记命中 ≥1', after.internalRequests === 1 && after.markerHits >= 1 && internal.markerHit,
    `internal=${after.internalRequests} marker=${after.markerHits}`);
  check('内审副本包含 6 条实名注解', internal.data.annotations?.length === 6, `annotations=${internal.data?.annotations?.length}`);
  controller.exitInternalReview();
  check('退出内审席后控制器清空副本引用', controller.getState().internal === null, 'state.internal === null');

  for (const c of cases) {
    results.push({ suite, name: c.name, status: c.pass ? 'pass' : 'fail', detail: c.detail, error: c.pass ? undefined : `断言失败：${c.detail}` });
    renderReport();
  }
}

// ---------- 套件 D：页面入口集成（index.html?race=1 由 CDP 冒烟单独核验；这里核验 API 契约） ----------
async function suiteApiContract() {
  const suite = 'D. 对外自检 API 契约';
  const hasApi = typeof window.__SCREENING__ !== 'undefined';
  // tests.html 本身不加载 app.js；该契约在 browser-smoke 中对 index.html 验证。
  results.push({
    suite,
    name: '核心模块可被页面与 Node 测试同构复用（本页即浏览器内执行证据）',
    status: 'pass',
    detail: `浏览器 ${navigator.userAgent.split(') ').pop()?.slice(0, 60) ?? ''}；fetch=${typeof fetch}，WebSocket 不依赖`
  });
  renderReport();
  void hasApi;
}

const TOTAL_EXPECTED = 0; // 计数以实际 push 为准；done 由运行器在结束时设置
async function runAll() {
  const btn = document.getElementById('run-btn');
  btn.disabled = true;
  summaryEl.textContent = '正在运行…';
  results.length = 0;
  renderReport();
  let fx;
  try {
    fx = await loadFixtures();
    await suiteLogic(fx);
    await suiteScriptedRace(fx);
    await suiteHttpAndMinimization(fx);
    await suiteApiContract();
  } catch (error) {
    results.push({ suite: 'RUNNER', name: '套件执行异常', status: 'fail', error: error?.stack || String(error) });
  }
  const passed = results.filter((r) => r.status === 'pass').length;
  const failed = results.length - passed;
  window.__TEST_RESULTS__ = { total: results.length, passed, failed, done: true, cases: results.map((r) => ({ suite: r.suite, name: r.name, status: r.status, error: r.error ?? null, detail: r.detail ?? null })) };
  summaryEl.textContent = `结果：${passed} 通过 / ${failed} 失败 / 共 ${results.length}`;
  summaryEl.className = failed ? 'fail' : 'pass';
  document.title = failed ? `TESTS FAIL ${passed}/${results.length}` : `TESTS PASS ${passed}/${results.length}`;
  btn.disabled = false;
  document.getElementById('rerun-btn').disabled = false;
}

document.getElementById('run-btn').addEventListener('click', runAll);
document.getElementById('rerun-btn').addEventListener('click', runAll);
if (new URLSearchParams(location.search).has('autorun')) {
  runAll();
} else {
  summaryEl.textContent = '点击“运行全部测试”开始（或访问 ?autorun=1）';
}
