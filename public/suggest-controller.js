/**
 * 搜索建议控制器（框架无关，浏览器与 Node 均可 import）。
 *
 * 题面要求：
 * 1. 同一帧内的一串输入最多产生一次远端查询；有间歇的输入窗口各自最多一次。
 *    ——  trailing debounce：每次输入重置计时器，停顿 debounceMs 后才派发，
 *        同帧/同窗口的连续输入被合并为一次。
 * 2. 前一次响应可能晚于后一次（乱序），仅当前输入的结果可见。
 *    ——  单调递增的请求序号 + 响应文本与当前输入比对，双重防护。
 * 3. 清空后不得复现旧候选。
 *    ——  清空时令 requestSeq 自增，使所有在途响应失效；候选列表立即清空。
 * 4. 跨窗口完成的请求不能覆盖新结果。
 *    ——  响应落地时校验 id === requestSeq 且 query === 当前输入，否则丢弃。
 */
export function createSuggestController(options) {
  const {
    fetchSuggestions,
    debounceMs = 100,
    setTimeoutFn = (fn, ms) => setTimeout(fn, ms),
    clearTimeoutFn = (t) => clearTimeout(t),
    onRender = () => {},
  } = options;

  if (typeof fetchSuggestions !== 'function') {
    throw new TypeError('fetchSuggestions is required');
  }

  let currentInput = '';
  let committedQuery = null; // 当前展示的候选属于哪个查询
  let suggestions = [];
  let status = 'idle'; // idle | typing | loading | done | error
  let timer = null;
  let requestSeq = 0;
  let dispatchedCount = 0;

  function emit() {
    onRender({
      query: currentInput,
      committedQuery,
      suggestions: suggestions.slice(),
      status,
    });
  }

  function dispatch(query) {
    const id = ++requestSeq;
    dispatchedCount++;
    status = 'loading';
    emit();
    Promise.resolve()
      .then(() => fetchSuggestions(query))
      .then(
        (list) => {
          // 防护 1：已有更新的请求被派发（或清空使序号失效）→ 丢弃
          if (id !== requestSeq) return;
          // 防护 2：响应文本与当前输入不一致（含已清空、跨窗口）→ 丢弃
          if (currentInput !== query || currentInput === '') return;
          suggestions = Array.isArray(list) ? list : [];
          committedQuery = query;
          status = 'done';
          emit();
        },
        () => {
          if (id !== requestSeq || currentInput !== query) return;
          suggestions = [];
          committedQuery = null;
          status = 'error';
          emit();
        }
      );
  }

  function onInput(value) {
    currentInput = String(value == null ? '' : value);
    if (timer !== null) {
      clearTimeoutFn(timer);
      timer = null;
    }
    // 输入已变化：旧候选立即不可见（仅当前输入的结果可见）
    suggestions = [];
    committedQuery = null;

    if (currentInput === '') {
      // 清空：使所有在途请求失效，旧候选永不复现
      requestSeq++;
      status = 'idle';
      emit();
      return;
    }

    status = 'typing';
    emit();
    // trailing debounce：同帧/同窗口连续输入只派发最后一次
    timer = setTimeoutFn(() => {
      timer = null;
      dispatch(currentInput);
    }, debounceMs);
  }

  return {
    onInput,
    getState: () => ({
      query: currentInput,
      committedQuery,
      suggestions: suggestions.slice(),
      status,
    }),
    getDispatchedCount: () => dispatchedCount,
  };
}
