// 甲组件（独立发布包 jia-metric，本版编号 1.4.2）：公制校准面板。
// 它只通过同名裸模块 "units" 引入单位运行时；"units" 由宿主 import map
// 解析到全页唯一的 /shared/units.js，组件自身不打包任何运行时副本。
import { createUnitContext, RUNTIME_VERSION } from 'units';

export const COMPONENT_KEY = 'a';
export const COMPONENT_ID = 'jia-metric';
export const COMPONENT_TITLE = '甲 · 公制校准组件';
export const PUBLISHER = '独立发布方 A · 甲校准团队';
export const VERSION = '1.4.2';
export const UNIT_SYSTEM = 'metric';
export const UNIT_SYSTEM_LABEL = '公制（SI 国际单位制）';
export const PRIMARY_UNIT = 'mm';
export const PRIMARY_UNIT_LABEL = '毫米';
// 合成校准基准（仅本地数据）：0.0254 m = 25.4 mm = 1 in。
export const REFERENCE_METERS = 0.0254;
export const CALIBRATION_POINTS = [0.01, 0.0254, 0.1];

// 每个组件持有自己绑定的上下文；运行时没有全局“当前单位”，
// 所以无论甲先进入还是乙先进入，甲永远按公制显示。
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
  <article class="cal-panel" data-testid="panel-jia"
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
      <span class="reading-value" data-testid="reading-value">${primary.value.toFixed(3)}</span>
      <span class="reading-unit" data-testid="reading-unit">${primary.unit}</span>
    </div>
    <table class="cal-table">
      <caption>合成校准点：同一物理基准由共享运行时换算为本组件单位</caption>
      <thead><tr><th class="mono">基准（米）</th><th>甲组件读数（公制）</th></tr></thead>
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
