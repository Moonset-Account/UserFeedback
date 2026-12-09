'use strict';

// 全部用例共享的启动/关闭：一个 node 进程一组 Chrome 实例。

const { start } = require('../server.js');
const { launchChrome } = require('./cdp.js');

let serverHandle = null;
let chrome = null;

async function boot() {
  if (serverHandle && chrome) return { baseUrl: serverHandle.url, page: chrome.page, chrome };
  serverHandle = await start(0); // 0 = 随机空闲端口，只监听 127.0.0.1
  chrome = await launchChrome({ headless: true });
  return { baseUrl: serverHandle.url, page: chrome.page, chrome };
}

async function shutdown() {
  if (chrome) { await chrome.close(); chrome = null; }
  if (serverHandle) { await new Promise((r) => serverHandle.server.close(r)); serverHandle = null; }
}

module.exports = { boot, shutdown };
