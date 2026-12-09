// Node end-to-end runner: talks to the real local HTTP server, with a stub DOM
// that mirrors exactly how the browser applies each payload.
import assert from "node:assert/strict";
import { HallLabelLoader } from "../site/src/loader.js";
import { HALLS, MENU, resolveHall } from "../site/src/catalog.js";
import { runAllScenarios } from "../site/tests/scenarios.js";

const BASE_URL = process.env.BASE_URL || "http://127.0.0.1:8123";

const http = (url, init) => fetch(new URL(url, BASE_URL), init);

function parseHall(cssText) {
  const match = /hall=([a-z]+)\s+theme=/.exec(cssText);
  return match ? match[1] : null;
}

function parseSvgHall(svg) {
  const match = /data-hall="([a-z]+)"/.exec(svg);
  return match ? match[1] : null;
}

function createDom() {
  const state = { cssText: "", stampSvg: "", hall: null };
  return {
    apply({ cssText, stampSvg, hall }) {
      state.cssText = cssText;
      state.stampSvg = stampSvg;
      state.hall = hall;
    },
    color() {
      return state.hall ? state.hall.textColor : null;
    },
    stampHall() {
      return parseSvgHall(state.stampSvg);
    },
    cssHall() {
      return parseHall(state.cssText);
    },
    hallId() {
      return state.hall ? state.hall.id : null;
    },
  };
}

const env = {
  baseUrl: BASE_URL,
  http,
  newLoader: () => new HallLabelLoader(http),
  createDom,
  loadCatalog: async () => ({ HALLS, MENU }),
  resolveMenu: (label) => resolveHall(MENU.find((m) => m.label === label).hallId),
  resetStats: async () => {
    const res = await http("/__stats/reset", { method: "POST" });
    assert.equal(res.ok, true);
  },
  getStats: async () => (await http("/__stats")).json(),
  colorExpected(dom, hall) {
    return { ok: dom.color() === hall.textColor, expected: hall.textColor, actual: dom.color() };
  },
};

const { results, passed, total } = await runAllScenarios(env);
for (const r of results) {
  console.log(`${r.ok ? "PASS" : "FAIL"}  ${r.name}${r.ok ? "" : `  -- ${r.detail}`}`);
}
console.log(`\n${passed}/${total} checks passed`);
process.exit(passed === total ? 0 : 1);
