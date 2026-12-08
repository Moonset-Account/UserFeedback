// 浏览器入口：由本地静态服务打开 index.html 时加载。
import { createApp } from './app.js';

const root = document.getElementById('app');
if (!root) throw new Error('缺少 #app 挂载点');

const app = createApp(root);

// 便于在 DevTools 控制台或外部自动化中直接核验：
//   await window.__PRODUCT_PREVIEW_APP__.auditPromise
//   window.__AUDIT_REPORT__.summary
window.__PRODUCT_PREVIEW_APP__ = app;
window.__AUDIT_REPORT__ = null; // 审计完成后由 app 写入
