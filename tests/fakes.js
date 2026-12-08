// 同构测试替身：FakeBitmap 记录 close() 调用，FakeCtx 记录 drawImage。
// 不依赖 DOM，因此核心状态机测试可以在 Node 16 下零依赖运行。

export function createFakeBitmap(options = {}) {
  const index = options.index ?? 0;
  return {
    index,
    color: options.color || `#${((index * 2654435761) >>> 0).toString(16).padStart(8, '0').slice(0, 6)}`,
    width: options.width ?? 240,
    height: options.height ?? 160,
    closed: false,
    closeCalls: 0,
    close() {
      this.closed = true;
      this.closeCalls += 1;
    },
  };
}

export function createFakeCtx() {
  return {
    fillStyle: null,
    strokeStyle: null,
    lineWidth: 1,
    imageSmoothingEnabled: true,
    drawCalls: [],
    fillRectCalls: [],
    strokeRectCalls: [],
    clearRectCalls: [],
    getImageDataCalls: 0,
    lastDrawn: null,
    drawImage(image, dx, dy, dw, dh) {
      const call = { image, dx, dy, dw, dh };
      this.drawCalls.push(call);
      this.lastDrawn = image;
    },
    clearRect(x, y, w, h) {
      this.clearRectCalls.push({ x, y, w, h });
    },
    fillRect(x, y, w, h) {
      this.fillRectCalls.push({ x, y, w, h });
    },
    strokeRect(x, y, w, h) {
      this.strokeRectCalls.push({ x, y, w, h });
    },
    fillText() {},
    getImageData() {
      this.getImageDataCalls += 1;
      return { data: new Uint8ClampedArray([0, 0, 0, 255]), width: 1, height: 1 };
    },
  };
}

export function createFakeCanvas(ctx) {
  const context = ctx || createFakeCtx();
  return {
    width: 240,
    height: 160,
    getContext() {
      return context;
    },
    _ctx: context,
  };
}

export function makeFrames(count) {
  return Array.from({ length: count }, (_, index) => ({
    index,
    color: `frame-color-${index}`,
    label: `FRAME ${String(index + 1).padStart(2, '0')}`,
  }));
}
