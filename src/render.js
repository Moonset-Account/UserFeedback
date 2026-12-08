// Canvas 2D 渲染：把数据集几何画成画布上的热区。
// 绘制顺序：背景与栏号 -> 全部下层 -> 全部上层（栏间 x 不相交，
// 因此“先画所有下层再画所有上层”与逐栏上下叠放等价）。
// 上层使用带缺口的凹轮廓路径，缺口处自然不填充，露出下层与背景。

import { DESIGN } from './datasets.js';

export const THEME = {
  bgTop: '#f4f6fc',
  bgBottom: '#e9edf7',
  grid: 'rgba(30, 41, 59, 0.05)',
  columnText: '#94a3b8',
  lower: { fill: 'rgba(79, 70, 229, 0.30)', stroke: '#4f46e5', label: '#3730a3' },
  upper: { fill: 'rgba(245, 158, 11, 0.34)', stroke: '#d97706', label: '#92400e' },
  hoverStroke: '#0ea5e9',
  marker: '#0f172a',
};

function traceRing(ctx, ring) {
  ctx.beginPath();
  ctx.moveTo(ring[0][0], ring[0][1]);
  for (let i = 1; i < ring.length; i += 1) ctx.lineTo(ring[i][0], ring[i][1]);
  ctx.closePath();
}

function drawZone(ctx, zone, theme, state) {
  const isHovered = state.hoverZoneId === zone.id;
  const pal = zone.layer === 'upper' ? theme.upper : theme.lower;

  traceRing(ctx, zone.ring);
  ctx.fillStyle = pal.fill;
  ctx.fill();

  ctx.lineJoin = 'round';
  if (isHovered) {
    ctx.save();
    ctx.shadowColor = 'rgba(14, 165, 233, 0.55)';
    ctx.shadowBlur = 16;
    ctx.strokeStyle = THEME.hoverStroke;
    ctx.lineWidth = 3.2;
    ctx.stroke();
    ctx.restore();
  } else {
    ctx.strokeStyle = pal.stroke;
    ctx.lineWidth = 1.6;
    ctx.stroke();
  }

  // 稳定编号角标（位于各热区深部锚点，确保落在形状内）
  if (state.showLabels) {
    const fontSize = Math.max(9, Math.min(13, zone.column ? state.colW * 0.46 : 12));
    ctx.font = `700 ${fontSize}px ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    const label = String(zone.no).padStart(2, '0');
    const { x, y } = zone.anchor;
    // 白色描边光晕，保证在两种填充色上都可读
    ctx.lineWidth = 3;
    ctx.strokeStyle = 'rgba(255,255,255,0.92)';
    ctx.strokeText(label, x, y);
    ctx.fillStyle = isHovered ? THEME.hoverStroke : pal.label;
    ctx.fillText(label, x, y);
  }
}

function drawProbeOverlay(ctx, ds, state) {
  if (!state.showProbes || !state.probes) return;
  for (const pt of state.probes) {
    let color = 'rgba(100,116,139,0.55)';
    let r = 2;
    if (pt.kind === 'semantic-gap') { color = '#db2777'; r = 3.2; }
    else if (pt.kind === 'semantic') { color = '#059669'; r = 2.6; }
    else if (pt.kind === 'blank') { color = '#ef4444'; r = 2.4; }
    else if (pt.kind === 'edge-boundary') { color = '#7c3aed'; r = 1.8; }
    else if (pt.kind === 'edge-outside') { color = '#f97316'; r = 1.6; }
    else if (pt.kind === 'edge-inside') { color = '#0891b2'; r = 1.6; }
    ctx.beginPath();
    ctx.arc(pt.p.x, pt.p.y, r, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
  }
}

/**
 * 主绘制入口。
 * @param {CanvasRenderingContext2D} ctx 已按 devicePixelRatio 设置好变换
 * @param {object} ds 数据集
 * @param {object} state { hoverZoneId, pointer, showLabels, showProbes, probes }
 */
export function drawBoard(ctx, ds, state = {}) {
  const { W, H } = DESIGN;
  ctx.clearRect(0, 0, W, H);

  // 背景
  const grad = ctx.createLinearGradient(0, 0, 0, H);
  grad.addColorStop(0, THEME.bgTop);
  grad.addColorStop(1, THEME.bgBottom);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, W, H);

  // 浅色点阵网格（40px）
  ctx.fillStyle = THEME.grid;
  for (let x = 20; x < W; x += 40) {
    for (let y = 20; y < H; y += 40) {
      ctx.fillRect(x, y, 1.4, 1.4);
    }
  }

  // 栏号（顶部）
  if (state.showColumnNumbers !== false) {
    ctx.font = '600 12px ui-sans-serif, system-ui, sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = THEME.columnText;
    for (const col of ds.columns) {
      ctx.fillText(String(col.column), col.cc, 78);
    }
  }

  const colW = ds.columns[0]?.colW ?? 30;

  // 下层先画
  for (const col of ds.columns) drawZone(ctx, col.lower, THEME, { ...state, colW });
  // 上层后画（带缺口凹轮廓）
  for (const col of ds.columns) drawZone(ctx, col.upper, THEME, { ...state, colW });

  drawProbeOverlay(ctx, ds, state);

  // 指针十字标记
  if (state.pointer) {
    const { x, y } = state.pointer;
    ctx.save();
    ctx.strokeStyle = 'rgba(15, 23, 42, 0.55)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(x, y, 7, 0, Math.PI * 2);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x - 12, y); ctx.lineTo(x - 4, y);
    ctx.moveTo(x + 4, y); ctx.lineTo(x + 12, y);
    ctx.moveTo(x, y - 12); ctx.lineTo(x, y - 4);
    ctx.moveTo(x, y + 4); ctx.lineTo(x, y + 12);
    ctx.stroke();
    ctx.restore();
  }
}
