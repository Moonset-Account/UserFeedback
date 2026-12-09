// Shared end-to-end scenarios exercised against the real local HTTP server.
// The same code runs under Node (node-runner.mjs, stub DOM) and in a real
// browser (browser.html, real DOM + getComputedStyle).
//
// env contract:
//   baseUrl            e.g. "http://127.0.0.1:8123"
//   http(url, init)    fetch that resolves relative paths against baseUrl
//   newLoader()        fresh HallLabelLoader instance
//   createDom()        { apply(payload), color(), stampHall(), cssHall(), hallId() }
//   resetStats()       POST /__stats/reset
//   getStats()         GET /__stats  -> { files: {path: {bytes,status,requests}} }
//   colorExpected(dom, hall) -> { ok, expected, actual }

const STYLE_BYTES = 1536;
const SESSION_LIMIT = 3072;

export function styleTotal(stats) {
  let total = 0;
  for (const [path, entry] of Object.entries(stats.files)) {
    if (path.endsWith(".css")) total += entry.bytes;
  }
  return total;
}

export async function runAllScenarios(env) {
  const results = [];
  const record = (name, ok, detail = "") => results.push({ name, ok, detail });
  const assert = (name, condition, detail = "") =>
    record(name, Boolean(condition), detail);

  const { HALLS, MENU } = await env.loadCatalog();
  const westAlias = MENU.find((m) => m.label === "西楼展厅");

  // ---- T1: cold open transfers only the current hall's single stylesheet ---
  await env.resetStats();
  const loader1 = env.newLoader();
  const dom1 = env.createDom();
  const cold = await loader1.selectHall(HALLS.west, dom1.apply);
  const statsCold = await env.getStats();
  assert("T1a 冷开展签成功应用西馆", cold.applied === true, JSON.stringify(cold));
  assert(
    "T1b 冷开样式正文恰好 1536 字节",
    styleTotal(statsCold) === STYLE_BYTES,
    `actual=${styleTotal(statsCold)}`
  );
  assert(
    "T1c 冷开只请求西馆 style.css",
    statsCold.files[HALLS.west.styleUrl]?.requests === 1 &&
      statsCold.files[HALLS.east.styleUrl] === undefined,
    JSON.stringify(Object.keys(statsCold.files))
  );
  assert(
    "T1d 两个未启用主题冷开零请求",
    statsCold.files[HALLS.west.disabledThemes[0]] === undefined &&
      statsCold.files[HALLS.west.disabledThemes[1]] === undefined
  );
  assert("T1e 冷开展签文字颜色来自西馆", env.colorExpected(dom1, HALLS.west).ok);
  assert("T1f 冷开展签印记来自西馆", dom1.stampHall() === "west", dom1.stampHall());
  assert("T1g 注入样式正文来自西馆目录", dom1.cssHall() === "west", dom1.cssHall());
  assert(
    "T1h 下载入口指向西馆发行目录",
    dom1.hallId() === "west" && HALLS.west.downloadUrl === "/dist/west/stamp.svg"
  );

  // ---- T2: switch to east; only the east stylesheet is added ---------------
  await loader1.selectHall(HALLS.east, dom1.apply);
  const statsTwo = await env.getStats();
  assert(
    "T2a 两馆后样式正文总量恰好 3072 字节",
    styleTotal(statsTwo) === SESSION_LIMIT,
    `actual=${styleTotal(statsTwo)}`
  );
  assert(
    "T2b 东馆 style.css 仅一份 1536 字节",
    statsTwo.files[HALLS.east.styleUrl]?.bytes === STYLE_BYTES
  );
  assert("T2c 换馆后文字颜色来自东馆", env.colorExpected(dom1, HALLS.east).ok);
  assert("T2d 换馆后印记来自东馆", dom1.stampHall() === "east", dom1.stampHall());
  assert(
    "T2e 西馆样式未被重复传输",
    statsTwo.files[HALLS.west.styleUrl].requests === 1
  );

  // ---- T3: return to west via the *other* menu name (alias) ----------------
  const aliasHall = env.resolveMenu(westAlias.label);
  await loader1.selectHall(aliasHall, dom1.apply);
  const statsAlias = await env.getStats();
  assert(
    "T3a 别名重回西馆样式正文零增量（仍为 3072）",
    styleTotal(statsAlias) === SESSION_LIMIT,
    `actual=${styleTotal(statsAlias)}`
  );
  assert(
    "T3b 西馆 style.css 全程只请求一次",
    statsAlias.files[HALLS.west.styleUrl].requests === 1
  );
  assert("T3c 别名与正名解析到同一目录", aliasHall.styleUrl === HALLS.west.styleUrl);
  assert("T3d 重回后文字颜色恢复西馆", env.colorExpected(dom1, HALLS.west).ok);
  assert("T3e 重回后印记恢复西馆", dom1.stampHall() === "west");

  // ---- T4: hard byte boundaries (asserted before T5 probes extra files) ----
  assert(
    "T4a 会话样式总量未超过 3072 字节上限",
    styleTotal(statsAlias) <= SESSION_LIMIT
  );
  assert(
    "T4b 从未出现 6144 字节的旧行为",
    styleTotal(statsAlias) !== 6144 && styleTotal(statsCold) !== 6144
  );

  // ---- T5: disabled themes exist on disk but were never requested by app ---
  const appKeys = Object.keys(statsAlias.files);
  assert(
    "T5a 应用全程未请求未启用主题",
    !appKeys.includes(HALLS.west.disabledThemes[0]) &&
      !appKeys.includes(HALLS.west.disabledThemes[1])
  );
  for (const themeUrl of HALLS.west.disabledThemes) {
    const probe = await env.http(themeUrl);
    const probeText = await probe.text();
    assert(
      `T5b 未启用主题文件在发行目录中真实存在 ${themeUrl}`,
      probe.status === 200 && probeText.length === STYLE_BYTES,
      `status=${probe.status} len=${probeText.length}`
    );
  }

  // ---- T6: late stamp from the old hall must never cover the new label -----
  await env.resetStats();
  const loader2 = env.newLoader();
  const dom2 = env.createDom();
  const slowWest = { ...HALLS.west, stampUrl: `${HALLS.west.stampUrl}?delay=500` };
  const westPromise = loader2.selectHall(slowWest, dom2.apply);
  await new Promise((r) => setTimeout(r, 100));
  const eastRace = await loader2.selectHall(HALLS.east, dom2.apply);
  const westRace = await westPromise;
  assert(
    "T6a 迟到的西馆响应被代际令牌丢弃",
    westRace.applied === false,
    JSON.stringify(westRace)
  );
  assert("T6b 东馆响应正常应用", eastRace.applied === true);
  assert("T6c 最终展签印记是东馆而非迟到西馆", dom2.stampHall() === "east", dom2.stampHall());
  assert("T6d 最终展签文字颜色是东馆", env.colorExpected(dom2, HALLS.east).ok);
  // Final selection changes again: normal west now wins, cached styles only.
  const westAgain = await loader2.selectHall(HALLS.west, dom2.apply);
  assert("T6e 再次选择西馆可正常应用", westAgain.applied && dom2.stampHall() === "west");
  const statsRace = await env.getStats();
  assert(
    "T6f 竞态过程样式正文仍不超过 3072",
    styleTotal(statsRace) <= SESSION_LIMIT,
    `actual=${styleTotal(statsRace)}`
  );

  // ---- T7: concurrent identical selections share one in-flight request -----
  await env.resetStats();
  const loader3 = env.newLoader();
  const domA = env.createDom();
  const domB = env.createDom();
  const [rA, rB] = await Promise.all([
    loader3.selectHall(HALLS.west, domA.apply),
    loader3.selectHall(HALLS.west, domB.apply),
  ]);
  const statsDup = await env.getStats();
  assert("T7a 并发同馆选择均成功应用", rA.applied && rB.applied);
  assert(
    "T7b 并发相同样式只发一次请求",
    statsDup.files[HALLS.west.styleUrl]?.requests === 1,
    JSON.stringify(statsDup.files[HALLS.west.styleUrl])
  );
  assert(
    "T7c 并发相同印记只发一次请求",
    statsDup.files[HALLS.west.stampUrl]?.requests === 1
  );

  // ---- T8: conditional GET support (304 transfers no style body) -----------
  const first = await env.http(HALLS.east.styleUrl);
  const etag = first.headers.get("ETag");
  await first.text();
  const second = await env.http(HALLS.east.styleUrl, {
    headers: { "If-None-Match": etag },
  });
  assert("T8a 服务器支持 ETag 条件请求", second.status === 304, `status=${second.status}`);
  const stats304 = await env.getStats();
  const eastEntry = stats304.files[HALLS.east.styleUrl];
  assert(
    "T8b 304 响应不计任何样式正文字节",
    eastEntry.bytes === STYLE_BYTES && eastEntry.status["304"] >= 1,
    JSON.stringify(eastEntry)
  );

  const passed = results.filter((r) => r.ok).length;
  return { results, passed, total: results.length };
}
