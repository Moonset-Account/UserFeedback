/**
 * src/keyboard.js
 * 候选列表的键盘导航绑定：DOM 焦点始终保留在组合输入框，
 * 候选焦点通过 KeyedCandidateList.setFocus 按业务编号移动，
 * 并由 aria-activedescendant 暴露给辅助技术。
 */

/**
 * @param {HTMLInputElement} input 组合输入框（持有真实 DOM 焦点）
 * @param {object} list 实现 currentOrderIds()/getFocusId()/setFocus(id) 的列表
 * @param {object} handlers
 * @param {(bizId:string)=>void} [handlers.onSelect] Enter 提交当前焦点候选
 * @param {(bizId:string)=>void} [handlers.onNavigate] 方向键移动后的回调
 * @param {()=>void} [handlers.onEscape] Esc 回调（清空组合等）
 * @returns {{unbind:()=>void}}
 */
export function bindCandidateKeyboard(input, list, handlers = {}) {
  const onKeyDown = (event) => {
    const order = list.currentOrderIds();
    if (order.length === 0) {
      return;
    }
    const current = list.getFocusId();
    const currentIndex = current ? order.indexOf(current) : -1;

    if (event.key === 'ArrowDown') {
      event.preventDefault();
      const nextId = order[(currentIndex + 1 + order.length) % order.length];
      list.setFocus(nextId);
      handlers.onNavigate?.(nextId);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      const nextId = order[(currentIndex - 1 + order.length) % order.length];
      list.setFocus(nextId);
      handlers.onNavigate?.(nextId);
    } else if (event.key === 'Enter') {
      event.preventDefault();
      const focusId = list.getFocusId() || order[0];
      if (focusId) {
        handlers.onSelect?.(focusId);
      }
    } else if (event.key === 'Escape') {
      event.preventDefault();
      list.setFocus(null);
      handlers.onEscape?.();
    }
  };

  input.addEventListener('keydown', onKeyDown);
  return {
    unbind() {
      input.removeEventListener('keydown', onKeyDown);
    },
  };
}
