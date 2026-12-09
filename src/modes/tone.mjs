// 模式处理脚本：色阶（tone）。由 tools/generate-modes.mjs 生成，勿手改。
export const MODE_ID = 'TONE';
export const MODE_KEY = 'tone';
export const SCRIPT_BYTES = 2048;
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
/*                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                */