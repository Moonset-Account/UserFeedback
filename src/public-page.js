/** 公开页入口：白名单投影，仅显示编号（损坏记录只给不可读标记）。 */
import { mountPage } from './page-kit.js';

mountPage('public', '__PUBLIC_PAGE__').catch((err) => {
  console.error('[public-page] 启动失败', err);
  const app = document.getElementById('app');
  if (app) {
    app.textContent = `页面启动失败：${err?.message || err}`;
  }
});
