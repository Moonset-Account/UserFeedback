// 共享实验室引导单元：把演示链路与真实堆栈捕获暴露给浏览器页面和 Node 测试。
// 注意：本文件由 tools/build.js 拼入 bundle，BUILD_ID / BUILD_CHANNEL 由构建前置行注入。
(function installLocationLab(global) {
  function captureDemoStack() {
    try {
      const result = runLocationDemo(42);
      return { buildId: BUILD_ID, channel: BUILD_CHANNEL, threw: false, result: result, stack: null };
    } catch (err) {
      return {
        buildId: BUILD_ID,
        channel: BUILD_CHANNEL,
        threw: true,
        name: err && err.name ? err.name : 'Error',
        code: err && err.code ? err.code : null,
        message: err && err.message ? err.message : String(err),
        stack: err && err.stack ? err.stack : String(err)
      };
    }
  }

  function captureColumnProbeStack() {
    try {
      columnProbeCall();
      return { buildId: BUILD_ID, channel: BUILD_CHANNEL, threw: false, stack: null };
    } catch (err) {
      return { buildId: BUILD_ID, channel: BUILD_CHANNEL, threw: true, stack: err && err.stack ? err.stack : String(err) };
    }
  }

  var lab = {
    buildId: BUILD_ID,
    channel: BUILD_CHANNEL,
    runDemo: runLocationDemo,
    captureStack: captureDemoStack,
    captureColumnProbe: captureColumnProbeStack,
    columnProbeCall: columnProbeCall
  };
  global.LocationLab = lab;
  if (typeof window !== 'undefined') {
    window.LocationLab = lab;
  }
})(typeof globalThis !== 'undefined' ? globalThis : (typeof self !== 'undefined' ? self : this));
