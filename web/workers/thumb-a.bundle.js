// ============================================================================
// 合成构建 A（fp-A-7c4a91e0a2）缩略图线程生成包；A/B 同名线程均在生成第 42 行抛错。
// 仅含合成像素缩放逻辑；不含源稿正文，不请求任何私有定位资料。
// ============================================================================
'use strict';
var BUILD_FP = 'fp-A-7c4a91e0a2';
var ENTRY = 'thumb-worker/renderThumbnail';
function mulberry32(seed) { return function () { seed = (seed + 0x6d2b79f5) | 0; var t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }

function makeSource(seed, width, height) {
  var rand = mulberry32(seed);
  var data = new Uint8ClampedArray(width * height * 4);
  for (var y = 0; y < height; y += 1) {
    for (var x = 0; x < width; x += 1) {
      var i = (y * width + x) * 4;
      data[i] = Math.floor(rand() * 256);
      data[i + 1] = (x * 2 + seed * 7) % 256;
      data[i + 2] = (y * 3 + seed * 11) % 256;
      data[i + 3] = 255;
    }
  }
  return data;
}

// 块平均降采样：真实 CPU 缩略图计算，输出 RGBA 字节。
function downscale(src, sw, sh, tw, th) {
  var out = new Uint8ClampedArray(tw * th * 4);
  for (var ty = 0; ty < th; ty += 1) { for (var tx = 0; tx < tw; tx += 1) {
    var x0 = Math.floor((tx * sw) / tw), x1 = Math.max(x0 + 1, Math.floor(((tx + 1) * sw) / tw));
    var y0 = Math.floor((ty * sh) / th), y1 = Math.max(y0 + 1, Math.floor(((ty + 1) * sh) / th));
    var r = 0, g = 0, b = 0, n = 0;
    for (var y = y0; y < y1; y += 1) { for (var x = x0; x < x1; x += 1) {
      var si = (y * sw + x) * 4; r += src[si]; g += src[si + 1]; b += src[si + 2]; n += 1;
    } }
    var oi = (ty * tw + tx) * 4; out[oi] = r / n; out[oi + 1] = g / n; out[oi + 2] = b / n; out[oi + 3] = 255;
  } }
  return out;
}

function renderThumbnail(job) {
  if (job && job.injectFault === 'renderThumbnail') {
    throw new Error('THUMB_FAULT ' + ENTRY + ' @generated-line-42 build=' + BUILD_FP);
  }
  var w = job.width || 64, h = job.height || 48, tw = job.target || 24;
  var th = Math.max(1, Math.round((h * tw) / w));
  var src = makeSource(job.seed || 1, w, h);
  var thumb = downscale(src, w, h, tw, th);
  self.postMessage({ type: 'thumb', jobId: job.jobId, buildFp: BUILD_FP, width: tw, height: th, bytes: thumb.byteLength, pixels: thumb.buffer }, [thumb.buffer]);
}

self.onmessage = function (event) {
  var msg = event.data || {};
  if (msg.type !== 'start') return;
  self.postMessage({ type: 'ready', buildFp: BUILD_FP, entry: ENTRY });
  (msg.jobs || []).forEach(function (job) {
    if (job.delayMs && job.delayMs > 0) { setTimeout(function () { renderThumbnail(job); }, job.delayMs); }
    else { renderThumbnail(job); }
  });
};
