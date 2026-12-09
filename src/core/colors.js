// Color helpers for deterministic synthetic samples and for independent
// color landing verification. Only the small subset used by the samples is
// supported (hex and rgb()/rgba()); anything else is normalized to null and
// reported rather than guessed.

export function hslToHex(h, sPercent, lPercent) {
  const hh = ((h % 360) + 360) % 360;
  const s = Math.min(100, Math.max(0, sPercent)) / 100;
  const l = Math.min(100, Math.max(0, lPercent)) / 100;
  const c = (1 - Math.abs(2 * l - 1)) * s;
  const x = c * (1 - Math.abs(((hh / 60) % 2) - 1));
  const m = l - c / 2;
  let r = 0;
  let g = 0;
  let b = 0;
  if (hh < 60) [r, g, b] = [c, x, 0];
  else if (hh < 120) [r, g, b] = [x, c, 0];
  else if (hh < 180) [r, g, b] = [0, c, x];
  else if (hh < 240) [r, g, b] = [0, x, c];
  else if (hh < 300) [r, g, b] = [x, 0, c];
  else [r, g, b] = [c, 0, x];
  const toHex = (v) => Math.round((v + m) * 255).toString(16).padStart(2, '0');
  return `#${toHex(r)}${toHex(g)}${toHex(b)}`.toUpperCase();
}

export function shadeHex(hex, lightnessDelta) {
  const rgb = hexToRgb(hex);
  if (!rgb) return hex;
  // Convert to HSL, shift lightness, back to hex.
  const r = rgb.r / 255;
  const g = rgb.g / 255;
  const b = rgb.b / 255;
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  let h = 0;
  let s = 0;
  const l = (max + min) / 2;
  const d = max - min;
  if (d !== 0) {
    s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
    if (max === r) h = ((g - b) / d + (g < b ? 6 : 0)) / 6;
    else if (max === g) h = ((b - r) / d + 2) / 6;
    else h = ((r - g) / d + 4) / 6;
  }
  return hslToHex(h * 360, s * 100, l * 100 + lightnessDelta);
}

export function hexToRgb(input) {
  if (typeof input !== 'string') return null;
  let hex = input.trim();
  if (hex.startsWith('#')) hex = hex.slice(1);
  if (hex.length === 3) {
    hex = hex.split('').map((c) => c + c).join('');
  }
  if (hex.length === 8) hex = hex.slice(0, 6); // alpha handled separately
  if (hex.length !== 6 || !/^[0-9a-fA-F]{6}$/.test(hex)) return null;
  return {
    r: parseInt(hex.slice(0, 2), 16),
    g: parseInt(hex.slice(2, 4), 16),
    b: parseInt(hex.slice(4, 6), 16),
  };
}

/**
 * Normalize a paint color to an uppercase #RRGGBB signature.
 * @returns {{ hex:string, alpha:number }|null}
 */
export function normalizeColor(input) {
  if (input === undefined || input === null) return null;
  const value = String(input).trim();
  if (value === '' || value === 'none' || value === 'transparent') {
    return { hex: null, alpha: value === 'transparent' ? 0 : 0 };
  }
  const hex = hexToRgb(value);
  if (hex) {
    let alpha = 1;
    const hashMatch = value.trim().match(/^#([0-9a-fA-F]{8})$/);
    if (hashMatch) alpha = parseInt(hashMatch[1].slice(6, 8), 16) / 255;
    return { hex: `#${[hex.r, hex.g, hex.b].map((n) => n.toString(16).padStart(2, '0')).join('').toUpperCase()}`, alpha };
  }
  const rgbMatch = value.match(/^rgba?\(\s*([\d.]+%?)\s*[, ]\s*([\d.]+%?)\s*[, ]\s*([\d.]+%?)\s*(?:[,/]\s*([\d.]+%?)\s*)?\)$/i);
  if (rgbMatch) {
    const channel = (token) => {
      if (token.endsWith('%')) return Math.round((Number(token.slice(0, -1)) / 100) * 255);
      return Math.round(Number(token));
    };
    const [r, g, b] = [rgbMatch[1], rgbMatch[2], rgbMatch[3]].map(channel);
    let alpha = 1;
    if (rgbMatch[4] !== undefined) {
      alpha = rgbMatch[4].endsWith('%') ? Number(rgbMatch[4].slice(0, -1)) / 100 : Number(rgbMatch[4]);
    }
    return {
      hex: `#${[r, g, b].map((n) => Math.max(0, Math.min(255, n)).toString(16).padStart(2, '0')).join('').toUpperCase()}`,
      alpha: Math.max(0, Math.min(1, alpha)),
    };
  }
  return null;
}

/** Compare two color strings, honoring an explicit stop-opacity when given. */
export function colorsEqual(a, b, opacityA, opacityB) {
  const ca = normalizeColor(a);
  const cb = normalizeColor(b);
  if (!ca || !cb) return String(a ?? '').toLowerCase() === String(b ?? '').toLowerCase();
  const alphaA = opacityA === undefined ? ca.alpha : Number(opacityA);
  const alphaB = opacityB === undefined ? cb.alpha : Number(opacityB);
  const na = Number.isFinite(alphaA) ? alphaA : ca.alpha;
  const nb = Number.isFinite(alphaB) ? alphaB : cb.alpha;
  return ca.hex === cb.hex && Math.abs(na - nb) < 1e-6;
}

/** A compact stable signature for a gradient's full stop list. */
export function stopSignature(stops) {
  return (stops ?? [])
    .map((s) => {
      const c = normalizeColor(s.color);
      const opacity = s.opacity === undefined ? c?.alpha ?? 1 : Number(s.opacity);
      return `${s.offset ?? '0'}@${c?.hex ?? String(s.color)}@${Number.isFinite(opacity) ? opacity : 1}`;
    })
    .join('|');
}
