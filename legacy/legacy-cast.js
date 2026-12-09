/**
 * 故障基线 · 投屏窗（朴素实现，仅用于负面对照测试）。
 * 自身不创建展签；Shadow 内按钮事件委托给主窗协调器执行移回。
 */
window.name = 'legacy-cast';

const stage = document.getElementById('legacy-cast-stage');

function mainApi() {
  if (window.opener && !window.opener.closed && window.opener.__LEGACY_MAIN__) {
    return window.opener.__LEGACY_MAIN__;
  }
  try {
    const w = window.open('', 'legacy-main');
    return w?.__LEGACY_MAIN__ ?? null;
  } catch {
    return null;
  }
}

stage?.addEventListener('legacy-move-request', (event) => {
  const { id } = event.detail ?? {};
  if (!id) return;
  const main = mainApi();
  if (!main) {
    console.error('[legacy-cast] 未找到 legacy 主窗');
    return;
  }
  main.move(id, 'main').catch((err) => console.error('[legacy-cast] move back', err));
});

window.__LEGACY_CAST__ = { ready: true };
