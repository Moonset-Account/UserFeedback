/**
 * 同源窗口句柄发现。
 * 主窗用稳定名字 'exhibit-cast' 找到投屏文档；投屏窗用 'exhibit-main'
 * 找到主窗。优先使用 window.opener（由主窗 window.open 打开时存在），
 * 其次用 window.open('', name) 复用同名已存在窗口（不会主动导航已加载页面，
 * 空 URL 仅用于取回句柄）。
 */

export const MAIN_WINDOW_NAME = 'exhibit-main';
export const CAST_WINDOW_NAME = 'exhibit-cast';

export const MAIN_PAGE_TOKEN = 'index.html';
export const CAST_PAGE_TOKEN = 'cast.html';

export function peekNamedWindow(name) {
  try {
    return window.open('', name);
  } catch {
    return null;
  }
}

/** 判断窗口是否是本应用的目标文档（同源且 URL 含页面 token）。 */
export function isAppWindow(win, pageToken) {
  if (!win || win.closed) return false;
  try {
    const href = win.location?.href ?? '';
    if (!href || href === 'about:blank') return false;
    return href.includes(pageToken);
  } catch {
    // 跨源访问 location 会抛错；本应用始终同源，出现即异常。
    return false;
  }
}

/**
 * 取回对端应用实例。
 * @returns {{win: Window, app: object}|null}
 */
export function findPeerApp({ name, pageToken, role }) {
  const candidates = [];
  if (window.opener && !window.opener.closed) candidates.push(window.opener);
  const named = peekNamedWindow(name);
  if (named) candidates.push(named);

  for (const win of candidates) {
    try {
      if (!isAppWindow(win, pageToken)) continue;
      const app = win.__EXHIBIT__;
      if (app && app.role === role && app.ready) return { win, app };
    } catch {
      /* 跨 realm 访问异常时尝试下一个候选 */
    }
  }
  return null;
}

export async function waitForAppOnWindow(win, role, { timeout = 10000, interval = 100 } = {}) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    try {
      const app = win?.__EXHIBIT__;
      if (app && app.role === role && app.ready) return app;
    } catch { /* 窗口尚未就绪 */ }
    await new Promise((resolve) => setTimeout(resolve, interval));
  }
  throw new Error(`等待 ${role} 窗口应用就绪超时`);
}
