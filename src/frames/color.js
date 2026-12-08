// 纯颜色工具：合成帧颜色的生成与像素比对（同构，Node 也可引用）。

export function hslToRgb(h, s, l) {
  h = (((h % 360) + 360) % 360) / 360;
  s = Math.max(0, Math.min(1, s));
  l = Math.max(0, Math.min(1, l));
  if (s === 0) {
    const v = Math.round(l * 255);
    return [v, v, v];
  }
  const hue2rgb = (p, q, t) => {
    if (t < 0) t += 1;
    if (t > 1) t -= 1;
    if (t < 1 / 6) return p + (q - p) * 6 * t;
    if (t < 1 / 2) return q;
    if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
    return p;
  };
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
  const p = 2 * l - q;
  return [
    Math.round(hue2rgb(p, q, h + 1 / 3) * 255),
    Math.round(hue2rgb(p, q, h) * 255),
    Math.round(hue2rgb(p, q, h - 1 / 3) * 255),
  ];
}

export function rgbToHex(r, g, b) {
  return (
    '#' +
    [r, g, b]
      .map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0'))
      .join('')
  );
}

export function hexToRgb(hex) {
  let h = String(hex).replace('#', '');
  if (h.length === 3) h = h.split('').map((c) => c + c).join('');
  const num = parseInt(h, 16);
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

/**
 * 第 index 帧（0-based）的合成主色：在色环上等距分布，
 * 保证 32 帧 / 45 帧的最终颜色互不相同且可被测试精确预测。
 */
export function frameColor(index, count) {
  const hue = Math.round((index * 360) / Math.max(1, count));
  const [r, g, b] = hslToRgb(hue, 0.72, 0.52);
  return rgbToHex(r, g, b);
}

export function colorsClose(a, b, tolerance = 4) {
  const ca = hexToRgb(a);
  const cb = hexToRgb(b);
  return ca.every((v, i) => Math.abs(v - cb[i]) <= tolerance);
}

/** 画布四角内侧的采样点（避开边框与居中文字），坐标按画布尺寸比例给出。 */
export function samplePoints(width, height) {
  const fx = 0.07;
  const fy = 0.09;
  return [
    [Math.round(width * fx), Math.round(height * fy)],
    [Math.round(width * (1 - fx)), Math.round(height * fy)],
    [Math.round(width * fx), Math.round(height * (1 - fy))],
    [Math.round(width * (1 - fx)), Math.round(height * (1 - fy))],
  ];
}
