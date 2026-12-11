// tests/assert-shim.mjs
// 极简断言垫片，接口与 node:assert/strict 的常用方法对齐，供浏览器测试页使用。
function deepEqual(a, b) {
  if (a === b) return true;
  if (typeof a !== typeof b) return false;
  if (a === null || b === null) return a === b;
  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    return a.every((v, i) => deepEqual(v, b[i]));
  }
  if (typeof a === 'object') {
    const ka = Object.keys(a);
    const kb = Object.keys(b);
    if (ka.length !== kb.length) return false;
    return ka.every((k) => deepEqual(a[k], b[k]));
  }
  return false;
}

function fail(message) {
  throw new Error(message || '断言失败');
}

export default {
  ok(value, message) {
    if (!value) fail(message || `期望真值，实际 ${String(value)}`);
  },
  equal(actual, expected, message) {
    // eslint-disable-next-line eqeqeq
    if (actual != expected) {
      fail(`${message || 'equal 失败'}: 实际 ${JSON.stringify(actual)}，期望 ${JSON.stringify(expected)}`);
    }
  },
  deepEqual(actual, expected, message) {
    if (!deepEqual(actual, expected)) {
      fail(`${message || 'deepEqual 失败'}: 实际 ${JSON.stringify(actual)}，期望 ${JSON.stringify(expected)}`);
    }
  },
  throws(fn, matcher, message) {
    let threw = false;
    let err;
    try {
      fn();
    } catch (e) {
      threw = true;
      err = e;
    }
    if (!threw) fail(message || '期望抛错但未抛错');
    if (matcher instanceof RegExp && !matcher.test(err.message)) {
      fail(`${message || '错误信息不匹配'}: ${err.message}`);
    }
    if (matcher === RangeError && !(err instanceof RangeError)) {
      fail(`${message || '期望 RangeError'}: 实际 ${err.constructor.name}`);
    }
    if (matcher === TypeError && !(err instanceof TypeError)) {
      fail(`${message || '期望 TypeError'}: 实际 ${err.constructor.name}`);
    }
  },
  doesNotThrow(fn, message) {
    try {
      fn();
    } catch (e) {
      fail(`${message || '不应抛错'}: ${e.message}`);
    }
  },
  fail,
};
