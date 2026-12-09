/*!
 * 工单面板 A 专属脚本：只做懒注册，公共逻辑全部位于共享核 app/core/cred.js
 */
(function (global) {
  'use strict';
  global.TicketPanelRegistry.register('ticket-a', function (box) {
    return global.TicketCred.createPanel({ id: 'ticket-a', title: '工单面板 A', root: box });
  });
})(typeof window !== 'undefined' ? window : globalThis);
