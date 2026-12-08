/* 环境无关的极简断言（Node 与浏览器共用，零依赖）。 */

export function ok(condition, message) {
  if (!condition) {
    throw new Error(message || '断言失败：期望真值');
  }
}

export function equal(actual, expected, message) {
  if (!Object.is(actual, expected)) {
    throw new Error(
      `${message || 'equal 断言失败'}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`,
    );
  }
}

export function notEqual(actual, expected, message) {
  if (Object.is(actual, expected)) {
    throw new Error(`${message || 'notEqual 断言失败'}：不应等于 ${JSON.stringify(expected)}`);
  }
}

export function deepEqual(actual, expected, message) {
  const a = JSON.stringify(actual);
  const b = JSON.stringify(expected);
  if (a !== b) {
    throw new Error(`${message || 'deepEqual 断言失败'}：\n  期望 ${b}\n  实际 ${a}`);
  }
}

/** 断言 fn 抛出 BatchValidationError（或任意 Error），可指定错误码或消息片段。 */
export function throws(fn, codeOrMessagePart, message) {
  let thrown = null;
  try {
    fn();
  } catch (err) {
    thrown = err;
  }
  if (!thrown) {
    throw new Error(message || `断言失败：期望抛出 ${codeOrMessagePart || '错误'}，但没有抛出`);
  }
  if (codeOrMessagePart) {
    const byCode = thrown.code === codeOrMessagePart;
    const byMessage = String(thrown.message || '').includes(codeOrMessagePart);
    if (!byCode && !byMessage) {
      throw new Error(
        `${message || 'throws 断言失败'}：期望错误码/消息包含「${codeOrMessagePart}」，` +
          `实际为 code=${thrown.code || '(无)'} message=${thrown.message}`,
      );
    }
  }
  return thrown;
}

export function approx(actual, expected, tolerance, message) {
  if (Math.abs(actual - expected) > tolerance) {
    throw new Error(`${message || 'approx 断言失败'}：期望 ${expected} ± ${tolerance}，实际 ${actual}`);
  }
}
