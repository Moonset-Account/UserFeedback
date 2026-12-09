/**
 * 浏览器端真实核验：在真实页面 DOM + Canvas 上跑 24/37 场景、
 * 计数重建、逐像素核验导出校准角，并把结果渲染到 #selftestReport。
 * 由 index.html?selftest=1 自动执行，或由“运行全部核验”按钮触发。
 */

import {
  PLATE_SIZES,
  EXPORT_SCALES,
  CALIBRATION_COLOR,
  physicalDimensions,
  buildPatrolRecords,
  changeAfterFor,
  computeStageGeometry,
  calibrationStageRect,
  rectInsideStage,
} from './plate-core.js';
import { assertCalibrationRectPixels, samplePixel, colorDistance } from './plate-render.js';

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export async function runBrowserSelfTests(api) {
  const checks = [];
  const check = (name, fn) => {
    try {
      const detail = fn();
      if (detail && typeof detail.then === 'function') {
        return detail.then((d) => checks.push({ name, ok: true, detail: d ?? '' }))
          .catch((err) => checks.push({ name, ok: false, detail: String(err && err.stack || err) }));
      }
      checks.push({ name, ok: true, detail: detail ?? '' });
    } catch (err) {
      checks.push({ name, ok: false, detail: String(err && err.stack || err) });
    }
  };

  const $ = (id) => document.getElementById(id);
  const expectedDims = [
    [31, 17, 1.25, 39, 21], [31, 17, 1.5, 47, 26], [31, 17, 2, 62, 34],
    [36, 15, 1.25, 45, 19], [36, 15, 1.5, 54, 23], [36, 15, 2, 72, 30],
  ];

  // ---- 1. 纯规则在浏览器里同样成立（与 Node 测试同源） ----
  check('物理尺寸矩阵：6 组 尺寸×倍率 取整正确', () => {
    const bad = expectedDims.filter(([w, h, s, ew, eh]) => {
      const d = physicalDimensions(w, h, s);
      return d.width !== ew || d.height !== eh;
    });
    if (bad.length) throw new Error(`不匹配: ${JSON.stringify(bad)}`);
    return '31×17@1.25=39×21 … 36×15@2=72×30 全部一致';
  });

  check('24/37 序列：长度、中点、四分之一网格、小数种类', () => {
    const r24 = buildPatrolRecords(24);
    const r37 = buildPatrolRecords(37);
    if (r24.length !== 24 || r37.length !== 37) throw new Error('记录数错误');
    if (changeAfterFor(24) !== 12 || changeAfterFor(37) !== 18) throw new Error('中点错误');
    for (const r of [...r24, ...r37]) {
      if (Math.abs(r.xPx * 4 - Math.round(r.xPx * 4)) > 1e-9) throw new Error(`非网格位移 ${r.xPx}`);
    }
    const frac = new Set(r24.map((r) => ((r.xQ % 4) + 4) % 4));
    if (![1, 2, 3].every((q) => frac.has(q))) throw new Error('缺少 .25/.5/.75 偏移');
    return '24 条（中点 12）+ 37 条（中点 18）均在 1/4px 网格，含 .25/.5/.75';
  });

  // ---- 2. 页面初始出现：31×17 表面构建一次 ----
  await check('初次出现：缓存库中恰有 31×17 表面且已挂载', () => {
    const lib = api.library;
    if (lib.buildCount < 1 || lib.builds[0].key !== '31×17') {
      throw new Error(`构建事件异常: ${JSON.stringify(lib.builds)}`);
    }
    const entry = lib.cache.get('31×17');
    if (!entry.canvas.isConnected) throw new Error('31×17 canvas 未挂载到 DOM');
    if ($('buildCount').textContent.trim() !== String(lib.buildCount)) {
      throw new Error('计数面板与库不一致');
    }
    return `builds=${lib.buildCount}，canvas=${entry.canvas.width}×${entry.canvas.height}  backing`;
  });

  // ---- 3. 跑题面 canonical 24 次平移（即时模式） ----
  const run24 = await api.runScenario({ total: 24, instant: true });
  await check('24 次平移全部执行：move 写入 24 次、表格 24 行', () => {
    if (run24.total !== 24 || run24.translations !== 24 || run24.transformWrites !== 24) {
      throw new Error(`run24 统计异常 ${JSON.stringify({ t: run24.translations, w: run24.transformWrites })}`);
    }
    const rows = $('recordTableBody').querySelectorAll('tr');
    if (rows.length !== 24) throw new Error(`记录表行数 ${rows.length} != 24`);
    if ($('translationCount').textContent.trim() !== '24') throw new Error('平移计数面板未更新');
    return `translations=${run24.translations}, transformWrites=${run24.transformWrites}`;
  });

  await check('核心预算：初次出现 + 一次尺寸改变，底片重建重绘恰为 2 次', () => {
    const lib = api.library;
    if (lib.buildCount !== 2) throw new Error(`buildCount=${lib.buildCount}，期望 2`);
    const keys = lib.builds.map((b) => b.key).join(' -> ');
    if (keys !== '31×17 -> 36×15') throw new Error(`构建顺序/尺寸异常: ${keys}`);
    if (api.paintStats.platePaintCalls !== 2) {
      throw new Error(`platePaintCalls=${api.paintStats.platePaintCalls}`);
    }
    if ($('buildCount').textContent.trim() !== '2') throw new Error('大计数未显示 2');
    if ($('buildBadge').dataset.state !== 'pass') throw new Error('预算徽章未通过');
    return `实际构建事件：${keys}；每次平移只写 transform，不触发绘制`;
  });

  // ---- 4. 切换 37 次平移：复用缓存，重建次数不增加 ----
  const paintsBefore37 = api.paintStats.platePaintCalls;
  const buildsBefore37 = api.library.buildCount;
  const run37 = await api.runScenario({ total: 37, instant: true });
  await check('切换 37 次平移：37 次移动正确，且零新增底片重建', () => {
    if (run37.translations !== 37 || run37.transformWrites !== 37) {
      throw new Error(`run37 统计异常`);
    }
    if (api.library.buildCount !== buildsBefore37) {
      throw new Error(`37 场景新增构建: ${buildsBefore37} -> ${api.library.buildCount}`);
    }
    if (api.paintStats.platePaintCalls !== paintsBefore37) {
      throw new Error('37 场景触发了底片重绘');
    }
    const transform = $('motion').style.transform;
    if (!/translate3d\(-0\.5px/.test(transform)) {
      throw new Error(`终点 transform 异常: ${transform}`);
    }
    if ($('translationCount').textContent.trim() !== '37') throw new Error('计数面板未显示 37');
    return `37 次平移终点 ${run37.records.at(-1).xPx}px；构建总数仍为 ${api.library.buildCount}`;
  });

  // ---- 5. 全量边角包含核验（24 与 37 的每一条记录） ----
  await check('完整边角：24+37 共 61 条记录的校准角矩形均在舞台内', () => {
    let checked = 0;
    for (const total of [24, 37]) {
      const records = buildPatrolRecords(total);
      const geo = computeStageGeometry(records);
      for (const r of records) {
        const patch = calibrationStageRect(r, geo);
        if (!rectInsideStage(patch, geo)) {
          throw new Error(`total=${total} #${r.index} 校准角越界 ${JSON.stringify(patch)}`);
        }
        checked += 1;
      }
    }
    const stage = $('stage');
    const geo37 = computeStageGeometry(buildPatrolRecords(37));
    if (stage.style.width !== `${geo37.width}px` || stage.style.height !== `${geo37.height}px`) {
      throw new Error(`舞台尺寸未按 37 序列几何设置: ${stage.style.width}×${stage.style.height}`);
    }
    return `核验 ${checked} 个校准角位置；37 舞台几何 ${geo37.width}×${geo37.height}`;
  });

  // ---- 6. 屏幕缓存底片的校准色像素可读 ----
  await check('屏幕底片右下角校准色：两个尺寸表面采样均为校准洋红', () => {
    const results = [];
    for (const size of [PLATE_SIZES.initial, PLATE_SIZES.resized]) {
      const entry = api.library.get(size);
      const rect = api.core.calibrationCssRect(size.width, size.height);
      const sx = entry.canvas.width / size.width;
      const sy = entry.canvas.height / size.height;
      const cx = Math.round((rect.x + rect.w / 2) * sx);
      const cy = Math.round((rect.y + rect.h / 2) * sy);
      const px = samplePixel(entry.canvas, cx, cy);
      const dist = colorDistance(px);
      if (px.a !== 255 || dist > 12) {
        throw new Error(`${size.label} 采样异常 @(${cx},${cy}): ${JSON.stringify(px)} Δ=${dist}`);
      }
      results.push(`${size.width}×${size.height}: rgb(${px.r},${px.g},${px.b}) Δ=${dist}`);
    }
    return results.join('；');
  });

  // ---- 7. 导出矩阵：真实物理画布尺寸 + 校准矩形逐像素全等 ----
  const exportRows = api.verifyAllExports();
  await check('导出矩阵：6 个 尺寸×倍率 物理尺寸正确且校准块逐像素为 #FF00FF', () => {
    if (exportRows.length !== 6) throw new Error(`导出核验行数 ${exportRows.length}`);
    for (const row of exportRows) {
      const expect = expectedDims.find(([w, h, s]) => w === row.size.width && h === row.size.height && s === row.scale);
      if (!expect || row.layout.W !== expect[3] || row.layout.H !== expect[4]) {
        throw new Error(`物理尺寸错误 ${row.size.width}×${row.size.height}@${row.scale}: ${row.layout.W}×${row.layout.H}`);
      }
      if (!row.pixel.ok) throw new Error(`校准像素不一致: ${JSON.stringify(row.pixel.firstBad)}`);
      if (row.layout.x + row.layout.w > row.layout.W || row.layout.y + row.layout.h > row.layout.H) {
        throw new Error('校准矩形越界');
      }
    }
    return exportRows.map((r) =>
      `${r.size.width}×${r.size.height}@${r.scale}=${r.layout.W}×${r.layout.H} 校准${r.layout.w}×${r.layout.h}px 全${r.pixel.checked}像素一致`).join('；');
  });

  await check('导出预览画布与当前倍率/尺寸联动（36×15 @1.5 → 54×23）', () => {
    const box = $('exportPreviewBox');
    const canvas = box.querySelector('canvas');
    if (!canvas) throw new Error('缺少导出预览 canvas');
    if (canvas.width !== 54 || canvas.height !== 23) {
      throw new Error(`导出预览 backing ${canvas.width}×${canvas.height}，期望 54×23`);
    }
    const src = samplePixel(canvas, 54 - 2 - 5 + 2, 23 - 2 - 5 + 2); // 校准块中心附近
    if (src.r !== CALIBRATION_COLOR.r || src.g !== CALIBRATION_COLOR.g || src.b !== CALIBRATION_COLOR.b) {
      throw new Error(`导出预览校准中心颜色异常 ${JSON.stringify(src)}`);
    }
    return `预览 canvas=${canvas.width}×${canvas.height}，校准中心采样 ${JSON.stringify(src)}`;
  });

  // ---- 8. 页面运行期无未捕获错误 ----
  await delay(50);
  await check('页面生命周期内无未捕获异常', () => {
    const errs = window.__pageErrors || [];
    if (errs.length) throw new Error(errs.map((e) => e.message).join(' | '));
    return 'window.__pageErrors 为空';
  });

  // ---- 渲染报告 ----
  const passed = checks.filter((c) => c.ok).length;
  const failed = checks.length - passed;
  const result = {
    ok: failed === 0,
    total: checks.length,
    passed,
    failed,
    checks,
    at: new Date().toISOString(),
  };
  window.__SELFTEST_RESULT__ = result;
  document.documentElement.dataset.selftestStatus = result.ok ? 'pass' : 'fail';
  document.title = result.ok ? `SELFTEST PASS ${passed}/${checks.length}` : `SELFTEST FAIL ${failed}/${checks.length}`;

  const report = $('selftestReport');
  if (report) {
    report.innerHTML = checks.map((c, i) => `
      <div class="st-check ${c.ok ? 'pass' : 'fail'}" data-check="${i}" data-status="${c.ok ? 'pass' : 'fail'}">
        <span class="st-icon">${c.ok ? '✓' : '✗'}</span>
        <div class="st-body"><div class="st-name">${escapeHtml(c.name)}</div>
        ${c.detail ? `<div class="st-detail">${escapeHtml(c.detail)}</div>` : ''}</div>
      </div>`).join('');
  }
  const summary = $('selftestSummary');
  if (summary) {
    summary.textContent = `浏览器核验：${passed}/${checks.length} 通过${failed ? `，${failed} 失败` : '（全部通过）'}`;
    summary.dataset.status = result.ok ? 'pass' : 'fail';
  }
  let json = document.getElementById('selftest-result-json');
  if (!json) {
    json = document.createElement('script');
    json.id = 'selftest-result-json';
    json.type = 'application/json';
    document.head.appendChild(json);
  }
  json.textContent = JSON.stringify(result);
  return result;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}
