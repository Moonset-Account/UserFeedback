/*!
 * 相同业务组件：FeedbackWidget（反馈组件）
 * 本文件是 Alpha 子站的发布构建，与 Beta 子站同名组件源码同源、按站点分别构建。
 * 整改后发布目录不含同名 .map 内部定位包与 lab 试验件。
 * @site: alpha
 * @component: feedback-widget
 * @version: 1.4.0
 * 合成样例，仅用于本地发布预检；不收集任何数据、不访问网络。
 */
(function (global) {
  'use strict';

  var SITE_ID = 'alpha';
  var COMPONENT = 'feedback-widget';
  var VERSION = '1.4.0';

  function mount(el, options) {
    if (!el) return null;
    var cfg = options || {};
    el.setAttribute('data-mounted', 'true');
    el.innerHTML =
      '<div class="fw-card" data-site="' + SITE_ID + '">' +
      '  <div class="fw-title">反馈组件 · ' + SITE_ID + ' 构建</div>' +
      '  <textarea class="fw-input" placeholder="合成输入：请输入反馈（仅本地演示）"></textarea>' +
      '  <button type="button" class="fw-submit">提交（不会发送）</button>' +
      '</div>';
    var button = el.querySelector('.fw-submit');
    if (button) {
      button.addEventListener('click', function () {
        button.textContent = '本地演示：已拦截，不发送';
      });
    }
    return { site: SITE_ID, component: COMPONENT, version: VERSION, el: el };
  }

  var api = { site: SITE_ID, component: COMPONENT, version: VERSION, mount: mount };
  global.FeedbackWidget = api;

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () {
        var el = document.getElementById('feedback-widget');
        if (el) mount(el, {});
      });
    } else {
      var host = document.getElementById('feedback-widget');
      if (host) mount(host, {});
    }
  }

  return api;
})(typeof window !== 'undefined' ? window : globalThis);
