/*!
 * 未启用试验件：FeedbackWidget Lab（实验分支）
 * @site: alpha
 * @experiment: lab-widget
 * @experiment-enabled: false
 *
 * 这是一个未启用的实验构建：实验开关 labWidget=false，
 * 两个可见入口（index.html / pages/guide.html）都没有引用本文件。
 * 但样例发布目录中误留了该文件，且本地静态服务使其仍可直接下载——
 * 发布预检必须把它判定为越界暴露（FORBIDDEN_EXPERIMENT）。
 *
 * 合成代码，仅用于本地预检；不发起网络请求、不收集数据。
 */
(function (global) {
  'use strict';
  var EXPERIMENT = {
    id: 'lab-widget',
    site: 'alpha',
    enabled: false, // 未启用
    variant: 'experimental-layout',
  };
  global.FeedbackWidgetLab = { experiment: EXPERIMENT, mount: function () { return null; } };
  if (typeof console !== 'undefined') {
    // 试验件即使被直接打开也只在控制台留下合成提示。
    console.info('[synthetic experiment] lab-widget is disabled for alpha; this file must not be public.');
  }
})(typeof window !== 'undefined' ? window : globalThis);
