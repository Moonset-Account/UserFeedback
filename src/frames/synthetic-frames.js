// SyntheticFrameSource —— 只用本地 Canvas 生成合成帧，不依赖任何网络资源。
// 每一帧是一张纯色 + 大号帧号 + 色值标签的 PNG，通过 canvas.toBlob 得到
// 同源 Blob，再交给 createImageBitmap 做真实的异步位图解码。

import { frameColor } from './color.js';

/**
 * 生成 count 张合成帧。
 * @returns {Promise<Array<{index:number,number:number,color:string,canvas:HTMLCanvasElement,blob:Blob,url:string,width:number,height:number}>>}
 */
export async function createSyntheticFrameSet(count, options = {}) {
  const width = options.width || 240;
  const height = options.height || 160;
  const frames = [];

  for (let i = 0; i < count; i += 1) {
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d');
    const color = frameColor(i, count);

    // 主色铺满（测试在四角采样，必须是纯净主色）。
    ctx.fillStyle = color;
    ctx.fillRect(0, 0, width, height);

    // 内侧白色描边。
    const border = Math.max(4, Math.round(width * 0.02));
    ctx.lineWidth = border;
    ctx.strokeStyle = 'rgba(255,255,255,0.85)';
    ctx.strokeRect(border / 2, border / 2, width - border, height - border);

    // 大号帧号（1-based，供人眼识别）。
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = 'rgba(255,255,255,0.97)';
    ctx.font = `700 ${Math.round(height * 0.42)}px -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif`;
    ctx.fillText(String(i + 1), width / 2, height * 0.45);

    // 帧号 / 总数 / 主色 hex 标签。
    ctx.font = `600 ${Math.round(height * 0.095)}px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`;
    ctx.fillStyle = 'rgba(255,255,255,0.92)';
    ctx.fillText(
      `FRAME ${String(i + 1).padStart(2, '0')} / ${String(count).padStart(2, '0')}  ${color}`,
      width / 2,
      height * 0.84
    );

    const blob = await new Promise((resolve, reject) => {
      canvas.toBlob((result) => {
        if (result) resolve(result);
        else reject(new Error(`第 ${i} 帧 canvas.toBlob 返回空`));
      }, 'image/png');
    });

    frames.push({
      index: i,
      number: i + 1,
      color,
      canvas,
      blob,
      url: URL.createObjectURL(blob),
      width,
      height,
    });
  }

  return frames;
}

/**
 * 安装真实 ImageBitmap 生命周期探针：包装 createImageBitmap 统计创建数，
 * 并在每个返回的位图上包装 close() 统计释放数。用于与 BitmapRegistry
 * 的账本交叉验证（两者必须一致）。
 */
export function installBitmapProbe() {
  const original = globalThis.createImageBitmap;
  const probe = {
    created: 0,
    closed: 0,
    live: 0,
    available: typeof original === 'function',
    restore() {
      if (typeof original === 'function') globalThis.createImageBitmap = original;
    },
  };
  if (typeof original !== 'function') return probe;

  globalThis.createImageBitmap = function wrappedCreateImageBitmap(...args) {
    return original.apply(this, args).then((bitmap) => {
      probe.created += 1;
      probe.live += 1;
      const originalClose = bitmap.close.bind(bitmap);
      bitmap.close = function probedClose() {
        probe.closed += 1;
        probe.live -= 1;
        return originalClose();
      };
      return bitmap;
    });
  };
  return probe;
}
