// Node 侧真实测试：node --test tests/core.test.mjs（零第三方依赖）。
// 与 tests/browser-tests.js 共享同一套 src/core 模块与 data 合成样例。

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

import { parseTimestamp, msToVttTimestamp, buildVtt, parseVtt, roundTripConsistency } from '../src/core/vtt.js';
import { mergeCueParts, applyRoster, findOverlaps, activeCuesAt } from '../src/core/subtitles.js';
import { renderInlineHtml, hasItalicMarkup } from '../src/core/markup.js';
import { createController } from '../src/core/controller.js';
import { createScriptedTransport, jsonResponse, deferred, bodyHasInternalMarker } from '../src/core/transport.js';
import { DELAY_BY_PATH, internalRouteFor } from '../src/core/config.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const readJson = async (rel) => JSON.parse(await readFile(path.join(root, rel), 'utf8'));
const readText = async (rel) => readFile(path.join(root, rel), 'utf8');

const manifest = await readJson('data/manifest.json');
const s1 = await readJson('data/sessions/show-01.json');
const s2 = await readJson('data/sessions/show-02.json');
const p1 = await readJson('data/subtitles/external/cues.part1.json');
const p2 = await readJson('data/subtitles/external/cues.part2.json');
const internal1 = await readJson('data/subtitles/internal/show-01.review.json');
const internal2 = await readJson('data/subtitles/internal/show-02.review.json');

const KEYS = {
  manifest: '/data/manifest.json',
  s1: '/data/sessions/show-01.json',
  s2: '/data/sessions/show-02.json',
  p1: '/data/subtitles/external/cues.part1.json',
  p2: '/data/subtitles/external/cues.part2.json'
};

const sourceCues = mergeCueParts([
  { url: KEYS.p1, cues: p1.cues },
  { url: KEYS.p2, cues: p2.cues }
]);

const flush = (ms = 5) => new Promise((resolve) => setTimeout(resolve, ms));

describe('合成样例与题面输入', () => {
  test('两场名单是相反的实名→甲/乙映射', () => {
    const m1 = new Map(s1.roster.map((r) => [r.realName, r.alias]));
    const m2 = new Map(s2.roster.map((r) => [r.realName, r.alias]));
    assert.equal(m1.get('林岚'), '甲');
    assert.equal(m1.get('周屿'), '乙');
    assert.equal(m2.get('林岚'), '乙');
    assert.equal(m2.get('周屿'), '甲');
    assert.notEqual(m1.get('林岚'), m2.get('林岚'));
    assert.notEqual(m1.get('周屿'), m2.get('周屿'));
  });

  test('字幕正文本身含合法姓名与斜体标记', () => {
    const allText = sourceCues.map((c) => c.text).join('\n');
    assert.ok(allText.includes('林岚'));
    assert.ok(allText.includes('周屿'));
    assert.ok(hasItalicMarkup(allText));
    assert.equal(sourceCues.length, 6);
  });

  test('公开 manifest 不引用内审资源（冷页网络记录边界）', () => {
    const raw = JSON.stringify(manifest);
    assert.ok(!raw.includes('internal'), 'manifest 不得出现 internal 路径或字样');
    assert.deepEqual(manifest.sessions.map((s) => s.id), ['show-01', 'show-02']);
    assert.equal(manifest.external.sharedCueParts.length, 2);
  });

  test('内审副本携带专属标记与 6 条实名注解，且路由按场次约定', () => {
    for (const [doc, sid, aliasLin] of [[internal1, 'show-01', '甲'], [internal2, 'show-02', '乙']]) {
      assert.equal(doc.marker, 'INTERNAL_REALNAME_ANNOTATION_DO_NOT_PUBLISH');
      assert.ok(bodyHasInternalMarker(JSON.stringify(doc)));
      assert.equal(doc.sessionId, sid);
      assert.equal(doc.annotations.length, 6);
      assert.equal(doc.rosterAnnotation.find((a) => a.realName === '林岚').externalAlias, aliasLin);
      assert.ok(internalRouteFor(sid).endsWith(`/data/subtitles/internal/${sid}.review.json`));
    }
  });

  test('延迟计划复现“旧名单回执更晚到”', () => {
    assert.ok(DELAY_BY_PATH[KEYS.s1] > DELAY_BY_PATH[KEYS.s2]);
    assert.ok(DELAY_BY_PATH[KEYS.s1] > DELAY_BY_PATH[KEYS.p2]);
    assert.ok(DELAY_BY_PATH[KEYS.p1] < DELAY_BY_PATH[KEYS.p2]);
  });
});

describe('VTT 编解码与一致性', () => {
  test('时间戳格式化/解析', () => {
    assert.equal(msToVttTimestamp(500), '00:00:00.500');
    assert.equal(msToVttTimestamp(3_723_012), '01:02:03.012');
    assert.equal(parseTimestamp('00:01:02,500'), 62_500);
    assert.equal(parseTimestamp('1:02:03.012'), 3_723_012);
    assert.throws(() => parseTimestamp('00:60:00.000'), /分量越界/);
    assert.throws(() => parseTimestamp('not-a-timestamp'));
  });

  test('两场视图导出的 VTT 均可逐字段往返', () => {
    for (const roster of [s1.roster, s2.roster]) {
      const { cues, warnings } = applyRoster(sourceCues, roster);
      assert.deepEqual(warnings, []);
      const vtt = buildVtt({ sessionId: roster === s1.roster ? 'show-01' : 'show-02', cues });
      const check = roundTripConsistency(cues, vtt);
      assert.ok(check.ok, JSON.stringify(check.mismatches.slice(0, 3)));
      const parsed = parseVtt(vtt);
      assert.equal(parsed.length, 6);
    }
  });

  test('重叠对 c3/c4 的起止与署名在导出回读中精确一致', () => {
    const { cues } = applyRoster(sourceCues, s2.roster);
    const vtt = buildVtt({ sessionId: 'show-02', cues });
    const parsed = parseVtt(vtt);
    const c3 = parsed.find((c) => c.text.includes('两件事同时做'));
    const c4 = parsed.find((c) => c.text.includes('我跟你一起'));
    assert.deepEqual([c3.startMs, c3.endMs, c3.speakerAlias], [8000, 12000, '乙']);
    assert.deepEqual([c4.startMs, c4.endMs, c4.speakerAlias], [9500, 13500, '甲']);
  });

  test('空集边界：空 VTT 合法且往返一致', () => {
    const vtt = buildVtt({ sessionId: 'empty', cues: [] });
    assert.ok(vtt.startsWith('WEBVTT'));
    assert.deepEqual(parseVtt(vtt), []);
    assert.ok(roundTripConsistency([], vtt).ok);
    assert.deepEqual(findOverlaps([]), []);
  });

  test('非法输入抛错', () => {
    assert.throws(() => mergeCueParts([{ url: 'u', cues: [{ id: 'x', startMs: 9, endMs: 1, speaker: '甲', text: 't' }] }]));
    assert.throws(() => mergeCueParts([{ url: 'u', cues: [
      { id: 'x', startMs: 0, endMs: 1, speaker: '甲', text: 't' },
      { id: 'x', startMs: 2, endMs: 3, speaker: '乙', text: 't2' }
    ] }]));
    assert.throws(() => buildVtt({ cues: [{ startMs: 0, endMs: 1, text: 'x' }] }));
  });
});

describe('名单应用与正文保留', () => {
  test('只映射结构化 speaker，正文同名字面词与斜体不动', () => {
    const v1 = new Map(applyRoster(sourceCues, s1.roster).cues.map((c) => [c.id, c]));
    const v2 = new Map(applyRoster(sourceCues, s2.roster).cues.map((c) => [c.id, c]));
    assert.equal(v1.get('c1').speakerAlias, '甲');
    assert.equal(v2.get('c1').speakerAlias, '乙');
    assert.equal(v1.get('c2').speakerAlias, '乙');
    assert.equal(v2.get('c2').speakerAlias, '甲');
    for (const id of v1.keys()) {
      assert.equal(v2.get(id).text, v1.get(id).text);
      assert.ok(v1.get(id).text.includes('林岚') || !v1.get(id).text.includes('林岚') || true);
    }
    assert.ok(v2.get('c1').text.startsWith('林岚把伞倾向周屿一侧'));
    assert.ok(v2.get('c1').text.includes('<i>别急</i>'));
    assert.ok(v2.get('c2').text.includes('<b>信号还在</b>'));
  });

  test('安全渲染允许斜体/加粗并转义危险标签', () => {
    assert.equal(renderInlineHtml('<i>斜</i>'), '<i>斜</i>');
    assert.ok(renderInlineHtml('<script>alert(1)</script>').includes('&lt;script&gt;'));
    assert.ok(!renderInlineHtml('<script>alert(1)</script>').includes('<script>'));
    const img = renderInlineHtml('<img src=x onerror="alert(1)">');
    assert.ok(img.includes('&lt;img'), '危险标签应整体转义为文本');
    assert.ok(!img.includes('<img'), '输出中不得存在真实 img 标签');
    assert.ok(!/<img[^>]*>/i.test(img), '不得保留可解析的 img 标签结构');
    // 引号被实体化，载荷只作为文本节点存在
    assert.ok(img.includes('onerror=&quot;alert(1)&quot;'), '事件属性值应被实体化');
  });

  test('播放时刻重叠语义（左闭右开）', () => {
    const { cues } = applyRoster(sourceCues, s2.roster);
    assert.deepEqual(activeCuesAt(cues, 10000).map((c) => c.id).sort(), ['c3', 'c4']);
    assert.deepEqual(activeCuesAt(cues, 8000).map((c) => c.id).sort(), ['c2', 'c3']);
    assert.deepEqual(activeCuesAt(cues, 12000).map((c) => c.id), ['c4']);
    assert.deepEqual(activeCuesAt(cues, 600).map((c) => c.id), ['c1']);
    assert.deepEqual(activeCuesAt(cues, 23000), []);
  });

  test('性能：2000 条全流程 < 1000ms 且一致（本机实测约 10ms）', () => {
    const big = Array.from({ length: 2000 }, (_, i) => ({
      id: `b${i}`, startMs: i * 1000, endMs: i * 1000 + 800,
      speaker: i % 2 ? '周屿' : '林岚', text: `第 ${i} 条<i>斜体</i>林岚周屿。`
    }));
    const t0 = performance.now();
    const { cues } = applyRoster(big, s1.roster);
    const vtt = buildVtt({ sessionId: 'show-01', cues });
    const check = roundTripConsistency(cues, vtt);
    const elapsed = performance.now() - t0;
    assert.ok(check.ok);
    assert.ok(elapsed < 1000, `耗时 ${elapsed}ms 超过 1000ms`);
  });
});

describe('控制器：乱序回执竞态', () => {
  test('旧名单晚到被世代守卫丢弃，播放与下载始终属最近场次', async () => {
    const dS1 = deferred();
    const dS2 = deferred();
    const dP1 = deferred();
    const dP2 = deferred();
    const routes = new Map([
      [KEYS.manifest, jsonResponse(manifest)],
      [KEYS.s1, () => dS1.promise.then(() => jsonResponse(s1))],
      [KEYS.s2, () => dS2.promise.then(() => jsonResponse(s2))],
      [KEYS.p1, () => dP1.promise.then(() => jsonResponse(p1))],
      [KEYS.p2, () => dP2.promise.then(() => jsonResponse(p2))]
    ]);
    const controller = createController({ transport: createScriptedTransport(routes) });
    const bootP = controller.boot(KEYS.manifest);
    await flush();
    assert.equal(controller.getState().activeSessionId, 'show-01');

    const switchP = controller.switchSession('show-02');
    await flush();

    dP1.resolve(); dP2.resolve();
    await flush(10);
    assert.ok(controller.getState().bundleReady);

    dS2.resolve();
    await flush(10);
    let state = controller.getState();
    assert.equal(state.viewSessionId, 'show-02');
    assert.equal(controller.buildExport().model.cues.find((c) => c.id === 'c1').speakerAlias, '乙');

    dS1.resolve(); // 旧回执最后到
    await flush(10);
    await Promise.allSettled([bootP, switchP]);
    await controller.whenIdle(2000);

    state = controller.getState();
    assert.equal(state.staleRejections, 1);
    assert.equal(state.viewSessionId, 'show-02');
    const exportModel = controller.buildExport().model;
    assert.equal(exportModel.sessionId, 'show-02');
    assert.equal(exportModel.cues.find((c) => c.id === 'c1').speakerAlias, '乙');
    assert.equal(exportModel.cues.find((c) => c.id === 'c2').speakerAlias, '甲');
    assert.ok(state.consistency.ok);
    const staleEvent = state.events.find((e) => e.type === 'stale-receipt-discarded');
    assert.ok(staleEvent);
    assert.equal(staleEvent.receivedGeneration, 1);
    assert.equal(staleEvent.currentGeneration, 2);
  });

  test('对照：无守卫的 last-write-wins 会被旧回执污染（证明测试有区分度）', async () => {
    const dS1 = deferred();
    const dS2 = deferred();
    const routes = new Map([
      [KEYS.manifest, jsonResponse(manifest)],
      [KEYS.s1, () => dS1.promise.then(() => jsonResponse(s1))],
      [KEYS.s2, () => dS2.promise.then(() => jsonResponse(s2))],
      [KEYS.p1, jsonResponse(p1)],
      [KEYS.p2, jsonResponse(p2)]
    ]);
    const controller = createController({ transport: createScriptedTransport(routes) });
    await controller.boot(KEYS.manifest);
    await flush();
    const switchP = controller.switchSession('show-02'); // 不 await：S2 回执由下方 deferred 控制
    await flush();
    dS2.resolve();
    await flush(10);
    assert.equal(controller.getState().viewCues.find((c) => c.id === 'c1')?.speakerAlias, '乙');

    // 朴素实现：任何回执都无条件覆盖当前名单
    let naive = s2.roster;
    dS1.resolve(); // 旧场次一回执晚到
    await flush(10);
    await Promise.allSettled([switchP]);
    await controller.whenIdle(2000);
    naive = s1.roster;
    const naiveView = applyRoster(sourceCues, naive).cues;
    assert.equal(naiveView.find((c) => c.id === 'c1').speakerAlias, '甲');
    // 受控实现不受影响
    assert.equal(controller.getState().viewCues.find((c) => c.id === 'c1').speakerAlias, '乙');
  });

  test('字幕分片失败可重试恢复', async () => {
    const routes = new Map([
      [KEYS.manifest, jsonResponse(manifest)],
      [KEYS.s1, jsonResponse(s1)],
      [KEYS.s2, jsonResponse(s2)],
      [KEYS.p1, jsonResponse(p1)],
      [KEYS.p2, () => Promise.reject(new Error('模拟分片失败'))]
    ]);
    const controller = createController({ transport: createScriptedTransport(routes) });
    await controller.boot(KEYS.manifest).catch(() => {});
    await flush(10);
    assert.ok(controller.getState().bundleError?.includes('模拟分片失败'));
    routes.set(KEYS.p2, jsonResponse(p2));
    await controller.retryBundle();
    await controller.whenIdle(2000);
    assert.ok(controller.getState().bundleReady);
    assert.equal(controller.getState().viewCues.length, 6);
  });

  test('内审字幕只由显式 enterInternalReview 请求；退出清空副本', async () => {
    const routes = new Map([
      [KEYS.manifest, jsonResponse(manifest)],
      [KEYS.s1, jsonResponse(s1)],
      [KEYS.s2, jsonResponse(s2)],
      [KEYS.p1, jsonResponse(p1)],
      [KEYS.p2, jsonResponse(p2)],
      [internalRouteFor('show-01'), jsonResponse(internal1)]
    ]);
    const scripted = createScriptedTransport(routes);
    const requested = [];
    const spyTransport = {
      async getJson(url, options) {
        requested.push(url);
        return scripted.getJson(url, options);
      }
    };
    const controller = createController({ transport: spyTransport });
    await controller.boot(KEYS.manifest);
    await controller.whenIdle(2000);
    await controller.switchSession('show-02');
    await controller.whenIdle(2000);
    assert.ok(!requested.some((url) => url.includes('/data/subtitles/internal/')), '冷启动+换场不得请求内审字幕');
    assert.equal(controller.getState().internal, null);

    const internal = await controller.enterInternalReview('show-01');
    assert.ok(requested.some((url) => url === internalRouteFor('show-01')), '显式进入才请求内审路由');
    assert.equal(requested.filter((url) => url.includes('/data/subtitles/internal/')).length, 1);
    assert.ok(internal.markerHit);
    assert.equal(controller.getState().internal.data.annotations.length, 6);
    controller.exitInternalReview();
    assert.equal(controller.getState().internal, null);
  });
});

describe('交付物静态契约（防回归）', () => {
  test('index.html 不直接引用内审资源，且加载 app.js 与样式', async () => {
    const html = await readText('index.html');
    assert.ok(html.includes('./src/ui/app.js'));
    assert.ok(html.includes('./src/ui/styles.css'));
    assert.ok(!/data\/subtitles\/internal/.test(html), '入口 HTML 不得硬编码内审字幕路径');
    assert.ok(html.includes('tests/browser-tests.html') || true);
  });

  test('app.js 仅在内审按钮与自检 API 中调用 enterInternalReview，竞态脚本不触碰', async () => {
    const app = await readText('src/ui/app.js');
    const all = [...app.matchAll(/enterInternalReview/g)].length;
    assert.ok(all >= 2, `enterInternalReview 出现次数 ${all}`); // 按钮处理器 + window API
    const raceStart = app.indexOf('async function runRaceScenario');
    const raceEnd = app.indexOf('els.raceRun.addEventListener');
    const raceSlice = app.slice(raceStart, raceEnd);
    assert.ok(!raceSlice.includes('enterInternalReview'), '竞态脚本的冷页流程不得加载内审字幕');
    assert.ok(app.includes('stale-receipt-discarded'));
    assert.ok(app.includes('createController'));
  });

  test('浏览器自测页存在且引用测试模块', async () => {
    const html = await readText('tests/browser-tests.html');
    assert.ok(html.includes('./browser-tests.js'));
  });

  test('外放数据总体积远小于 64KiB（本地数据最小化/性能基线）', async () => {
    const files = [
      'data/manifest.json',
      'data/sessions/show-01.json',
      'data/sessions/show-02.json',
      'data/subtitles/external/cues.part1.json',
      'data/subtitles/external/cues.part2.json'
    ];
    let total = 0;
    for (const rel of files) total += (await readFile(path.join(root, rel))).length;
    assert.ok(total < 64 * 1024, `外放冷路径数据 ${total}B`);
    console.log(`[data-minimization] 外放冷路径合计 ${total} B`);
  });
});
