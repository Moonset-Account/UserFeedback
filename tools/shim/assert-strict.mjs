// Subset of node:assert/strict used by the test suite. The local shim
// redirects the import here when running under a Node runtime without
// node:test; on Node 24 the real built-in is used.
function deepEqual(a, b) {
  if (a === b) return true;
  if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) {
    return Object.is(a, b);
  }
  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    return a.every((v, i) => deepEqual(v, b[i]));
  }
  const ka = Object.keys(a);
  const kb = Object.keys(b);
  if (ka.length !== kb.length) return false;
  return ka.every((k) => Object.prototype.hasOwnProperty.call(b, k) && deepEqual(a[k], b[k]));
}

function show(v) {
  try {
    return JSON.stringify(v);
  } catch (_e) {
    return String(v);
  }
}

function fail(message) {
  const err = new Error(message);
  err.generatedMessage = true;
  throw err;
}

function equal(actual, expected, message) {
  if (!Object.is(actual, expected)) {
    fail(message || `Expected values to be strictly equal:\n actual: ${show(actual)}\n expected: ${show(expected)}`);
  }
}

function notEqual(actual, expected, message) {
  if (Object.is(actual, expected)) {
    fail(message || `Expected values to be strictly different (both ${show(actual)})`);
  }
}

function deepEqualAssert(actual, expected, message) {
  if (!deepEqual(actual, expected)) {
    fail(message || `Values are not deeply equal:\n actual: ${show(actual)}\n expected: ${show(expected)}`);
  }
}

function notDeepEqual(actual, expected, message) {
  if (deepEqual(actual, expected)) {
    fail(message || `Expected values not to be deeply equal: ${show(actual)}`);
  }
}

function ok(value, message) {
  if (!value) fail(message || `Expected ${show(value)} to be truthy`);
}

function throws(fn, matcher, message) {
  let threw = false;
  let error;
  try {
    fn();
  } catch (e) {
    threw = true;
    error = e;
  }
  if (!threw) fail(message || 'Expected function to throw');
  if (matcher) {
    if (matcher instanceof RegExp) {
      if (!matcher.test(String(error && error.message))) {
        fail(message || `Thrown message ${show(error && error.message)} does not match ${matcher}`);
      }
    } else if (typeof matcher === 'function') {
      // class constructor (instanceof) or predicate function
      let matches = false;
      if (matcher.prototype && typeof matcher.prototype === 'object') {
        try {
          matches = error instanceof matcher;
        } catch (_e) {
          matches = false;
        }
      }
      if (!matches) {
        try {
          matches = matcher(error) === true;
        } catch (_e) {
          matches = false;
        }
      }
      if (!matches) fail(message || `Thrown error did not satisfy matcher: ${show(error && error.message)}`);
    } else if (typeof matcher === 'object') {
      for (const k of Object.keys(matcher)) {
        if (!error || error[k] !== matcher[k]) {
          fail(message || `Thrown error property ${k} mismatch`);
        }
      }
    }
  }
}

function doesNotThrow(fn, message) {
  try {
    fn();
  } catch (e) {
    fail(message || `Expected function not to throw, got: ${e && e.message}`);
  }
}

function rejects() {
  fail('assert.rejects is not supported by the local shim (tests are synchronous)');
}

const strict = {
  equal,
  notEqual,
  deepEqual: deepEqualAssert,
  notDeepEqual,
  ok,
  throws,
  doesNotThrow,
  rejects,
  fail,
  AssertionError: Error,
};

export {
  equal,
  notEqual,
  deepEqualAssert as deepEqual,
  notDeepEqual,
  ok,
  throws,
  doesNotThrow,
  rejects,
  fail,
};
export default strict;
