// tests/browser-tests.js
// 浏览器内真实测试：与 Node 测试同一套契约，外加浏览器原生 Canvas 解码的 RGBA 逐点比对。
// 由 tests/browser-tests.html 以 module 方式加载（需经本地 HTTP 静态服务访问）。

import {
  parsePng,
  planPublicPng,
  minimizePng,
  findLeakedNeedles,
  classifyKeyword,
  readTextChunkText,
  crc32,
} from '../src/png-credit.js';
import { decodePngViaCanvas, compareRgba } from '../src/browser-canvas.js';

const logEl = document.getElementById('log');
const summaryEl = document.getElementById('summary');
const results = [];
let passed = 0;
let failed = 0;

function log(message, cls = '') {
  const line = document.createElement('div');
  if (cls) line.className = cls;
  line.textContent = message;
  logEl.appendChild(line);
}

function check(name, cond, detail = '') {
  results.push({ name, ok: Boolean(cond), detail: String(detail) });
  if (cond) {
    passed += 1;
    log(`  ✓ ${name}`, 'ok');
  } else {
    failed += 1;
    log(`  ✗ ${name}${detail ? ` — ${detail}` : ''}`, 'bad');
  }
}

async function inflateZlib(payload) {
  const stream = new Blob([payload]).stream().pipeThrough(new DecompressionStream('deflate'));
  const buffer = await new Response(stream).arrayBuffer();
  return new Uint8Array(buffer);
}

async function decodedTexts(bytes) {
  const parsed = parsePng(bytes);
  const entries = [];
  for (const chunk of parsed.chunks) {
    if (!chunk.isText) continue;
    entries.push({
      index: chunk.index,
      type: chunk.type,
      classification: chunk.textInfo?.classification ?? null,
      compressed: Boolean(chunk.textInfo?.compressed),
      text: await readTextChunkText(chunk, inflateZlib),
    });
  }
  return entries;
}

async function fetchBytes(rel) {
  const res = await fetch(`../${rel}`, { cache: 'no-store' });
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${rel}`);
  return new Uint8Array(await res.arrayBuffer());
}

function concatBytes(parts) {
  const total = parts.reduce((s, p) => s + p.length, 0);
  const out = new Uint8Array(total);
  let off = 0;
  for (const p of parts) { out.set(p, off); off += p.length; }
  return out;
}

function makeChunk(type, data) {
  const typeBytes = new TextEncoder().encode(type);
  const out = new Uint8Array(12 + data.length);
  const view = new DataView(out.buffer);
  view.setUint32(0, data.length);
  out.set(typeBytes, 4);
  out.set(data, 8);
  view.setUint32(8 + data.length, crc32(out, 4, 8 + data.length));
  return out;
}

async function main() {
  log('浏览器环境：' + navigator.userAgent, 'info');
  log(`DecompressionStream: ${typeof DecompressionStream}；Canvas 2D: ${typeof HTMLCanvasElement !== 'undefined'}`, 'info');

  const manifest = await (await fetch('../samples/manifest.json', { cache: 'no-store' })).json();
  const hero = await fetchBytes('samples/proof-24rev-927.png');
  const base = await fetchBytes('samples/sample-no-text.png');

  log('\n[1] 基础单元', 'info');
  check('CRC32 已知向量', crc32(new TextEncoder().encode('123456789')) === 0xcbf43926);
  check('classifyKeyword 大小写归一', classifyKeyword('CREDIT') === 'credit' && classifyKeyword('Review') === 'review');

  log('\n[2] 927 字节主样本结构', 'info');
  check('主样本精确 927 字节', hero.length === 927, `实际 ${hero.length}`);
  const parsedHero = parsePng(hero);
  const types = parsedHero.chunks.map((c) => c.type);
  check('前 5 块为 IHDR/PLTE/tRNS/IDAT/IDAT', JSON.stringify(types.slice(0, 5)) === JSON.stringify(['IHDR', 'PLTE', 'tRNS', 'IDAT', 'IDAT']), JSON.stringify(types.slice(0, 6)));
  check('IEND 位于末尾', types[types.length - 1] === 'IEND');
  check('IDAT 分两段', parsedHero.chunks.filter((c) => c.type === 'IDAT').length === 2);
  check('全部块 CRC 有效', parsedHero.chunks.every((c) => c.crcValid), parsedHero.warnings.join('; '));

  const credits = parsedHero.chunks.filter((c) => c.textInfo?.classification === 'credit');
  const reviews = parsedHero.chunks.filter((c) => c.textInfo?.classification === 'review');
  check('24 条 Credit 修订', credits.length === 24, `实际 ${credits.length}`);
  check('3 条 Review 批注', reviews.length === 3, `实际 ${reviews.length}`);

  const lastCredit = credits.at(-1);
  const lastText = await readTextChunkText(lastCredit, inflateZlib);
  check('最后 Credit 是压缩 iTXt 且解码为中文最终署名',
    lastCredit.type === 'iTXt' && lastCredit.textInfo.compressed === true && lastText === manifest.contract.lastCreditText,
    `type=${lastCredit.type} text=${lastText}`);
  check('最后 Credit 含中文字符', /[一-鿿]/.test(lastText));
  const firstChineseText = await readTextChunkText(credits[11], inflateZlib);
  check('第 12 条为较早中文 iTXt（历史）', firstChineseText === '校样署名r12·林安', firstChineseText);

  log('\n[3] 最小化尺寸契约与块保留', 'info');
  const plan = planPublicPng(hero);
  const s = plan.stats;
  check('publicLength === baseLength + lastCreditLength', s.sizeFormulaHolds && plan.output.length === manifest.contract.expectedHeroPublicLength,
    `public=${s.publicLength} expected=${manifest.contract.expectedHeroPublicLength} base=${s.baseLength} credit=${s.lastCreditLength}`);
  check('公开稿小于 927（历史/批注零下载增量）', plan.output.length < 927, `${plan.output.length} B`);
  const outParsed = parsePng(plan.output);
  check('公开稿块序列 = 图像块 + 最后 iTXt + IEND',
    JSON.stringify(outParsed.chunks.map((c) => c.type)) === JSON.stringify(['IHDR', 'PLTE', 'tRNS', 'IDAT', 'IDAT', 'iTXt', 'IEND']),
    JSON.stringify(outParsed.chunks.map((c) => c.type)));
  const outCredit = outParsed.chunks.find((c) => c.type === 'iTXt');
  const creditBytesSame = plan.output.subarray(outCredit.start, outCredit.end).every(
    (v, i) => v === hero[lastCredit.start + i],
  );
  check('保留 Credit 整块与原文件逐字节相同', creditBytesSame);
  const idatOriginal = parsedHero.chunks.filter((c) => c.type === 'IDAT');
  const idatPublic = outParsed.chunks.filter((c) => c.type === 'IDAT');
  let idatSame = idatPublic.length === 2;
  for (let i = 0; i < 2; i += 1) {
    for (let j = 0; j < idatPublic[i].serializedLength; j += 1) {
      if (plan.output[idatPublic[i].start + j] !== hero[idatOriginal[i].start + j]) idatSame = false;
    }
  }
  check('两段 IDAT 逐字节保留', idatSame);

  log('\n[4] 数据最小化泄漏扫描', 'info');
  const leaks = findLeakedNeedles(plan.output, manifest.samples[0].forbiddenInPublic);
  check('禁用串字节扫描无泄漏', leaks.length === 0, JSON.stringify(leaks));
  const outTexts = await decodedTexts(plan.output);
  check('公开稿仅 1 条文字且为最终 Credit', outTexts.length === 1 && outTexts[0].text === manifest.contract.lastCreditText,
    JSON.stringify(outTexts.map((t) => t.text)));

  log('\n[5] 浏览器 Canvas 解码 RGBA 逐点比对（题面核心验收）', 'info');
  const t0 = performance.now();
  const decOrig = await decodePngViaCanvas(hero);
  const decPub = await decodePngViaCanvas(plan.output);
  const canvasMs = performance.now() - t0;
  check('浏览器解码尺寸为 8×8', decOrig.width === 8 && decOrig.height === 8, `${decOrig.width}×${decOrig.height}`);
  const cmp = compareRgba(decOrig.rgba, decPub.rgba, { width: 8, height: 8 });
  check('Canvas RGBA 256 分量（64 像素）逐点等同（原稿 vs 公开稿）', cmp.identical,
    cmp.firstMismatch ? JSON.stringify(cmp.firstMismatch) : `mismatchedPixels=${cmp.mismatchedPixels}; channelsCompared=${cmp.channelsCompared}`);
  check('三档 alpha 均被浏览器解码（0 / 128 / 255）',
    JSON.stringify(cmp.alphaTiersOriginal) === JSON.stringify([0, 128, 255]),
    JSON.stringify(cmp.alphaTiersOriginal));
  log(`  info: Canvas 解码两份 8×8 PNG 耗时 ${canvasMs.toFixed(2)} ms；RGBA 比较 ${cmp.channelsCompared} 通道`, 'info');

  // 与生成器期望 RGBA 对照：alpha 必须严格一致；alpha>0 的 RGB 允许 ±1 舍入
  // （Canvas 内部预乘/反预乘在半透明像素上可能有 1 级取整；严格逐点对照由
  // Node 参考解码器 tests/reference-decode.mjs 与上面的原稿/公开稿等同性承担）。
  const expected = manifest.image.expectedRgba;
  let expectedMismatches = 0;
  let expectedFirst = null;
  for (let p = 0; p < 64; p += 1) {
    const e = expected[p];
    const g = [decOrig.rgba[p * 4], decOrig.rgba[p * 4 + 1], decOrig.rgba[p * 4 + 2], decOrig.rgba[p * 4 + 3]];
    if (g[3] !== e[3]) { expectedMismatches += 1; if (!expectedFirst) expectedFirst = { p, ch: 3, expected: e[3], got: g[3] }; }
    if (e[3] > 0) {
      for (let ch = 0; ch < 3; ch += 1) {
        if (Math.abs(g[ch] - e[ch]) > 1) {
          expectedMismatches += 1;
          if (!expectedFirst) expectedFirst = { p, ch, expected: e[ch], got: g[ch] };
        }
      }
    }
  }
  check('Canvas 解码与合成期望一致（alpha 严格；非透明 RGB 容差 ±1）',
    expectedMismatches === 0, JSON.stringify(expectedFirst));

  log('\n[6] 全部边界样例（含 Canvas 像素比对）', 'info');
  for (const spec of manifest.samples.slice(1)) {
    const bytes = await fetchBytes(spec.file);
    const p = planPublicPng(bytes);
    check(`[${spec.role}] 尺寸公式`, p.output.length === spec.expectedPublicLength,
      `${p.output.length} vs ${spec.expectedPublicLength}`);
    const dA = await decodePngViaCanvas(bytes);
    const dB = await decodePngViaCanvas(p.output);
    const c = compareRgba(dA.rgba, dB.rgba, { width: manifest.image.width, height: manifest.image.height });
    check(`[${spec.role}] Canvas RGBA 逐点等同`, c.identical, c.firstMismatch ? JSON.stringify(c.firstMismatch) : '');
    if (spec.expectByteIdenticalAfterMinimize) {
      const same = p.output.length === bytes.length && p.output.every((v, i) => v === bytes[i]);
      check(`[${spec.role}] 幂等/原样输出`, same);
    }
  }

  log('\n[7] 防御性篡改（浏览器侧核心逻辑）', 'info');
  const tamperedReview = new Uint8Array(hero);
  const reviewChunk = parsedHero.chunks.find((c) => c.textInfo?.classification === 'review');
  tamperedReview[reviewChunk.dataOffset + reviewChunk.dataLength - 1] ^= 0xff;
  const planTampered = planPublicPng(tamperedReview);
  check('删除目标块 CRC 损坏不影响重组契约', planTampered.output.length === manifest.contract.expectedHeroPublicLength);
  const tamperedCredit = new Uint8Array(hero);
  tamperedCredit[lastCredit.dataOffset + lastCredit.dataLength - 1] ^= 0xff;
  let threw = false;
  try { planPublicPng(tamperedCredit); } catch (e) { threw = /CRC/.test(e.message); }
  check('保留 Credit CRC 损坏时拒绝生成', threw);
  check('非 PNG 输入抛错', (() => { try { planPublicPng(new Uint8Array([1, 2, 3])); return false; } catch { return true; } })());

  log('\n[8] 性能', 'info');
  const t1 = performance.now();
  for (let i = 0; i < 100; i += 1) planPublicPng(hero);
  const avg = (performance.now() - t1) / 100;
  check('927B 样本平均重组 < 50ms', avg < 50, `${avg.toFixed(3)} ms`);

  // 2200 块压力
  const preIend = base.subarray(0, base.length - 12);
  const NUL = String.fromCharCode(0);
  const parts = [preIend];
  const N = 2000;
  for (let i = 1; i <= N; i += 1) {
    parts.push(makeChunk('tEXt', new TextEncoder().encode(`Credit${NUL}stress-r${i}`)));
    if (i % 100 === 0) parts.push(makeChunk('tEXt', new TextEncoder().encode(`Review${NUL}stress-review-${i}`)));
  }
  parts.push(makeChunk('IEND', new Uint8Array(0)));
  const big = concatBytes(parts);
  const t2 = performance.now();
  const bigPlan = planPublicPng(big);
  const bigMs = performance.now() - t2;
  check('2200 文字块压力：选中最后 Credit 且 < 1s',
    bigPlan.stats.creditRevisionCount === N && bigPlan.lastCredit.textInfo.text === `stress-r${N}` && bigMs < 1000,
    `${bigMs.toFixed(1)} ms`);
  log(`  info: 压力样本 ${big.length} B，耗时 ${bigMs.toFixed(2)} ms`, 'info');

  // 幂等
  const once = planPublicPng(hero).output;
  const twice = minimizePng(once);
  check('公开稿二次最小化字节不变', once.every((v, i) => v === twice[i]) && once.length === twice.length);

  finish();
}

function finish() {
  const status = failed === 0 ? 'pass' : 'fail';
  summaryEl.className = status;
  summaryEl.textContent = `${status === 'pass' ? '✅ 全部通过' : '❌ 存在失败'}：${passed} 通过 / ${failed} 失败`;
  document.documentElement.dataset.browserTests = status;
  window.__BROWSER_TEST_RESULT__ = { status, passed, failed, results };
  document.title = `浏览器核验 ${status.toUpperCase()} ${passed}/${passed + failed}`;
  log(`\n汇总：${passed} 通过，${failed} 失败`, failed ? 'bad' : 'ok');
}

main().catch((err) => {
  console.error(err);
  summaryEl.className = 'fail';
  summaryEl.textContent = '❌ 测试运行器异常：' + err.message;
  document.documentElement.dataset.browserTests = 'error';
  window.__BROWSER_TEST_RESULT__ = { status: 'error', error: String(err && err.stack || err) };
  log('运行器异常：' + (err && err.stack ? err.stack : err), 'bad');
});
