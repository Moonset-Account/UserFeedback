/*!
 * 未启用试验件：FeedbackWidget Lab（实验分支）
 * @site: beta
 * @experiment: lab-widget
 * @experiment-enabled: false
 *
 * Beta 侧的未启用实验构建：实验开关 labWidget=false，
 * index.html 与 pages/guide.html 均未引用本文件。
 * 样例发布目录误留该文件且可直接下载，预检应判 FORBIDDEN_EXPERIMENT。
 *
 * 合成代码，仅用于本地预检；不发起网络请求、不收集数据。
 */
(function (global) {
  'use strict';
  var EXPERIMENT = {
    id: 'lab-widget',
    site: 'beta',
    enabled: false, // 未启用
    variant: 'experimental-layout',
  };
  global.FeedbackWidgetLab = { experiment: EXPERIMENT, mount: function () { return null; } };
  if (typeof console !== 'undefined') {
    console.info('[synthetic experiment] lab-widget is disabled for beta; this file must not be public.');
  }
})(typeof window !== 'undefined' ? window : globalThis);
