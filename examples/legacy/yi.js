// 历史乙组件（对照夹具）：引入“乙自己打包的”同名单位运行时副本。
import { setCurrentUnit, readReference, RUNTIME_VERSION } from './units-yi.js';

setCurrentUnit('in');
const slot = document.getElementById('legacy-yi');
slot.innerHTML = `
  <article class="cal-panel" data-testid="legacy-panel-yi" data-component="yi-imperial" data-unit-system="imperial" data-component-version="2.0.7">
    <header class="panel-head">
      <span class="publish-tag">历史打包 · 乙组件</span>
      <span class="version-tag">本版编号 <strong>v2.0.7</strong></span>
    </header>
    <h2>乙 · 英制校准（旧拓扑）</h2>
    <p class="panel-desc">单位制：<strong>英制（Imperial）</strong>；运行时来自乙自带副本 <code>units-yi.js</code>。</p>
    <div class="reading" data-unit="in">
      <span class="reading-value" data-legacy="yi-reading">${readReference(0.0254, 'in')}</span>
    </div>
    <footer class="panel-foot">该副本版本 <code>${RUNTIME_VERSION}</code>；与甲的副本 URL 不同 → 网络出现两份公共运行时。</footer>
  </article>`;
document.documentElement.dataset.legacyYi = 'true';
