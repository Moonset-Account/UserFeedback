// src/app.js — 浏览器入口交互：载入样例/本地文件 → 解析重组 → Canvas 核验 → 下载。
// 所有数据只在本机内存中处理；唯一的网络请求是同源加载 samples/ 下的合成样例。

import {
  parsePng,
  planPublicPng,
  findLeakedNeedles,
  readTextChunkText,
} from './png-credit.js';
import { decodePngViaCanvas, compareRgba, paintRgba } from './browser-canvas.js';

const $ = (id) => document.getElementById(id);

const ROLE_LABELS = {
  'hero-24-revisions-with-reviews': '★ 927B 主样本：24 次修订 + 3 条 Review',
  'base-image-without-text-chunks': '无文字块原图（base）',
  'single-plain-credit': '单条 tEXt 普通署名',
  'credit-followed-by-review': 'Credit 之后还有 Review',
  'single-uncompressed-itxt-chinese': '未压缩 iTXt 中文署名',
  'lowercase-credit-keyword': '小写 credit 关键字边界',
};

const COLOR_TYPE_LABEL = {
  0: '灰度', 2: 'RGB', 3: '索引色（PLTE+ tRNS）', 4: '灰度+Alpha', 6: 'RGBA',
};

let manifest = null;
let currentDownload = null; // { name, bytes }
let objectUrl = null;
let activeSampleRole = null;

/* ---------------- 浏览器端 zlib 解压（用于展示压缩署名文本） ---------------- */

async function inflateZlib(payload) {
  const stream = new Blob([payload]).stream().pipeThrough(new DecompressionStream('deflate'));
  const buffer = await new Response(stream).arrayBuffer();
  return new Uint8Array(buffer);
}

function showBanner(message, kind = 'error') {
  const el = $('load-banner');
  el.hidden = false;
  el.className = `banner ${kind}`;
  el.textContent = message;
}

function clearBanner() {
  const el = $('load-banner');
  el.hidden = true;
  el.textContent = '';
}

/* ---------------- 初始化与样例按钮 ---------------- */

async function init() {
  wireFileInput();
  wireDropzone();
  $('reload-hero-btn').addEventListener('click', () => {
    const heroSpec = manifest?.samples?.[0];
    if (heroSpec) loadSample(heroSpec);
    else window.location.reload();
  });
  $('download-btn').addEventListener('click', onDownload);

  try {
    const res = await fetch('samples/manifest.json', { cache: 'no-store' });
    if (!res.ok) throw new Error(`manifest HTTP ${res.status}`);
    manifest = await res.json();
    renderSampleButtons();
    await loadSample(manifest.samples[0]); // 默认载入 927 字节主样本
  } catch (err) {
    // 兜底：服务端尚无落盘样例（未运行 tools/generate-samples.py）时，
    // 在浏览器内用同一结构契约合成主样本，保证入口开箱可用。
    try {
      const factory = await import('./sample-factory.js');
      manifest = await factory.buildBrowserManifest();
      renderSampleButtons();
      showBanner(
        '未找到 samples/manifest.json，已在浏览器内本地合成 927 字节主样本作为兜底演示。' +
        '完整测试与全部边界样例请运行 `python3 tools/generate-samples.py` 后执行 `bash tools/run-checks.sh`。',
        'info',
      );
      await loadSample(manifest.samples[0]);
    } catch (factoryErr) {
      showBanner(
        '未能加载合成样例：' + err.message + `；浏览器兜底工厂也失败：${factoryErr.message}。` +
        '请在工作区运行 `python3 tools/generate-samples.py`，并用 `python3 -m http.server 8123` 后访问 http://127.0.0.1:8123/。你仍可直接拖入或选择自己的 PNG 进行本地处理。',
        'error',
      );
      document.body.dataset.appReady = 'true';
    }
  }
}

function renderSampleButtons() {
  const row = $('sample-row');
  // 保留“合成样例：”标签，移除旧按钮
  row.querySelectorAll('.sample-btn').forEach((b) => b.remove());
  for (const spec of manifest.samples) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'sample-btn' + (spec.role === 'hero-24-revisions-with-reviews' ? ' primary' : '');
    btn.dataset.role = spec.role;
    btn.textContent = ROLE_LABELS[spec.role] || spec.role;
    btn.title = `${spec.file} · ${spec.bytes} 字节`;
    btn.addEventListener('click', () => loadSample(spec));
    row.appendChild(btn);
  }
}

async function loadSample(spec) {
  setActiveSample(spec.role);
  try {
    const bytes = spec.__bytes
      ? spec.__bytes
      : new Uint8Array(await (await fetch(spec.file, { cache: 'no-store' })).arrayBuffer());
    await processFile(spec.file.split('/').pop(), bytes, { sampleSpec: spec });
  } catch (err) {
    showBanner(`载入样例 ${spec.file} 失败：${err.message}`);
  }
}

function setActiveSample(role) {
  activeSampleRole = role;
  document.querySelectorAll('.sample-btn').forEach((b) => {
    b.setAttribute('aria-pressed', b.dataset.role === role ? 'true' : 'false');
  });
}

/* ---------------- 文件选择 / 拖放 ---------------- */

function wireFileInput() {
  const input = $('file-input');
  input.addEventListener('change', () => {
    const file = input.files?.[0];
    if (file) readLocalFile(file);
    input.value = ''; // 允许再次选择同一文件
  });
  $('pick-link').addEventListener('click', () => $('file-input').click());
}

function wireDropzone() {
  const dz = $('dropzone');
  dz.addEventListener('click', (e) => {
    if (e.target.closest('#pick-link')) return;
    $('file-input').click();
  });
  dz.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      $('file-input').click();
    }
  });
  ['dragenter', 'dragover'].forEach((evt) => dz.addEventListener(evt, (e) => {
    e.preventDefault();
    dz.classList.add('dragover');
  }));
  ['dragleave', 'drop'].forEach((evt) => dz.addEventListener(evt, (e) => {
    e.preventDefault();
    dz.classList.remove('dragover');
  }));
  dz.addEventListener('drop', (e) => {
    const file = e.dataTransfer?.files?.[0];
    if (file) readLocalFile(file);
  });
  // 阻止浏览器在拖到区域外时直接打开文件
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => e.preventDefault());
}

async function readLocalFile(file) {
  clearBanner();
  if (!/\.png$/i.test(file.name) && file.type !== 'image/png') {
    showBanner(`“${file.name}” 不是 PNG（type=${file.type || '未知'}）。请选择 PNG 文件。`);
    return;
  }
  try {
    const buffer = await file.arrayBuffer();
    setActiveSample(null);
    await processFile(file.name, new Uint8Array(buffer), { sampleSpec: findSpecByName(file.name) });
  } catch (err) {
    showBanner(`读取文件失败：${err.message}`);
  }
}

function findSpecByName(name) {
  if (!manifest) return null;
  const base = name.split('/').pop();
  return manifest.samples.find((s) => s.file.split('/').pop() === base) || null;
}

/* ---------------- 主处理与核验 ---------------- */

async function processFile(name, bytes, { sampleSpec = null } = {}) {
  $('verify-status').textContent = '核验中…';
  $('report-card').hidden = false;
  $('result-card').hidden = false;

  let plan;
  try {
    plan = planPublicPng(bytes);
  } catch (err) {
    renderFatalError(name, bytes, err);
    return;
  }

  const parsed = plan.parsed;
  const textChunks = parsed.chunks.filter((c) => c.isText);

  // 解压/解码全部文字块（失败不阻断重组）
  const textById = new Map();
  await Promise.all(textChunks.map(async (chunk) => {
    try {
      textById.set(chunk.index, await readTextChunkText(chunk, inflateZlib));
    } catch {
      textById.set(chunk.index, null);
    }
  }));

  renderFileMeta(name, bytes, parsed, plan);
  renderChunkStrip(parsed, plan);
  renderTimeline(parsed, plan, textById, sampleSpec);
  renderFormula(plan.stats);

  // 浏览器 Canvas 像素核验（核心验收）
  let canvasReport = null;
  try {
    const [decOrig, decPub] = await Promise.all([
      decodePngViaCanvas(bytes),
      decodePngViaCanvas(plan.output),
    ]);
    const cmp = compareRgba(decOrig.rgba, decPub.rgba, { width: decOrig.width, height: decOrig.height });
    canvasReport = { decOrig, decPub, cmp };
    paintPreviews(decOrig, decPub, cmp);
  } catch (err) {
    renderChecklist([
      { ok: false, label: '浏览器 Canvas 解码核验', detail: err.message },
    ]);
    $('verify-status').textContent = '❌ 浏览器解码失败';
    document.body.dataset.verification = 'failed';
    document.body.dataset.appReady = 'true';
    return;
  }

  const checks = buildChecks({ name, bytes, plan, parsed, sampleSpec, textById, canvasReport });
  renderChecklist(checks);

  const allPass = checks.every((c) => c.ok);
  $('verify-status').textContent = allPass ? '✅ 全部核验通过' : '⚠️ 存在未通过项（见清单）';
  document.body.dataset.verification = allPass ? 'passed' : 'failed';
  document.body.dataset.appReady = 'true';

  // 准备下载
  if (objectUrl) URL.revokeObjectURL(objectUrl);
  const blob = new Blob([plan.output], { type: 'image/png' });
  objectUrl = URL.createObjectURL(blob);
  const downloadName = name === 'proof-24rev-927.png'
    ? 'proof-public.png'
    : name.replace(/\.png$/i, '') + '-public.png';
  currentDownload = { name: downloadName, bytes: plan.output, url: objectUrl };
  const btn = $('download-btn');
  btn.disabled = false;
  $('download-note').textContent = `输出 ${plan.output.length} B → ${downloadName}`;
}

function buildChecks({ name, plan, parsed, sampleSpec, textById, canvasReport }) {
  const checks = [];
  const s = plan.stats;

  checks.push({
    ok: true,
    label: 'PNG 结构解析成功（签名 / IHDR / IEND 完整）',
    detail: parsed.ihdr
      ? `${parsed.ihdr.width}×${parsed.ihdr.height}，位深 ${parsed.ihdr.bitDepth}，颜色类型 ${parsed.ihdr.colorType}（${COLOR_TYPE_LABEL[parsed.ihdr.colorType] || '未知'}），IDAT ${parsed.chunks.filter((c) => c.type === 'IDAT').length} 段`
      : '未读到 IHDR',
  });

  const keptBadCrc = plan.keptChunks.filter((c) => !c.crcValid);
  checks.push({
    ok: keptBadCrc.length === 0,
    label: '所有保留块 CRC32 校验有效',
    detail: parsed.warnings.length
      ? `解析告警（含被删除块）：${parsed.warnings.slice(0, 3).join('；')}${parsed.warnings.length > 3 ? ' …' : ''}`
      : '全部块 CRC 一致',
  });

  const formulaOk = s.sizeFormulaHolds
    && (!sampleSpec || plan.output.length === sampleSpec.expectedPublicLength);
  checks.push({
    ok: formulaOk,
    label: '长度契约：公开稿 = 不含文字块原图 + 最后一条 Credit 块',
    detail: `原始 ${s.originalLength} = base ${s.baseLength} + 文字块等；公开稿 ${s.publicLength} = base ${s.baseLength} + Credit块 ${s.lastCreditLength}${sampleSpec ? `；清单期望 ${sampleSpec.expectedPublicLength}` : ''}`,
  });

  // 图像关键块逐字节保留
  const imageChunksOriginal = parsed.chunks.filter((c) => !c.isText);
  const imageChunksOutput = parsePng(plan.output).chunks.filter((c) => !c.isText);
  let imagePreserved = imageChunksOriginal.length === imageChunksOutput.length;
  if (imagePreserved) {
    for (let i = 0; i < imageChunksOriginal.length; i += 1) {
      const a = imageChunksOriginal[i];
      const b = imageChunksOutput[i];
      if (a.type !== b.type || a.serializedLength !== b.serializedLength) { imagePreserved = false; break; }
      for (let j = 0; j < a.serializedLength; j += 1) {
        if (plan.output[b.start + j] !== parsed.bytes[a.start + j]) { imagePreserved = false; break; }
      }
      if (!imagePreserved) break;
    }
  }
  checks.push({
    ok: imagePreserved,
    label: '图像块（IHDR/PLTE/tRNS/IDAT×段/IEND）逐字节未改动',
    detail: `非文字块 ${imageChunksOriginal.length} 个，输出中 ${imageChunksOutput.length} 个，按序逐字节比对`,
  });

  // Credit 选择
  if (plan.lastCredit) {
    const lastText = textById.get(plan.lastCredit.index);
    const hasChinese = lastText ? /[一-鿿]/.test(lastText) : false;
    checks.push({
      ok: true,
      label: `保留文档顺序中最后一条生效 Credit（#${plan.lastCredit.index} ${plan.lastCredit.type}，关键字 “${plan.lastCredit.textInfo.keyword}”）`,
      detail: `共识别 Credit ${s.creditRevisionCount} 条、Review ${s.reviewChunkCount} 条；保留块 ${s.lastCreditLength} B；解码文本：${(lastText || '（压缩文本未解压）').slice(0, 80)}${lastText && lastText.length > 80 ? '…' : ''}`,
    });
    if (plan.lastCredit.type === 'iTXt' && plan.lastCredit.textInfo.compressed) {
      checks.push({
        ok: Boolean(lastText),
        label: '压缩国际文字署名（iTXt + zlib）可正确解码，中文署名完整',
        detail: hasChinese ? '解码结果包含中文字符' : '未检测到中文字符（若样例本就不含中文可忽略）',
      });
    }
  } else {
    checks.push({
      ok: true,
      label: '未发现 Credit 块：已按白名单移除全部文字块，输出等于无文字原图',
      detail: `删除文字块 ${s.removedTextChunkCount} 个；输出 ${s.publicLength} B = base ${s.baseLength} B`,
    });
  }

  // 泄漏扫描
  const needles = buildLeakNeedles(plan, textById, sampleSpec);
  const leaks = findLeakedNeedles(plan.output, needles);
  checks.push({
    ok: leaks.length === 0,
    label: '数据最小化：历史署名与 Review 批注字节无残留',
    detail: leaks.length === 0
      ? `扫描 ${needles.length} 个特征串/字节序列，公开稿中均未命中；共删除 ${s.removedTextChunkCount} 个文字块（${s.removedBytes} B）`
      : `命中残留：${JSON.stringify(leaks.slice(0, 5))}`,
  });

  // Canvas RGBA 逐点
  const cmp = canvasReport.cmp;
  checks.push({
    ok: cmp.identical,
    label: '浏览器解码 RGBA 逐点等同于原稿（题面核心验收）',
    detail: `${cmp.width}×${cmp.height} = ${cmp.pixelsCompared} 像素 / ${cmp.channelsCompared} 个 RGBA 分量；不一致像素 ${cmp.mismatchedPixels}，分量差异 ${cmp.channelDifferences}，最大分量差 ${cmp.maxChannelDelta}`,
  });

  if (cmp.width === 8 && cmp.height === 8) {
    const tiers = cmp.alphaTiersOriginal;
    checks.push({
      ok: JSON.stringify(tiers) === JSON.stringify([0, 128, 255]),
      label: '三档透明度齐全（全透明 0 / 半透明 128 / 不透明 255）',
      detail: `浏览器解码 alpha 取值：[${tiers.join(', ')}]`,
    });
  }

  // 样例专属：与清单期望/最终文案一致
  if (sampleSpec?.lastCreditText && plan.lastCredit) {
    const lastText = textById.get(plan.lastCredit.index);
    checks.push({
      ok: lastText === sampleSpec.lastCreditText,
      label: '保留的 Credit 文案与合成清单记录的最后生效署名一致',
      detail: `期望：${sampleSpec.lastCreditText}`,
    });
  }

  return checks;
}

function buildLeakNeedles(plan, textById, sampleSpec) {
  const needles = [];
  if (sampleSpec?.forbiddenInPublic?.length) {
    needles.push(...sampleSpec.forbiddenInPublic); // 字符串 → UTF-8 字节
  }
  for (const chunk of plan.removedChunks) {
    // 优先用块内原始文本字节（tEXt=Latin-1，未压缩 iTXt=UTF-8），长度足够才扫描
    const raw = chunk.textInfo?.textBytes;
    if (raw && raw.length >= 6) needles.push(raw);
    // 压缩块用解码后的 UTF-8 文本做语义扫描
    const decoded = textById.get(chunk.index);
    if (decoded && decoded.length >= 6) needles.push(decoded);
  }
  return needles;
}

/* ---------------- 渲染 ---------------- */

function renderFatalError(name, bytes, err) {
  $('verify-status').textContent = '❌ 处理失败';
  document.body.dataset.verification = 'failed';
  document.body.dataset.appReady = 'true';
  $('formula').innerHTML = '';
  $('checklist').innerHTML = '';
  const li = document.createElement('li');
  li.className = 'check-item fail';
  li.innerHTML = '<span class="check-icon">!</span><span>无法安全重组该 PNG<span class="detail"></span></span>';
  li.querySelector('.detail').textContent = `${name}（${bytes.length} B）：${err.message}`;
  $('checklist').appendChild(li);
  $('download-btn').disabled = true;
  showBanner(`处理被拒绝：${err.message}。为保证公开稿可被正确解码，工具不会在结构/CRC 异常时强行输出。`);
}

function renderFileMeta(name, bytes, parsed, plan) {
  const ihdr = parsed.ihdr;
  const dims = ihdr ? `${ihdr.width} × ${ihdr.height}` : '未知';
  const color = ihdr ? `${ihdr.colorType}（${COLOR_TYPE_LABEL[ihdr.colorType] || '?'}）/ ${ihdr.bitDepth}bit` : '未知';
  const crcOk = parsed.chunks.every((c) => c.crcValid);
  const items = [
    ['文件名', name, false],
    ['文件大小', `${bytes.length} B`, true],
    ['图像尺寸', dims, true],
    ['颜色 / 位深', color, false],
    ['块数量', `${parsed.chunks.length}（文字 ${parsed.chunks.filter((c) => c.isText).length}）`, true],
    ['CRC 校验', crcOk ? '全部通过' : '存在告警（见时间线）', false],
  ];
  const meta = $('file-meta');
  meta.innerHTML = '';
  for (const [k, v, mono] of items) {
    const div = document.createElement('div');
    div.className = 'meta-item';
    const kEl = document.createElement('span'); kEl.className = 'k'; kEl.textContent = k;
    const vEl = document.createElement('span'); vEl.className = 'v' + (mono ? ' mono' : ''); vEl.textContent = v;
    div.append(kEl, vEl);
    meta.appendChild(div);
  }
  $('file-meta-hint').textContent = `选中：${name}`;
}

function chunkCategory(chunk, plan) {
  if (!chunk.isText) return 'img';
  if (plan.lastCredit && chunk.index === plan.lastCredit.index) return 'keep';
  if (chunk.textInfo?.classification === 'review') return 'review';
  if (chunk.textInfo?.classification === 'credit') return 'hist';
  return 'other';
}

function renderChunkStrip(parsed, plan) {
  const strip = $('chunk-strip');
  strip.innerHTML = '';
  for (const chunk of parsed.chunks) {
    const chip = document.createElement('span');
    const cat = chunkCategory(chunk, plan);
    chip.className = `chunk-chip ${cat}` + (chunk.crcValid ? '' : ' bad-crc');
    chip.textContent = chunk.type;
    chip.title = `#${chunk.index} ${chunk.type}｜数据 ${chunk.dataLength}B｜整块 ${chunk.serializedLength}B｜CRC ${chunk.crcValid ? 'OK' : 'BAD'}`;
    strip.appendChild(chip);
  }
}

function renderTimeline(parsed, plan, textById, sampleSpec) {
  const tl = $('timeline');
  tl.innerHTML = '';
  const textChunks = parsed.chunks.filter((c) => c.isText);
  const timelineMeta = sampleSpec && manifest?.timeline ? manifest.timeline : null;

  textChunks.forEach((chunk, textOrdinal) => {
    const cat = chunkCategory(chunk, plan);
    const row = document.createElement('div');
    row.className = 'tl-row' + (cat === 'keep' ? ' is-keep' : cat === 'review' ? ' is-review' : '');

    const order = document.createElement('div');
    order.className = 'tl-order';
    const metaEntry = timelineMeta?.[textOrdinal];
    order.textContent = metaEntry?.revision ? `R${String(metaEntry.revision).padStart(2, '0')}`
      : metaEntry?.review ? `RV${metaEntry.review}`
      : `T${String(textOrdinal + 1).padStart(2, '0')}`;

    const typeCol = document.createElement('div');
    typeCol.className = 'tl-type';
    const pill = document.createElement('span');
    pill.className = 'type-pill';
    pill.textContent = chunk.type + (chunk.textInfo?.compressed ? ' · zlib' : '');
    typeCol.appendChild(pill);

    const rolePill = document.createElement('span');
    rolePill.className = 'role-pill';
    if (cat === 'keep') { rolePill.className += ' role-keep'; rolePill.textContent = '保留 · 最后生效 Credit'; }
    else if (cat === 'hist') { rolePill.className += ' role-hist'; rolePill.textContent = '历史 Credit · 删除'; }
    else if (cat === 'review') { rolePill.className += ' role-review'; rolePill.textContent = 'Review 内部批注 · 删除'; }
    else { rolePill.className += ' role-other'; rolePill.textContent = '其他文字块 · 删除'; }
    typeCol.appendChild(rolePill);

    const body = document.createElement('div');
    body.className = 'tl-body';
    const kw = document.createElement('div');
    kw.className = 'tl-keyword';
    const lang = chunk.textInfo?.languageTag ? ` · lang=${chunk.textInfo.languageTag}` : '';
    kw.textContent = `keyword: ${chunk.textInfo?.keyword ?? '(无法解析)'}${lang}`;
    body.appendChild(kw);

    const text = document.createElement('p');
    text.className = 'tl-text';
    const decoded = textById.get(chunk.index);
    text.textContent = decoded != null
      ? decoded
      : (chunk.textParseError ? `⚠ 解析失败：${chunk.textParseError}` : '（压缩文字，当前环境无法解压显示；块字节仍原样处理）');
    body.appendChild(text);

    const note = metaEntry?.note;
    if (note) {
      const noteEl = document.createElement('p');
      noteEl.className = 'tl-note';
      noteEl.textContent = note;
      body.appendChild(noteEl);
    }

    const len = document.createElement('div');
    len.className = 'tl-len';
    len.textContent = `${chunk.serializedLength} B`;
    len.title = `整块序列化长度（长度字段+类型+数据+CRC）；数据 ${chunk.dataLength} B`;

    row.append(order, typeCol, body, len);
    tl.appendChild(row);
  });
}

function renderFormula(s) {
  const el = $('formula');
  el.innerHTML = `
    <div class="formula-cell"><span class="k">原始文件</span><span class="v">${s.originalLength} B</span></div>
    <div class="formula-cell"><span class="k">不含文字块的同一原图 base</span><span class="v">${s.baseLength} B</span></div>
    <div class="formula-cell accent"><span class="k">最后一条有效 Credit 块</span><span class="v">${s.lastCreditLength} B</span></div>
    <div class="formula-cell good"><span class="k">公开稿（允许的最大/实际长度）</span><span class="v">${s.publicLength} B</span></div>
    <div class="formula-eq ${s.sizeFormulaHolds ? '' : 'bad'}">
      核验式：${s.baseLength} + ${s.lastCreditLength} = <strong>${s.expectedPublicLength}</strong> B
      ｜实际输出 <strong>${s.publicLength}</strong> B
      ｜删除历史/批注块合计 ${s.removedBytes} B（${s.removedTextChunkCount} 块）
      ${s.sizeFormulaHolds ? '✓ 等式成立' : '✗ 等式不成立'}
    </div>`;
}

function renderChecklist(checks) {
  const ul = $('checklist');
  ul.innerHTML = '';
  for (const c of checks) {
    const li = document.createElement('li');
    li.className = 'check-item ' + (c.ok ? 'pass' : 'fail');
    const icon = document.createElement('span');
    icon.className = 'check-icon';
    icon.textContent = c.ok ? '✓' : '✕';
    const span = document.createElement('span');
    span.textContent = c.label;
    if (c.detail) {
      const d = document.createElement('span');
      d.className = 'detail';
      d.textContent = c.detail;
      span.appendChild(d);
    }
    li.append(icon, span);
    ul.appendChild(li);
  }
}

function paintPreviews(decOrig, decPub, cmp) {
  const scale = 20; // 8×8 → 160×160 整数放大
  paintRgba($('canvas-orig'), decOrig.rgba, decOrig.width, decOrig.height, scale);
  paintRgba($('canvas-public'), decPub.rgba, decPub.width, decPub.height, scale);

  // 差异图：不一致像素用品红，其余透明
  const diff = new Uint8ClampedArray(decOrig.rgba.length);
  for (let p = 0; p < decOrig.width * decOrig.height; p += 1) {
    const b = p * 4;
    let different = false;
    for (let ch = 0; ch < 4; ch += 1) {
      if (decOrig.rgba[b + ch] !== decPub.rgba[b + ch]) { different = true; break; }
    }
    if (different) diff.set([255, 0, 255, 255], b);
  }
  paintRgba($('canvas-diff'), diff, decOrig.width, decOrig.height, scale);

  $('orig-dims').textContent = `（${decOrig.width}×${decOrig.height}）`;
  $('orig-alpha').textContent = `alpha 取值：[${cmp.alphaTiersOriginal.join(', ')}]`;
  $('pub-alpha').textContent = `alpha 取值：[${cmp.alphaTiersPublic.join(', ')}]`;
  $('diff-meta').textContent = cmp.identical
    ? `0 个差异像素 / ${cmp.pixelsCompared} 像素 —— RGBA 逐点等同`
    : `${cmp.mismatchedPixels} 个差异像素，最大通道差 ${cmp.maxChannelDelta}`;
}

function onDownload() {
  if (!currentDownload) return;
  const a = document.createElement('a');
  a.href = currentDownload.url;
  a.download = currentDownload.name;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

init();
