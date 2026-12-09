// 模式处理脚本：轮廓（contour）。由 tools/generate-modes.mjs 生成，勿手改。
export const MODE_ID = 'CONTOUR';
export const MODE_KEY = 'contour';
export const SCRIPT_BYTES = 1024;
export function processInput(input) {
  const id = String(input.id);
  return {
    id: input.id,
    mode: MODE_KEY,
    marker: MODE_ID + '#' + id,
    value: input.value,
    handledBy: MODE_ID,
  };
}
/*                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       */