/**
 * 把真实 Chrome E2E 场景纳入 node:test 体系（便于 `node --test` 统一执行）。
 * 正式核验入口仍是 `node test/e2e-browser.mjs`（npm test 会直接运行它并以退出码
 * 反映结果）；本包装器在场景结束后显式退出，避免 CDP/浏览器句柄延迟释放。
 */
import { test } from 'node:test';
import { runE2E } from './e2e-browser.mjs';

test('真实 Chrome：双入口标尺模块冷会话（v1 求值失败 → 发行换 v2 → 模块请求总数 ≤ 2）', { timeout: 240000 }, async () => {
  const code = await runE2E();
  if (code !== 0) {
    console.error('E2E 存在失败断言或运行中断，请查看上方逐项输出。');
  }
  // 显式退出：runE2E 已清理浏览器与服务器；此处确保测试运行器不被残留句柄挂住。
  process.exit(code === 0 ? 0 : 1);
});
