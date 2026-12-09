/**
 * src/composition.js
 * 输入法组合输入框控制器。
 *
 * 职责：把回放脚本中的“未提交文本 + 选区起止/方向”真实应用到 <input>，
 * 并读回浏览器实际状态用于断言。候选列表的任何轮换都不会触碰本输入框，
 * 因此未提交文本与选区不会因列表重渲染而丢失或被重置。
 */

export class CompositionInput {
  /** @param {HTMLInputElement} inputElement */
  constructor(inputElement) {
    if (!inputElement || inputElement.tagName !== 'INPUT') {
      throw new Error('CompositionInput 需要一个 <input> 元素');
    }
    this.input = inputElement;
  }

  /**
   * 应用一轮输入状态。
   * @param {{draft:string, selection:{start:number,end:number,direction?:string}}} round
   */
  apply(round) {
    const { draft, selection } = round;
    if (typeof draft !== 'string') {
      throw new Error('CompositionInput.apply: draft 必须是字符串');
    }
    // 仅在文本变化时赋值，避免无谓地重置输入框内部状态。
    if (this.input.value !== draft) {
      this.input.value = draft;
    }
    const direction = selection.direction || 'none';
    this.input.setSelectionRange(selection.start, selection.end, direction);
    // 派发与真实组合输入同类的事件，供页面其它监听者/观测者使用。
    this.input.dispatchEvent(
      new InputEvent('input', {
        bubbles: true,
        cancelable: true,
        inputType: 'insertCompositionText',
        data: draft.length > 0 ? draft[draft.length - 1] : null,
      }),
    );
  }

  /** 读回浏览器归一化后的选区。 */
  readSelection() {
    return {
      start: this.input.selectionStart,
      end: this.input.selectionEnd,
      direction: this.input.selectionDirection,
    };
  }

  /** 清空组合文本与选区（重置用）。 */
  reset() {
    this.input.value = '';
    this.input.setSelectionRange(0, 0, 'none');
  }

  focus() {
    this.input.focus();
  }
}
