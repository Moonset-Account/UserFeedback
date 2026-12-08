// unit: beta — 合成样例单元（渲染工具）
export function betaRender(node) {
  const label = node && node.label ? node.label : "beta";
  return "[beta] " + label;
}
