/*!
 * 工单面板 B 专属脚本：只做懒注册，公共逻辑全部位于共享核 app/core/cred.js
 */
(function (global) {
  'use strict';
  global.TicketPanelRegistry.register('ticket-b', function (box) {
    return global.TicketCred.createPanel({ id: 'ticket-b', title: '工单面板 B', root: box });
  });
})(typeof window !== 'undefined' ? window : globalThis);
