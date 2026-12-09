// 反例夹具脚本：模拟题面里“可选刻度脚本迟迟不响应，首屏按钮因此 250ms+ 点不动”的旧耦合实现。
// 该资源由 tests/serve.mjs 在 E2E 期间人为延迟（默认 300ms）返回，延迟发生在网络层而非 CPU 忙等。
(function () {
  'use strict';

  // 脚本位于 <head> 的阻塞式经典 <script>：它下载/执行期间，后续 body 解析被挂起。
  window.__legacyScale = {
    loadedAtPerformanceNow: performance.now(),
    scaleId: 'SCALE-LEGACY-01',
  };

  function wireReadyButton() {
    var button = document.getElementById('ready-button');
    if (!button) return;

    // 旧实现把“就绪按钮可用”与“可选刻度脚本加载完成”绑定在一起。
    button.disabled = false;
    button.dataset.enabledAt = String(performance.now());
    window.__legacyButtonEnabledAt = performance.now();
    document.getElementById('legacy-status').textContent =
      '刻度脚本已到达，按钮此刻才可用（页面时钟 ' + performance.now().toFixed(0) + 'ms）。';

    button.addEventListener('click', function () {
      var result = document.getElementById('ready-result');
      result.hidden = false;
      result.textContent = '旧实现就绪结果：场次 S-2026-01（刻度标识 ' + window.__legacyScale.scaleId + '）。';
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', wireReadyButton, { once: true });
  } else {
    wireReadyButton();
  }
})();
