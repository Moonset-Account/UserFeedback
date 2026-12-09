// js/entry.js — 入口页 index.html 的引导脚本
import { mountGaugeApp } from './app.js';

// 入口页默认加载后自动以修复后的分块方式打开 24 个标记，便于直接核验。
// 带 ?manual=1 时不自动打开，交由外部验收驱动（如 tests/acceptance-cdp.test.js
// 在文档启动前武装 LongTask 记录器后，显式调用 GaugeApp.openLayer(24)/setCount(37)）。
const manual = new URLSearchParams(window.location.search).has('manual');
mountGaugeApp(document.getElementById('app'), { autoOpen: !manual });
