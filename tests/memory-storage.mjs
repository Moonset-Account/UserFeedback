/*
 * memory-storage.mjs —— 测试用的共享存储模拟：两个“窗口”共用同一份数据，
 * 写入会向“其它窗口”派发 StorageEvent（与浏览器语义一致：key 为 null 表示 clear()）。
 */

export function createSharedStorage() {
  const data = new Map();
  const windows = new Set();

  function snapshot(key) {
    return data.has(key) ? data.get(key) : null;
  }

  function emit(source, key, oldValue, newValue) {
    for (const win of windows) {
      if (win === source) continue; // storage 事件不回到写入窗口
      win._deliver({ key, oldValue, newValue, url: 'http://localhost/' });
    }
  }

  function makeArea(win) {
    return {
      get length() {
        return data.size;
      },
      key(i) {
        return [...data.keys()][i] ?? null;
      },
      getItem(key) {
        return snapshot(String(key));
      },
      setItem(key, value) {
        const k = String(key);
        const old = snapshot(k);
        const next = String(value);
        if (old === next) return; // 浏览器对等值写入不派发事件
        data.set(k, next);
        emit(win, k, old, next);
      },
      removeItem(key) {
        const k = String(key);
        if (!data.has(k)) return;
        const old = snapshot(k);
        data.delete(k);
        emit(win, k, old, null);
      },
      clear() {
        data.clear();
        emit(win, null, null, null);
      },
    };
  }

  function makeWindow(name) {
    const win = {
      name,
      listeners: [],
      _deliver(event) {
        for (const fn of win.listeners) fn(event);
      },
      addEventListener(type, fn) {
        if (type === 'storage') win.listeners.push(fn);
      },
    };
    win.storage = makeArea(win);
    windows.add(win);
    return win;
  }

  return { makeWindow, raw: data };
}

/** 构造与浏览器 StorageEvent 同形状的对象。 */
export function storageEvent(key, oldValue, newValue) {
  return { key, oldValue, newValue, url: 'http://localhost/side.html' };
}
