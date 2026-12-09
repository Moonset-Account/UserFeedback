/*!
 * 第三个面板（入口 C）的专属脚本。
 * 壳层将入口 C 设计为无脚本占位入口，任何本地样例流程都不会引用本文件，
 * 因此它在真实 HTTP 传输中的响应字节数恒为零（仅存在于磁盘）。
 */
(function (global) {
  'use strict';
  if (global.TicketPanelRegistry) {
    global.TicketPanelRegistry.register('audit', function () {
      throw new Error('audit panel script must never be transferred');
    });
  }
})(typeof window !== 'undefined' ? window : globalThis);
