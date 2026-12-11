// 路径与确定性延迟计划。
// 核心模块同时被浏览器页面与 Node 测试引用，不依赖 DOM。

const workspaceRoot = new URL('../../', import.meta.url); // src/core/ -> 工作区根

export const MANIFEST_URL = new URL('data/manifest.json', workspaceRoot).href;

export function dataUrl(pathname) {
  return new URL(pathname.replace(/^\//, ''), new URL('data/', workspaceRoot)).href;
}

// 内审专用字幕按场次约定路由；外放冷页的任何代码路径都不会构造/请求它。
export function internalRouteFor(sessionId) {
  return new URL(`data/subtitles/internal/${encodeURIComponent(sessionId)}.review.json`, workspaceRoot).href;
}

// 仅用于本地复现“旧名单回执更晚到”的乱序场景：
// 底层 fetch 仍立即发出（服务器访问日志可证），这里只确定性地推迟响应兑现。
// 键使用 pathname，避免 file:// 与 http:// 来源差异。
export const DELAY_BY_PATH = {
  '/data/manifest.json': 60,
  '/data/sessions/show-01.json': 1100, // 场次一（旧名单）慢回执
  '/data/sessions/show-02.json': 220, // 场次二（新名单）快回执
  '/data/subtitles/external/cues.part1.json': 420,
  '/data/subtitles/external/cues.part2.json': 760
};

export function pathnameOf(url) {
  try {
    return new URL(url, 'http://preview.local/').pathname;
  } catch {
    return String(url);
  }
}

export function delayMsForUrl(url, speed = 1) {
  const base = DELAY_BY_PATH[pathnameOf(url)] ?? 0;
  const factor = speed > 0 ? 1 / speed : 1;
  return Math.max(0, Math.round(base * factor));
}

// 内审副本专属标记：只出现在 data/subtitles/internal/*.review.json 中。
export const INTERNAL_MARKERS = [
  'INTERNAL_REALNAME_ANNOTATION_DO_NOT_PUBLISH',
  '【内审·实名注解】'
];

export const INTERNAL_URL_PATTERN = /(^|\/)data\/subtitles\/internal\//;
