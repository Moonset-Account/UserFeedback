// 浏览器入口：引导查看器并暴露稳定的核验 API（window.GaoJian）。
import { ViewerController } from './controller.js';

const controller = new ViewerController(document);
await controller.init();

const api = controller.api();
window.GaoJian = api;
window.__GAOJIAN__ = api;

// 方便人工一键复现：index.html?scenario=cold-two-a | mixed-b | race
const params = new URLSearchParams(window.location.search);
const auto = params.get('scenario');
if (auto === 'cold-two-a') {
  controller.runColdTwoA().catch((err) => console.error('auto scenario failed', err));
} else if (auto === 'mixed-b') {
  controller.runColdTwoA()
    .then(() => new Promise((resolve) => setTimeout(resolve, 2600)))
    .then(() => controller.openB())
    .catch((err) => console.error('auto scenario failed', err));
} else if (auto === 'race') {
  controller.runRaceDemo().catch((err) => console.error('auto race failed', err));
}

// 通知 CDP / 自动化测试页面就绪
window.dispatchEvent(new CustomEvent('gaojian:ready'));
document.documentElement.dataset.appReady = 'true';
