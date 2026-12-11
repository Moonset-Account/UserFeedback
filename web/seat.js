// 席位自带看图页：只做一次 <img> 加载与解码尺寸展示，不读取/上报跨席计时，
// 也不发起任何探针请求。计时约定的权威核验在静态入口 index.html 中完成。
(function () {
  'use strict';
  const role = document.body.dataset.role;
  const seatName = document.body.dataset.seatName || role;
  const img = document.getElementById('seat-img');
  const dim = document.getElementById('dim');
  const status = document.getElementById('load-status');
  const portalLink = document.getElementById('portal-link');

  // 允许通过 ?portal= 指定核验入口（例如自动化使用临时端口时）。
  const portal = new URLSearchParams(location.search).get('portal');
  if (portal) portalLink.href = portal;

  document.getElementById('asset-path').textContent = `${location.origin}/frame.png`;

  img.addEventListener('load', async () => {
    try { await img.decode(); } catch { /* naturalWidth 仍可用于判定 */ }
    dim.textContent = `${img.naturalWidth} × ${img.naturalHeight} px`;
    if (img.naturalWidth === 2) {
      status.textContent = '解码成功：宽度为 2 像素（约定满足）';
      status.className = 'ok-text';
      dim.className = 'ok-text';
    } else {
      status.textContent = `解码尺寸异常：宽度 ${img.naturalWidth}`;
      status.className = 'zero-text';
      dim.className = 'zero-text';
    }
  }, { once: true });

  img.addEventListener('error', () => {
    status.textContent = '图片加载失败';
    status.className = 'zero-text';
    dim.textContent = '—';
  }, { once: true });

  // 唯一一次素材请求（同源 /frame.png，由本席边缘代理素材源）。
  img.src = '/frame.png';

  // 暴露最小状态供自动化断言。
  window.__SEAT_VIEW__ = {
    role,
    seatName,
    expectedWidth: 2,
    get naturalWidth() { return img.naturalWidth; },
    get naturalHeight() { return img.naturalHeight; },
    get statusText() { return status.textContent; },
  };
})();
