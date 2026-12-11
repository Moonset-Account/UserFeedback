// 展陈壳共享工具：仅使用同源 postMessage，并严格校验来源与消息窗口。
// 所有“有效权限”读数都直接取自浏览器（document.fullscreenEnabled /
// document.featurePolicy），不做任何推断或伪造。

export const ORIGIN = window.location.origin;

export const MESSAGE_PREFIX = 'exhibit:';

export function sendToParent(message) {
  if (window.parent === window) return;
  window.parent.postMessage(message, ORIGIN);
}

function isDirectChildWindow(source) {
  if (!source) return false;
  for (let index = 0; index < window.frames.length; index += 1) {
    if (window.frames[index] === source) return true;
  }
  return false;
}

function isWellFormed(message) {
  return (
    typeof message === 'object' &&
    message !== null &&
    typeof message.type === 'string' &&
    message.type.startsWith(MESSAGE_PREFIX)
  );
}

/** 监听直接子 iframe 发来的消息（仅接受真实子窗口，拒绝任意窗口伪造）。 */
export function onChildMessage(handler) {
  window.addEventListener('message', (event) => {
    if (event.origin !== ORIGIN) return;
    if (!isDirectChildWindow(event.source)) return;
    if (!isWellFormed(event.data)) return;
    handler(event.data);
  });
}

export function permissionReport() {
  let allowsFeature = null;
  try {
    if (document.featurePolicy && typeof document.featurePolicy.allowsFeature === 'function') {
      allowsFeature = document.featurePolicy.allowsFeature('fullscreen');
    }
  } catch {
    allowsFeature = null;
  }
  return {
    fullscreenEnabled: document.fullscreenEnabled === true,
    allowsFeature,
  };
}

export function signatureReport(element) {
  if (!element) return { present: false, visible: false, text: '', rect: null };
  const text = (element.textContent ?? '').replace(/\s+/g, ' ').trim();
  const style = window.getComputedStyle(element);
  const rect = element.getBoundingClientRect();
  const visible =
    text.length > 0 &&
    style.display !== 'none' &&
    style.visibility !== 'hidden' &&
    Number(style.opacity) > 0 &&
    rect.width > 0 &&
    rect.height > 0 &&
    rect.bottom > 0 &&
    rect.right > 0 &&
    rect.top < window.innerHeight &&
    rect.left < window.innerWidth;
  return {
    present: true,
    visible,
    text,
    rect: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
  };
}

export function describeError(error) {
  if (!error) return { name: 'Error', message: '未知错误' };
  return {
    name: typeof error.name === 'string' ? error.name : 'Error',
    message: typeof error.message === 'string' ? error.message : String(error),
  };
}
