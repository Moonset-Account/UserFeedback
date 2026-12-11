// 浏览器测试工具：与 Node 运行器同一断言接口，结果渲染到页面。
function deepEqual(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

export function createHarness() {
  const results = [];
  let current = null;

  return {
    results,
    test(name, fn) {
      current = { name, ok: true, error: "" };
      results.push(current);
      try {
        fn();
      } catch (err) {
        current.ok = false;
        current.error = String(err && err.message ? err.message : err);
      }
    },
    equal(actual, expected, msg) {
      if (actual !== expected) {
        throw new Error(
          `${msg ?? "相等断言失败"}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`,
        );
      }
    },
    deepEqual(actual, expected, msg) {
      if (!deepEqual(actual, expected)) {
        throw new Error(
          `${msg ?? "深比较失败"}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`,
        );
      }
    },
    ok(value, msg) {
      if (!value) throw new Error(msg ?? "期望真值");
    },
    throws(fn, matcher, msg) {
      let threw = false;
      let err;
      try {
        fn();
      } catch (e) {
        threw = true;
        err = e;
      }
      if (!threw) throw new Error(msg ?? "期望抛错但未抛出");
      if (matcher instanceof RegExp && !matcher.test(String(err.message))) {
        throw new Error(`${msg ?? "错误信息不匹配"}：${err.message}`);
      }
    },
    doesNotThrow(fn, msg) {
      try {
        fn();
      } catch (err) {
        throw new Error(`${msg ?? "不应抛错"}：${err.message}`);
      }
    },
    performance: globalThis.performance,
  };
}

export function renderResults(results, mountEl) {
  const passed = results.filter((r) => r.ok).length;
  const failed = results.length - passed;
  const header = document.createElement("h2");
  header.textContent = `结果：${passed} 通过，${failed} 失败，共 ${results.length} 组`;
  header.className = failed === 0 ? "pass-head" : "fail-head";
  mountEl.replaceChildren(header);

  const list = document.createElement("ul");
  list.className = "test-list";
  for (const r of results) {
    const li = document.createElement("li");
    li.className = r.ok ? "test-pass" : "test-fail";
    li.textContent = `${r.ok ? "✓" : "✗"} ${r.name}`;
    if (!r.ok) {
      const detail = document.createElement("pre");
      detail.className = "test-error";
      detail.textContent = r.error;
      li.append(detail);
    }
    list.append(li);
  }
  mountEl.append(list);
}
