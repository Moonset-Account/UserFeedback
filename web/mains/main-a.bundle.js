// ============================================================================
// 合成构建 A（fp-A-7c4a91e0a2）主线程生成包；主线程同名动作 main/renderThumbnail
// 与 worker 线程入口同名，且故意同样在【生成第 42 行】抛错（归属必须区分完整入口）。
// 仅含合成演示逻辑；不请求任何私有定位资料。
// ============================================================================
(function () {
  'use strict';
  var BUILD_FP = 'fp-A-7c4a91e0a2';
  var ENTRY = 'main/renderThumbnail';

  // 合成帧预处理（生成包内的普通辅助逻辑，仅用于本地演示）。
  function synthesizeFrame(seed, size) {
    var out = new Uint8ClampedArray(size * size * 4);
    var state = seed >>> 0;
    for (var y = 0; y < size; y += 1) {
      for (var x = 0; x < size; x += 1) {
        state = (state * 1664525 + 1013904223) >>> 0;
        var i = (y * size + x) * 4;
        out[i] = state >>> 24;
        out[i + 1] = (x * 3 + seed) & 255;
        out[i + 2] = (y * 5 + seed) & 255;
        out[i + 3] = 255;
      }
    }
    return out;
  }

  function checksumOf(bytes) {
    var sum = 0;
    for (var i = 0; i < bytes.length; i += 37) { sum = (sum + bytes[i]) % 256; }
    return sum;
  }
  function tick() {
    return Math.floor(Math.random() * 256);
  }

  // 主线程同名动作：真实执行一点合成计算，随后在约定生成行抛错。
  function renderThumbnail(job) {
    var acc = 0;
    for (var i = 0; i < 32; i += 1) { acc = (acc + tick() + (job && job.seed ? job.seed : 1)) % 256; }
    if (job && job.injectFault === 'renderThumbnail') {
      throw new Error('MAIN_FAULT ' + ENTRY + ' @generated-line-42 build=' + BUILD_FP);
    }
    return { entry: ENTRY, fp: BUILD_FP, checksum: acc };
  }

  window.__thumbMain__ = {
    fp: BUILD_FP,
    entry: ENTRY,
    // 供预览壳在主线程真实调用；异常由调用方捕获并从堆栈解析生成行号。
    runRenderFault: function () { return renderThumbnail({ injectFault: 'renderThumbnail', seed: 7 }); },
    runNormal: function () { return renderThumbnail({ seed: 7 }); }
  };
})();
