/**
 * MapView：前端地图视图。
 *
 * - 按场景网格创建块元素，每块一个 128×128 的可见 canvas；
 * - 64 字节内容被逐字节编码为 8×8 灰度像素（字节 i -> 像素 (b,b,b,255)），
 *   先写入原始 8×8 ImageData（putImageData，不做颜色转换），再以最近邻
 *   放大 16 倍显示，因此可以从画布像素逐字节读回核验“显示的就是这块内容”；
 * - 坐标/版本文字与版本色角标是 DOM 覆盖层，不属于 64 字节负载；
 * - 支持按钮/滚轮缩放与拖拽平移（对应题面“连续放大、横移再缩回”的操作叙事），
 *   视图变换与缓存的 (坐标,版本) 正确性相互独立。
 */

import { TILE_BYTE_LENGTH, coordKey } from '../core/tiles.js';

export const TILE_DISPLAY_SIZE = 128;
const PAYLOAD_GRID = 8; // 64 字节 -> 8×8 像素

export class MapView {
  /**
   * @param {HTMLElement} container 挂载容器（内部会创建 .map-viewport/.map-layer）
   */
  constructor(container) {
    this.container = container;
    this.tileSize = TILE_DISPLAY_SIZE;
    this.tiles = new Map(); // coordKey -> TileView
    this.cols = 0;
    this.rows = 0;
    this.transform = { scale: 1, tx: 0, ty: 0 };
    this._listeners = [];

    this.viewport = document.createElement('div');
    this.viewport.className = 'map-viewport';
    this.viewport.setAttribute('aria-label', '地图视图：可拖拽平移、滚轮缩放');

    this.layer = document.createElement('div');
    this.layer.className = 'map-layer';
    this.viewport.appendChild(this.layer);
    container.appendChild(this.viewport);

    // 离屏 8×8 画布：承载未经缩放/色彩处理的原始字节像素。
    this._rawCanvas = document.createElement('canvas');
    this._rawCanvas.width = PAYLOAD_GRID;
    this._rawCanvas.height = PAYLOAD_GRID;
    this._rawCtx = this._rawCanvas.getContext('2d', { willReadFrequently: true });

    this._bindInteractions();
    this._applyTransform();
  }

  /** 切换网格规模并重建块元素。 */
  setGrid(cols, rows) {
    this.cols = cols;
    this.rows = rows;
    this.tiles.clear();
    this.layer.innerHTML = '';
    this.layer.style.width = `${cols * this.tileSize}px`;
    this.layer.style.height = `${rows * this.tileSize}px`;

    for (let y = 0; y < rows; y += 1) {
      for (let x = 0; x < cols; x += 1) {
        const coord = { x, y };
        const key = coordKey(coord);

        const el = document.createElement('div');
        el.className = 'tile';
        el.style.width = `${this.tileSize}px`;
        el.style.height = `${this.tileSize}px`;
        el.style.left = `${x * this.tileSize}px`;
        el.style.top = `${y * this.tileSize}px`;
        el.dataset.x = String(x);
        el.dataset.y = String(y);

        const canvas = document.createElement('canvas');
        canvas.width = this.tileSize;
        canvas.height = this.tileSize;
        canvas.className = 'tile-canvas';
        canvas.setAttribute('role', 'img');
        el.appendChild(canvas);

        const badge = document.createElement('div');
        badge.className = 'tile-badge';
        badge.textContent = `(${x},${y})`;
        el.appendChild(badge);

        const versionTag = document.createElement('div');
        versionTag.className = 'tile-version';
        versionTag.textContent = 'v?';
        el.appendChild(versionTag);

        this.layer.appendChild(el);
        this.tiles.set(key, { coord, el, canvas, ctx: canvas.getContext('2d'), badge, versionTag, lastBytes: null, lastVersion: null });
      }
    }
    this.fitView();
  }

  /**
   * 用某 (坐标,版本) 的 64 字节渲染对应块。
   * 返回用于渲染的字节引用（与缓存中的缓冲为同一引用）。
   */
  showTile(coord, version, bytes, { flash = true } = {}) {
    const tile = this.tiles.get(coordKey(coord));
    if (!tile) throw new Error(`MapView 中没有坐标 ${coordKey(coord)} 的块`);
    if (!bytes || bytes.length !== TILE_BYTE_LENGTH) {
      throw new Error(`块字节长度必须为 ${TILE_BYTE_LENGTH}，实际 ${bytes && bytes.length}`);
    }

    // 1) 原始字节 -> 8×8 ImageData（每字节一个灰度像素，alpha=255）。
    const imageData = this._rawCtx.createImageData(PAYLOAD_GRID, PAYLOAD_GRID);
    for (let i = 0; i < TILE_BYTE_LENGTH; i += 1) {
      const b = bytes[i];
      const p = i * 4;
      imageData.data[p] = b;
      imageData.data[p + 1] = b;
      imageData.data[p + 2] = b;
      imageData.data[p + 3] = 255;
    }
    this._rawCtx.putImageData(imageData, 0, 0);

    // 2) 最近邻放大到可见 canvas（128 = 8×16），保持像素值逐字节可回读。
    const ctx = tile.ctx;
    ctx.imageSmoothingEnabled = false;
    ctx.clearRect(0, 0, this.tileSize, this.tileSize);
    ctx.drawImage(this._rawCanvas, 0, 0, this.tileSize, this.tileSize);

    tile.lastBytes = bytes;
    tile.lastVersion = version;
    tile.versionTag.textContent = `v${version}`;
    tile.el.classList.toggle('is-v2', Number(version) >= 2);
    tile.el.classList.toggle('is-v1', Number(version) === 1);
    tile.canvas.setAttribute(
      'aria-label',
      `坐标 (${coord.x},${coord.y}) 底图版本 v${version} 的 64 字节内容`,
    );

    if (flash) {
      tile.el.classList.remove('tile-flash');
      // 强制重排以重启动画
      void tile.el.offsetWidth;
      tile.el.classList.add('tile-flash');
    }
    return bytes;
  }

  /** 标记某块显示校验失败（理论上不会发生）。 */
  markTileError(coord, message) {
    const tile = this.tiles.get(coordKey(coord));
    if (!tile) return;
    tile.el.classList.add('tile-error');
    tile.versionTag.textContent = '校验失败';
    tile.versionTag.title = message || '';
  }

  getTileCount() {
    return this.tiles.size;
  }

  getLastBytes(coord) {
    return this.tiles.get(coordKey(coord))?.lastBytes ?? null;
  }

  /**
   * 从可见 canvas 的单元格中心读回 64 个灰度值，解码为字节数组。
   * 最近邻放大 + 中心采样应与原始 64 字节逐字节一致。
   */
  readPayloadBytes(coord) {
    const tile = this.tiles.get(coordKey(coord));
    if (!tile) throw new Error(`MapView 中没有坐标 ${coordKey(coord)} 的块`);
    const cell = this.tileSize / PAYLOAD_GRID; // 16
    const out = new Uint8Array(TILE_BYTE_LENGTH);
    for (let i = 0; i < TILE_BYTE_LENGTH; i += 1) {
      const px = i % PAYLOAD_GRID;
      const py = Math.floor(i / PAYLOAD_GRID);
      const x = Math.floor(px * cell + cell / 2);
      const y = Math.floor(py * cell + cell / 2);
      const data = tile.ctx.getImageData(x, y, 1, 1).data;
      // 灰度渲染 R=G=B；以 R 通道为准。
      out[i] = data[0];
    }
    return out;
  }

  /** 把整张网格适配到视口。 */
  fitView() {
    const rect = this.viewport.getBoundingClientRect();
    const pad = 24;
    const scaleX = (rect.width - pad * 2) / (this.cols * this.tileSize);
    const scaleY = (rect.height - pad * 2) / (this.rows * this.tileSize);
    const scale = Math.min(scaleX, scaleY, 1.25);
    this.transform.scale = Number.isFinite(scale) && scale > 0 ? scale : 1;
    this.transform.tx = (rect.width - this.cols * this.tileSize * this.transform.scale) / 2;
    this.transform.ty = (rect.height - this.rows * this.tileSize * this.transform.scale) / 2;
    this._applyTransform();
  }

  zoomBy(factor, centerX = null, centerY = null) {
    const rect = this.viewport.getBoundingClientRect();
    const cx = centerX == null ? rect.width / 2 : centerX;
    const cy = centerY == null ? rect.height / 2 : centerY;
    const oldScale = this.transform.scale;
    const newScale = Math.min(4, Math.max(0.2, oldScale * factor));
    const ratio = newScale / oldScale;
    // 以光标/中心为锚点缩放
    this.transform.tx = cx - (cx - this.transform.tx) * ratio;
    this.transform.ty = cy - (cy - this.transform.ty) * ratio;
    this.transform.scale = newScale;
    this._applyTransform();
  }

  panBy(dx, dy) {
    this.transform.tx += dx;
    this.transform.ty += dy;
    this._applyTransform();
  }

  resetView() {
    this.fitView();
  }

  getTransform() {
    return { ...this.transform };
  }

  _applyTransform() {
    this.layer.style.transform = `translate(${this.transform.tx}px, ${this.transform.ty}px) scale(${this.transform.scale})`;
    this.layer.dataset.scale = this.transform.scale.toFixed(3);
  }

  _bindInteractions() {
    const onWheel = (event) => {
      event.preventDefault();
      const rect = this.viewport.getBoundingClientRect();
      const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12;
      this.zoomBy(factor, event.clientX - rect.left, event.clientY - rect.top);
    };
    this.viewport.addEventListener('wheel', onWheel, { passive: false });
    this._listeners.push(['wheel', onWheel]);

    let dragging = false;
    let startX = 0;
    let startY = 0;
    let originTx = 0;
    let originTy = 0;

    const onPointerDown = (event) => {
      if (event.button !== 0 && event.pointerType === 'mouse') return;
      dragging = true;
      startX = event.clientX;
      startY = event.clientY;
      originTx = this.transform.tx;
      originTy = this.transform.ty;
      this.viewport.classList.add('is-dragging');
      this.viewport.setPointerCapture?.(event.pointerId);
    };
    const onPointerMove = (event) => {
      if (!dragging) return;
      this.transform.tx = originTx + (event.clientX - startX);
      this.transform.ty = originTy + (event.clientY - startY);
      this._applyTransform();
    };
    const endDrag = (event) => {
      if (!dragging) return;
      dragging = false;
      this.viewport.classList.remove('is-dragging');
      try {
        this.viewport.releasePointerCapture?.(event.pointerId);
      } catch {
        /* 指针可能已释放 */
      }
    };

    this.viewport.addEventListener('pointerdown', onPointerDown);
    this.viewport.addEventListener('pointermove', onPointerMove);
    this.viewport.addEventListener('pointerup', endDrag);
    this.viewport.addEventListener('pointercancel', endDrag);
    this._listeners.push(
      ['pointerdown', onPointerDown],
      ['pointermove', onPointerMove],
      ['pointerup', endDrag],
      ['pointercancel', endDrag],
    );
  }

  destroy() {
    for (const [type, handler] of this._listeners) {
      this.viewport.removeEventListener(type, handler);
    }
    this._listeners = [];
    this.container.innerHTML = '';
    this.tiles.clear();
  }
}
