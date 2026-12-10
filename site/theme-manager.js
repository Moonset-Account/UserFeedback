/**
 * 主题管理器：按栏独立切换浅色/深色主题包。
 *
 * 约束与保证：
 *  - 首屏只拉取浅色包；深色包按需懒取，绝不阻塞渲染（页面不会因镜像慢而空白）。
 *  - 每个主题包只拉取一次（并发去重），正文预算各 ≤ 6 KiB。
 *  - 交错切换时，旧颜色的响应即使比新颜色晚到，也不得覆盖栏目的最新状态：
 *    每次切换发放递增令牌，响应到达时仅当令牌仍为该栏最新才落色。
 *  - 黑墨签不在此管理：它由页面基础样式固定为黑，主题包不得染指。
 *
 * 宿主注入三个能力，便于在浏览器与 Node 测试中复用：
 *  - fetchText(theme)  -> Promise<string>   拉取主题包正文
 *  - applyCss(theme, text)                   把主题包正文挂入文档（每主题一次）
 *  - applyColumn(columnId, theme, text)      把某栏落到指定主题
 */
export function createThemeManager({ fetchText, applyCss, applyColumn }) {
  const cssCache = new Map(); // theme -> Promise<string>（去重；失败即清除以便重试）
  const desired = new Map(); // columnId -> theme（该栏最新想要的颜色）
  const tokenOf = new Map(); // columnId -> number（该栏最新切换令牌）

  function ensureTheme(theme) {
    let pending = cssCache.get(theme);
    if (!pending) {
      let result;
      try {
        result = Promise.resolve(fetchText(theme)); // 立即发起，不延后到微任务
      } catch (err) {
        result = Promise.reject(err);
      }
      pending = result
        .then((text) => {
          applyCss(theme, text);
          return text;
        })
        .catch((err) => {
          cssCache.delete(theme); // 失败不留毒缓存，允许后续重试
          throw err;
        });
      cssCache.set(theme, pending);
    }
    return pending;
  }

  /**
   * 请求把某栏切到指定主题。
   * 返回 Promise<boolean>：true 表示本次请求最终落了色；
   * false 表示被更新的请求顶掉（旧色晚到）或主题包拉取失败（栏保持原色）。
   */
  async function switchColumn(columnId, theme) {
    desired.set(columnId, theme);
    const token = (tokenOf.get(columnId) || 0) + 1;
    tokenOf.set(columnId, token);

    let text;
    try {
      text = await ensureTheme(theme);
    } catch {
      return false; // 镜像不回/失败：栏保持原色，不空白、不错色
    }

    // 关键防交错：仅当这仍是该栏最新意图时才落色
    if (tokenOf.get(columnId) === token && desired.get(columnId) === theme) {
      applyColumn(columnId, theme, text);
      return true;
    }
    return false;
  }

  return { ensureTheme, switchColumn };
}
