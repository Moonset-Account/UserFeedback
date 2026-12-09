// 历史甲组件（对照夹具）：引入“甲自己打包的”同名单位运行时副本。
import { setCurrentUnit, readReference, RUNTIME_VERSION } from './units-jia.js';

setCurrentUnit('mm');
const slot = document.getElementById('legacy-jia');
slot.innerHTML = `
  <article class="cal-panel" data-testid="legacy-panel-jia" data-component="jia-metric" data-unit-system="metric" data-component-version="1.4.2">
    <header class="panel-head">
      <span class="publish-tag">历史打包 · 甲组件</span>
      <span class="version-tag">本版编号 <strong>v1.4.2</strong></span>
    </header>
    <h2>甲 · 公制校准（旧拓扑）</h2>
    <p class="panel-desc">单位制：<strong>公制（SI）</strong>；运行时来自甲自带副本 <code>units-jia.js</code>。</p>
    <div class="reading" data-unit="mm">
      <span class="reading-value" data-legacy="jia-reading">${readReference(0.0254, 'mm')}</span>
    </div>
    <footer class="panel-foot">该副本版本 <code>${RUNTIME_VERSION}</code>；与乙的副本 URL 不同 → 网络出现两份公共运行时。</footer>
  </article>`;
document.documentElement.dataset.legacyJia = 'true';
