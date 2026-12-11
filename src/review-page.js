/** 内部审稿页入口：显示密封批注的作者编号与摘要。 */
import { mountPage } from './page-kit.js';

mountPage('review', '__REVIEW_PAGE__').catch((err) => {
  console.error('[review-page] 启动失败', err);
  const app = document.getElementById('app');
  if (app) {
    app.textContent = `页面启动失败：${err?.message || err}`;
  }
});
