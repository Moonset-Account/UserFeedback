// =============================================================================
// ruby/download.js —— 本地 Blob 下载（仅 localhost 页面使用；不上传任何数据）
// =============================================================================

/**
 * 以文本文件形式下载内容。返回创建的 Blob 与对象 URL，便于测试拦截核验。
 * 下载动作完全在浏览器本地完成，不发起任何网络请求。
 */
export function downloadTextFile(filename, content, mime = 'text/plain;charset=utf-8', doc = globalThis.document) {
  if (!doc) throw new Error('downloadTextFile 只能在浏览器环境调用');
  const win = doc.defaultView || globalThis;
  const blob = new win.Blob([content], { type: mime });
  const url = win.URL.createObjectURL(blob);

  const anchor = doc.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = 'noopener';
  anchor.hidden = true;
  doc.body.appendChild(anchor);
  anchor.click();
  anchor.remove();

  // 延迟释放，确保浏览器已接管下载。
  setTimeout(() => {
    try {
      win.URL.revokeObjectURL(url);
    } catch {
      /* 测试桩环境可能没有 revokeObjectURL，忽略 */
    }
  }, 1500);

  return { blob, url };
}
