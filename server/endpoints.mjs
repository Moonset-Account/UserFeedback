// 两个本地登记收件端点的唯一事实来源。
// 全部为合成数据，仅用于本机 localhost 核验，不对应任何真实服务。

export const ENDPOINTS = [
  {
    id: 'plate',
    name: '印版端',
    description: '登记在本地的印版回执收件方；要求来源凭据只包含源站（origin）并带末尾斜杠。',
    path: '/api/receipts/plate/claim',
    method: 'POST',
    // 浏览器 fetch 的 referrerPolicy：只发送源站 origin（序列化为 scheme://host:port/）。
    referrerPolicy: 'origin',
    refererContract: 'origin-with-trailing-slash',
    refererRequired: true,
    refererExpectedExample: 'http://127.0.0.1:8787/'
  },
  {
    id: 'anonymous',
    name: '匿名领取端',
    description: '匿名回执收件方；要求请求中完全不出现 Referer 头，页面路径与查询均不得带出。',
    path: '/api/receipts/anonymous/claim',
    method: 'POST',
    // 浏览器 fetch 的 referrerPolicy：完全不发送 Referer。
    referrerPolicy: 'no-referrer',
    refererContract: 'absent',
    refererRequired: false,
    refererExpectedExample: null
  }
];

export function getEndpoint(id) {
  return ENDPOINTS.find((e) => e.id === id) || null;
}
