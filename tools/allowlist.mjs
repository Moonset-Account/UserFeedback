export const MIME = Object.freeze({
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
});

const PUBLIC_ROOT_FILES = new Set(['index.html', 'app/main.js', 'app/canonical.js', 'app/verify.js', 'app/registry.js', 'app/styles.css', 'data/manifest.json', 'data/notes.json']);

// 只允许 public/ 下显式列出的文件与 /pub/ 下的验证资料；
// fixtures/internal 等目录不在此白名单内，任何请求都拿不到。
export function isAllowedPath(pathname) {
  if (pathname === '/' ) return 'index.html';
  let decoded;
  try {
    decoded = decodeURIComponent(pathname.replace(/^\//, ''));
  } catch {
    return null;
  }
  if (decoded.includes('\0') || decoded.split('/').some((seg) => seg === '..' || seg === '')) return null;
  if (PUBLIC_ROOT_FILES.has(decoded)) return decoded;
  if (/^pub\/[A-Za-z0-9._-]+\/[A-Za-z0-9_-]+\.json$/.test(decoded)) return decoded;
  return null;
}
