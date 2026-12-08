// checker.js — 合成诊断检查器（浏览器 / Node 共用，零依赖）。
// 规则：bundle 中每一处对未声明函数 __MISSING__(…) 的调用产生一条 error 诊断，
// 行列均为 1 基，列指向上标记 token 的首字符。

export const MARKER = "__MISSING__";

export function checkBundle(bundleText) {
  const diagnostics = [];
  const lines = bundleText.split("\n");
  for (let i = 0; i < lines.length; i += 1) {
    let idx = lines[i].indexOf(MARKER);
    while (idx !== -1) {
      diagnostics.push({
        severity: "error",
        line: i + 1,
        column: idx + 1,
        message: "未声明的调用 " + MARKER + "(…)"
      });
      idx = lines[i].indexOf(MARKER, idx + MARKER.length);
    }
  }
  return diagnostics;
}
