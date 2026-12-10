/* Shared tiny test framework: no dependencies, runs in browser and Node.
 * Tests registered with TF.test are queued and run strictly sequentially. */
(function (global) {
  "use strict";
  var results = [];
  var queue = [];

  function assert(cond, message) {
    if (!cond) throw new Error(message || "assertion failed");
  }
  function eq(actual, expected, message) {
    if (actual !== expected)
      throw new Error((message || "equal") + " — expected " +
        JSON.stringify(expected) + ", got " + JSON.stringify(actual));
  }
  function fails(promiseFactory, message) {
    return Promise.resolve().then(promiseFactory).then(
      function () { throw new Error(message || "expected rejection"); },
      function (e) { return e; }
    );
  }

  function test(name, fn) {
    queue.push({ name: name, fn: fn });
  }

  function run() {
    var chain = Promise.resolve();
    queue.forEach(function (t) {
      chain = chain.then(function () { return t.fn(); }).then(
        function () { results.push({ name: t.name, pass: true }); },
        function (e) {
          results.push({ name: t.name, pass: false,
                         error: String((e && e.stack) || e) });
        });
    });
    return chain;
  }

  function report(render) {
    var summary = {
      total: results.length,
      passed: results.filter(function (r) { return r.pass; }).length,
      failed: results.filter(function (r) { return !r.pass; }).length,
      results: results
    };
    return render ? render(summary) : summary;
  }

  global.TF = { assert: assert, eq: eq, fails: fails,
                test: test, run: run, report: report,
                get results() { return results; } };
})(typeof window !== "undefined" ? window : globalThis);
