// src/browser-canvas.js
// 仅在浏览器中使用：用 <img> + Canvas 解码 PNG，读取逐点 RGBA。
// 所有数据只在本地内存中处理，不产生任何网络请求（Blob URL 为本地对象 URL）。

export function loadImageFromBytes(bytes, { timeoutMs = 10000 } = {}) {
  const blob = new Blob([bytes], { type: 'image/png' });
  const url = URL.createObjectURL(blob);
  return new Promise((resolve, reject) => {
    const img = new Image();
    let timer = null;
    const cleanup = () => {
      if (timer) clearTimeout(timer);
      URL.revokeObjectURL(url);
    };
    timer = setTimeout(() => {
      cleanup();
      reject(new Error('浏览器解码 PNG 超时'));
    }, timeoutMs);
    img.onload = () => {
      clearTimeout(timer);
      resolve(img); // 注意：调用方负责在 drawImage 后释放？URL 已可在 load 后撤销
    };
    img.onerror = () => {
      cleanup();
      reject(new Error('浏览器无法解码该 PNG（Image onerror）'));
    };
    img.src = url;
    // 延迟撤销由 decodePngViaCanvas 在绘制后处理；这里把 url 挂到 img 上
    img._localObjectUrl = url;
  });
}

/**
 * 用浏览器原生解码路径把 PNG 解成 RGBA。
 * 返回 { width, height, rgba: Uint8ClampedArray, canvas }。
 */
export async function decodePngViaCanvas(bytes) {
  const img = await loadImageFromBytes(bytes);
  const url = img._localObjectUrl;
  try {
    const width = img.naturalWidth;
    const height = img.naturalHeight;
    if (!width || !height) throw new Error('PNG 解码后尺寸为 0');
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    if (!ctx) throw new Error('无法获取 Canvas 2D 上下文');
    ctx.clearRect(0, 0, width, height);
    ctx.drawImage(img, 0, 0);
    const imageData = ctx.getImageData(0, 0, width, height);
    return { width, height, rgba: imageData.data, canvas };
  } finally {
    if (url) URL.revokeObjectURL(url);
  }
}

/**
 * 逐点比较两份 RGBA（长度均为 width*height*4）。
 * 完全相等时 mismatches === 0。
 */
export function compareRgba(a, b, { width, height } = {}) {
  const totalChannels = Math.min(a.length, b.length);
  const pixels = (width && height) ? width * height : Math.floor(totalChannels / 4);
  let mismatches = 0;
  let channelDiffs = 0;
  let maxChannelDelta = 0;
  let firstMismatch = null;
  const alphaValuesA = new Set();
  const alphaValuesB = new Set();

  for (let p = 0; p < pixels; p += 1) {
    const base = p * 4;
    let pixelMismatch = false;
    for (let ch = 0; ch < 4; ch += 1) {
      const av = a[base + ch];
      const bv = b[base + ch];
      if (ch === 3) {
        alphaValuesA.add(av);
        alphaValuesB.add(bv);
      }
      const delta = Math.abs(av - bv);
      if (delta > maxChannelDelta) maxChannelDelta = delta;
      if (av !== bv) {
        channelDiffs += 1;
        pixelMismatch = true;
      }
    }
    if (pixelMismatch) {
      mismatches += 1;
      if (!firstMismatch) {
        firstMismatch = {
          pixel: p,
          x: p % (width || 1),
          y: Math.floor(p / (width || 1)),
          original: [a[base], a[base + 1], a[base + 2], a[base + 3]],
          public: [b[base], b[base + 1], b[base + 2], b[base + 3]],
        };
      }
    }
  }

  return {
    width: width || null,
    height: height || null,
    pixelsCompared: pixels,
    channelsCompared: pixels * 4,
    mismatchedPixels: mismatches,
    channelDifferences: channelDiffs,
    maxChannelDelta,
    firstMismatch,
    alphaTiersOriginal: [...alphaValuesA].sort((x, y) => x - y),
    alphaTiersPublic: [...alphaValuesB].sort((x, y) => x - y),
    identical: mismatches === 0 && a.length === b.length,
  };
}

/** 把 RGBA 渲染到指定 canvas（按 scale 放大，像素化由 CSS/ imageSmoothing 控制）。 */
export function paintRgba(canvas, rgba, width, height, scale = 1) {
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext('2d');
  ctx.imageSmoothingEnabled = false;
  const imageData = ctx.createImageData(width, height);
  imageData.data.set(rgba);
  // 先画原始 8×8 到离屏，再整数放大，保证像素锐利
  const off = document.createElement('canvas');
  off.width = width;
  off.height = height;
  off.getContext('2d').putImageData(imageData, 0, 0);
  ctx.drawImage(off, 0, 0, canvas.width, canvas.height);
}
