// 共享的增量 NDJSON 解析器：浏览器与 Node 测试使用同一份实现，无任何依赖。
// 设计要点：
//  1. TextDecoder 使用 stream:true，UTF-8 多字节字符被 TCP 分块切断时不会产生替换字符。
//  2. 只按真实的 LF(0x0A) 切行；JSON 字符串内部的转义 "\n" 是两个普通字符，不会被误切。
//  3. CR(0x0D) 作为行尾的一部分去除，兼容 CRLF。
//  4. 空行跳过；最后一行没有换行符时，在 flush 阶段仍会被交付。
//  5. 行解析失败时通过 onError 回调报告，不中断后续行的处理。

export function createNdjsonParser({ onRecord, onError } = {}) {
  const decoder = new TextDecoder('utf-8');
  let buffer = '';

  function deliverLine(line) {
    // 去掉 CRLF 的 CR；单独的 CR 行尾也做兼容处理
    if (line.endsWith('\r')) line = line.slice(0, -1);
    if (line === '') return; // 跳过空行
    try {
      const record = JSON.parse(line);
      if (onRecord) onRecord(record);
    } catch (err) {
      if (onError) onError(err, line);
    }
  }

  return {
    // 喂入一个 Uint8Array 分块
    push(chunk) {
      buffer += decoder.decode(chunk, { stream: true });
      let index;
      // indexOf('\n') 只会匹配真实换行，字符串内的转义换行是反斜杠+n，不匹配
      while ((index = buffer.indexOf('\n')) !== -1) {
        const line = buffer.slice(0, index);
        buffer = buffer.slice(index + 1);
        deliverLine(line);
      }
    },
    // 连接结束：交付残留的最后一行（题目允许末行不带换行）
    flush() {
      buffer += decoder.decode();
      if (buffer.length > 0) {
        deliverLine(buffer);
        buffer = '';
      }
    },
  };
}

// 便捷封装：消费一个 fetch 的 ReadableStream，逐条回调。
// 对照实现见 readFullyBuffered：它会等到整个响应结束才一次性解析，
// 用来在测试中复现/对比题目描述的缺陷行为。
export async function streamNdjson(response, handlers) {
  const parser = createNdjsonParser(handlers);
  const reader = response.body.getReader();
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    if (value) parser.push(value);
  }
  parser.flush();
}

// 缺陷对照：等待连接结束后一次性解析（仅用于测试与教学对比，页面不使用）
export async function readFullyBuffered(response) {
  const text = await response.text();
  const records = [];
  for (const line of text.split('\n')) {
    const trimmed = line.endsWith('\r') ? line.slice(0, -1) : line;
    if (trimmed === '') continue;
    records.push(JSON.parse(trimmed));
  }
  return records;
}
