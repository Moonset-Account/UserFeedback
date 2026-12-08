/*!
 * Alpha 子站应用入口（整改后合成样例）
 * @site: alpha
 * 仅在本地合成页面中运行，不发起任何网络请求。
 */
(function () {
  'use strict';
  var SITE_ID = 'alpha';
  window.__PRECHECK_SITE__ = SITE_ID;

  document.addEventListener('DOMContentLoaded', function () {
    var badge = document.createElement('p');
    badge.className = 'site-build-badge';
    badge.textContent = '当前站点构建：' + SITE_ID + (window.FeedbackWidget ? ' / 组件 ' + window.FeedbackWidget.version : '');
    var hero = document.querySelector('.hero');
    if (hero) hero.appendChild(badge);
  });
})();
