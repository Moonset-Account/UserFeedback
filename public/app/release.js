/**
 * 发行指针读取：每次“打开标尺”时读取当前发行清单（no-store），
 * 这样发行侧把 current 从 v1 切到 v2 后，原页面的下一次打开即可看到新版本，
 * 而不需要刷新页面。清单本身不是“标尺模块请求”，不计入模块请求上限。
 */

const RELEASE_MANIFEST_URL = './release/ruler-release.json';

/**
 * @returns {Promise<{version:string, url:string, expectedExportId:string|null, manifest:any}>}
 */
export async function fetchRulerRelease() {
  const response = await fetch(RELEASE_MANIFEST_URL, {
    method: 'GET',
    cache: 'no-store',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    throw new Error(`发行指针读取失败：HTTP ${response.status} ${response.statusText}`);
  }
  const manifest = await response.json();
  const currentVersion = manifest && manifest.current;
  const descriptor = manifest && manifest.releases && manifest.releases[currentVersion];
  if (!currentVersion || !descriptor || !descriptor.url) {
    throw new Error('发行清单缺少有效的当前版本描述（current / releases[*].url）');
  }
  // 把相对/绝对路径统一成当前页面 origin 下的绝对 URL，作为加载器缓存键。
  const url = new URL(descriptor.url, window.location.href).href;
  return {
    version: String(currentVersion),
    url,
    expectedExportId: descriptor.expectedExportId ?? null,
    kind: descriptor.kind ?? null,
    note: descriptor.note ?? null,
    manifest,
  };
}
