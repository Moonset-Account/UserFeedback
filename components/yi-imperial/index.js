// 乙组件（独立发布包 yi-imperial，本版编号 2.0.7）：英制校准面板。
// 与甲组件引入的是同一个同名模块 "units"（同一 import map、同一 URL、
// 同一模块实例），但乙用自己的配置创建绑定英制的上下文；
// 乙后加入时不会、也无法改写甲上下文的单位与版本显示。
import { createUnitContext, RUNTIME_VERSION } from 'units';

export const COMPONENT_KEY = 'b';
export const COMPONENT_ID = 'yi-imperial';
export const COMPONENT_TITLE = '乙 · 英制校准组件';
export const PUBLISHER = '独立发布方 B · 乙校准团队';
export const VERSION = '2.0.7';
export const UNIT_SYSTEM = 'imperial';
export const UNIT_SYSTEM_LABEL = '英制（Imperial，英寸/英尺体系）';
export const PRIMARY_UNIT = 'in';
export const PRIMARY_UNIT_LABEL = '英寸';
// 同一合成校准基准：0.0254 m 恰好等于 1 英寸。
export const REFERENCE_METERS = 0.0254;
export const CALIBRATION_POINTS = [0.01, 0.0254, 0.1];

const units = createUnitContext({
  id: COMPONENT_ID,
  system: UNIT_SYSTEM,
  unit: PRIMARY_UNIT,
  version: VERSION,
});

function rowsHtml() {
  return CALIBRATION_POINTS.map((m) => {
    const r = units.read(m);
    return `<tr data-testid="cal-row" data-meters="${m}">`
      + `<td class="mono">${m.toFixed(4)} m</td>`
      + `<td class="mono" data-testid="cal-reading">${r.text}</td></tr>`;
  }).join('');
}

export function mount(root) {
  const primary = units.read(REFERENCE_METERS);
  root.innerHTML = `
  <article class="cal-panel" data-testid="panel-yi"
    data-component="${COMPONENT_ID}" data-component-key="${COMPONENT_KEY}"
    data-unit-system="${UNIT_SYSTEM}" data-component-version="${VERSION}">
    <header class="panel-head">
      <span class="publish-tag">${PUBLISHER}</span>
      <span class="version-tag" data-testid="component-version">本版编号 <strong>v${VERSION}</strong></span>
    </header>
    <h2>${COMPONENT_TITLE}</h2>
    <p class="panel-desc">单位制：<strong data-testid="unit-system-label">${UNIT_SYSTEM_LABEL}</strong>；
      本组件固定显示单位 <code data-testid="primary-unit">${PRIMARY_UNIT}（${PRIMARY_UNIT_LABEL}）</code>。</p>
    <div class="reading" data-testid="reading" data-unit="${primary.unit}">
      <span class="reading-value" data-testid="reading-value">${primary.value.toFixed(4)}</span>
      <span class="reading-unit" data-testid="reading-unit">${primary.unit}</span>
    </div>
    <table class="cal-table">
      <caption>合成校准点：同一物理基准由共享运行时换算为本组件单位</caption>
      <thead><tr><th class="mono">基准（米）</th><th>乙组件读数（英制）</th></tr></thead>
      <tbody>${rowsHtml()}</tbody>
    </table>
    <footer class="panel-foot">
      组件本版编号 <code>v${VERSION}</code>（独立发布、独立版本）；
      换算能力来自共享运行时 <code>units@${RUNTIME_VERSION}</code>，全页仅加载一次。
    </footer>
  </article>`;
  return { componentId: COMPONENT_ID, version: VERSION, context: units, root };
}

export const manifest = {
  key: COMPONENT_KEY, id: COMPONENT_ID, title: COMPONENT_TITLE,
  version: VERSION, system: UNIT_SYSTEM, unit: PRIMARY_UNIT,
};
export default { mount, manifest };
