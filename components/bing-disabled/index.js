// 丙组件（独立发布包 bing-mixed，本版编号 0.3.0）——默认“停用”的第三组件。
// 宿主编排器不会在默认场景 import 本文件，因此全新页面到甲、乙可见的
// 全过程中，网络里不应出现对 bing-disabled 模块的请求。
// 仅当 URL 显式给出 ?include=c 或 ?components=...,c 时才动态加载，
// 用于边界核验：停用组件在被显式启用后仍能正常工作。
import { createUnitContext, RUNTIME_VERSION } from 'units';

export const COMPONENT_KEY = 'c';
export const COMPONENT_ID = 'bing-mixed';
export const COMPONENT_TITLE = '丙 · 混合单位校准组件';
export const PUBLISHER = '独立发布方 C · 丙校准团队（停用中）';
export const VERSION = '0.3.0';
export const UNIT_SYSTEM = 'mixed';
export const UNIT_SYSTEM_LABEL = '混合显示（公制 + 英制对照）';
export const PRIMARY_UNIT = 'cm';
export const CALIBRATION_POINTS = [0.0254, 0.1];

const units = createUnitContext({
  id: COMPONENT_ID,
  system: UNIT_SYSTEM,
  unit: PRIMARY_UNIT,
  version: VERSION,
});

function rowsHtml() {
  return CALIBRATION_POINTS.map((m) => {
    const cm = units.format(units.convert(m, 'm', 'cm'), 'cm', 3);
    const inch = units.format(units.convert(m, 'm', 'in'), 'in', 4);
    const flag = m === 0.0254 ? ' data-testid="bing-reference-row"' : '';
    return `<tr data-testid="cal-row" data-meters="${m}"${flag}>`
      + `<td class="mono">${m.toFixed(4)} m</td>`
      + `<td class="mono" data-testid="c-cm">${cm}</td>`
      + `<td class="mono" data-testid="c-in">${inch}</td></tr>`;
  }).join('');
}

export function mount(root) {
  root.innerHTML = `
  <article class="cal-panel" data-testid="panel-bing"
    data-component="${COMPONENT_ID}" data-component-key="${COMPONENT_KEY}"
    data-unit-system="${UNIT_SYSTEM}" data-component-version="${VERSION}"
    data-disabled-by-default="true">
    <header class="panel-head">
      <span class="publish-tag">${PUBLISHER}</span>
      <span class="version-tag" data-testid="component-version">本版编号 <strong>v${VERSION}</strong></span>
    </header>
    <h2>${COMPONENT_TITLE}</h2>
    <p class="panel-desc">本组件在默认配置中为<strong>停用</strong>状态，不发出模块请求；
      仅在显式启用后挂载。单位制：<strong>${UNIT_SYSTEM_LABEL}</strong>。</p>
    <div class="reading" data-testid="reading" data-unit="cm/in">
      <span class="reading-value" data-testid="c-cm-reference">2.540</span>
      <span class="reading-unit">cm ＝ <span data-testid="c-in-reference">1.0000 in</span></span>
    </div>
    <table class="cal-table">
      <caption>合成校准点（混合对照，仍由同一个共享运行时换算）</caption>
      <thead><tr><th class="mono">基准（米）</th><th>公制</th><th>英制</th></tr></thead>
      <tbody>${rowsHtml()}</tbody>
    </table>
    <footer class="panel-foot">
      组件本版编号 <code>v${VERSION}</code>；共享运行时 <code>units@${RUNTIME_VERSION}</code>
      仍与甲、乙使用同一实例（全页仅一次公共运行时请求）。
    </footer>
  </article>`;
  return { componentId: COMPONENT_ID, version: VERSION, context: units, root };
}

export const manifest = {
  key: COMPONENT_KEY, id: COMPONENT_ID, title: COMPONENT_TITLE,
  version: VERSION, system: UNIT_SYSTEM, unit: PRIMARY_UNIT, enabledByDefault: false,
};
export default { mount, manifest };
