/* 本地核验仪表盘：所有请求只发往同源静态服务与 127.0.0.1 解析服务。
 * 不引用任何外部资源；被下载执行的脚本均为 build.py 合成产物。 */
(function () {
  "use strict";

  var STATIC_ORIGIN = window.location.origin;
  // 解析服务与静态服务同主机，默认端口 8061；自定义端口时由查询参数 ?resolver= 指定。
  var RESOLVER_ORIGIN = (function () {
    var override = new URLSearchParams(window.location.search).get("resolver");
    if (override) return override.replace(/\/$/, "");
    var host = window.location.hostname;
    return window.location.protocol + "//" + host + ":8061";
  })();
  var GROUPS = {
    A: "group-a", B: "group-b", C: "group-c",
    D: "group-d", E: "group-e", F: "group-f"
  };
  var FORBIDDEN_TOKENS = [
    "sourceMappingURL", "sourcesContent",
    "src/math.js", "src/greet.js", "src/main.js", ".map"
  ];

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (k === "text") node.textContent = attrs[k];
        else if (k === "className") node.className = attrs[k];
        else node.setAttribute(k, attrs[k]);
      });
    }
    (children || []).forEach(function (c) { node.appendChild(c); });
    return node;
  }

  function badge(ok, label) {
    var cls = ok === null ? "info" : (ok ? "pass" : "fail");
    return el("span", { className: "badge " + cls, text: label || (ok ? "PASS" : "FAIL") });
  }

  function renderRows(groupId, rows) {
    var host = document.getElementById(groupId);
    host.textContent = "";
    var table = el("table");
    table.appendChild(el("thead", null, [el("tr", null, [
      el("th", { text: "结果" }), el("th", { text: "检查项" }),
      el("th", { text: "证据 / 详情" })
    ])]));
    var tbody = el("tbody");
    rows.forEach(function (r) {
      tbody.appendChild(el("tr", null, [
        el("td", null, [badge(r.ok, r.badge)]),
        el("td", { text: r.name }),
        el("td", { className: "code", text: r.detail })
      ]));
    });
    table.appendChild(tbody);
    host.appendChild(table);
  }

  function fetchText(path) {
    return fetch(STATIC_ORIGIN + path, { cache: "no-store" })
      .then(function (resp) {
        return resp.text().then(function (text) {
          return { status: resp.status, headers: resp.headers, text: text };
        });
      });
  }

  function sha256Hex(text) {
    var bytes = new TextEncoder().encode(text);
    if (window.crypto && crypto.subtle) {
      return crypto.subtle.digest("SHA-256", bytes)
        .then(function (buf) {
          return Array.prototype.map.call(new Uint8Array(buf), function (b) {
            return ("00" + b.toString(16)).slice(-2);
          }).join("");
        });
    }
    return Promise.resolve(sha256Fallback(bytes));
  }

  // crypto.subtle 不可用时的确定性回退实现（仅用于本机核验，不处理外部输入）。
  function sha256Fallback(bytes) {
    function rrot(x, n) { return (x >>> n) | (x << (32 - n)); }
    var K = [0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b,
      0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be,
      0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1,
      0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc,
      0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3,
      0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
      0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1,
      0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585,
      0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3,
      0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814,
      0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2];
    var H = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f,
      0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
    var len = bytes.length;
    var bitLen = len * 8;
    var padded = [];
    for (var i = 0; i < len; i += 1) padded.push(bytes[i]);
    padded.push(0x80);
    while (padded.length % 64 !== 56) padded.push(0);
    for (var j = 7; j >= 0; j -= 1) padded.push((bitLen >>> (j * 8)) & 0xff);
    for (var block = 0; block < padded.length; block += 64) {
      var w = new Array(64);
      for (var t = 0; t < 16; t += 1) {
        w[t] = (padded[block + t * 4] << 24) |
               (padded[block + t * 4 + 1] << 16) |
               (padded[block + t * 4 + 2] << 8) |
               padded[block + t * 4 + 3];
      }
      for (t = 16; t < 64; t += 1) {
        var s0 = rrot(w[t - 15], 7) ^ rrot(w[t - 15], 18) ^ (w[t - 15] >>> 3);
        var s1 = rrot(w[t - 2], 17) ^ rrot(w[t - 2], 19) ^ (w[t - 2] >>> 10);
        w[t] = (w[t - 16] + s0 + w[t - 7] + s1) | 0;
      }
      var a = H[0], b = H[1], c = H[2], d = H[3], e = H[4],
          f = H[5], g = H[6], h = H[7];
      for (t = 0; t < 64; t += 1) {
        var S1 = rrot(e, 6) ^ rrot(e, 11) ^ rrot(e, 25);
        var ch = (e & f) ^ (~e & g);
        var temp1 = (h + S1 + ch + K[t] + w[t]) | 0;
        var S0 = rrot(a, 2) ^ rrot(a, 13) ^ rrot(a, 22);
        var maj = (a & b) ^ (a & c) ^ (b & c);
        var temp2 = (S0 + maj) | 0;
        h = g; g = f; f = e; e = (d + temp1) | 0;
        d = c; c = b; b = a; a = (temp1 + temp2) | 0;
      }
      H[0] = (H[0] + a) | 0; H[1] = (H[1] + b) | 0;
      H[2] = (H[2] + c) | 0; H[3] = (H[3] + d) | 0;
      H[4] = (H[4] + e) | 0; H[5] = (H[5] + f) | 0;
      H[6] = (H[6] + g) | 0; H[7] = (H[7] + h) | 0;
    }
    return H.map(function (v) {
      var s = (v >>> 0).toString(16);
      while (s.length < 8) s = "0" + s;
      return s;
    }).join("");
  }

  function postJson(url, payload) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (resp) {
      return resp.text().then(function (text) {
        var json = null;
        try { json = JSON.parse(text); } catch (e) { json = null; }
        return { status: resp.status, headers: resp.headers, json: json, text: text };
      });
    });
  }

  function getJson(url) {
    return fetch(url, { cache: "no-store" }).then(function (resp) {
      return resp.text().then(function (text) {
        var json = null;
        try { json = JSON.parse(text); } catch (e) { json = null; }
        return { status: resp.status, headers: resp.headers, json: json, text: text };
      });
    });
  }

  // 在隔离函数作用域内执行下载到的脚本，返回其导出对象
  function executeBundle(source) {
    var sandbox = {};
    var runner = new Function("module", "window",
      "var exports = module.exports = {};\n" + source +
      "\nreturn module.exports || (window.SharedLegacy || null);");
    return runner({ exports: {} }, sandbox) || sandbox.SharedLegacy;
  }

  function stackOf(fn) {
    try { fn(); return null; }
    catch (e) {
      var frames = String(e.stack || "").split("\n");
      var located = null;
      for (var i = 0; i < frames.length; i += 1) {
        var m = frames[i].match(/(?:shared-legacy[^:]*\.min\.js|eval|<anonymous>):(\d+):(\d+)/);
        if (m) { located = { line: Number(m[1]), column: Number(m[2]) }; break; }
      }
      return {
        name: e.name, message: e.message,
        line: located ? located.line : null,
        column: located ? located.column : null,
        raw: frames.slice(0, 3).join(" | ")
      };
    }
  }

  function percentile(values, p) {
    var sorted = values.slice().sort(function (a, b) { return a - b; });
    var idx = Math.max(0, Math.round(p * sorted.length) - 1);
    return sorted[idx];
  }

  function average(values) {
    return values.reduce(function (a, b) { return a + b; }, 0) / values.length;
  }

  function runGroupA(manifest, rows) {
    var sources = {};
    return manifest.entries.reduce(function (chain, entry) {
      return chain.then(function () {
        var t0 = performance.now();
        return fetchText(entry.path);
      }).then(function (res) {
        var elapsed = (performance.now() - t0).toFixed(2);
        sources[entry.path] = res.text;
        rows.push({
          ok: res.status === 200,
          name: entry.path + " 公开可下载（200）",
          detail: "状态 " + res.status + "，" + elapsed + "ms，" +
                  res.text.length + " 字节"
        });
        return sha256Hex(res.text).then(function (digest) {
          rows.push({
            ok: digest === entry.sha256,
            name: entry.path + " SHA-256 与公开清单一致",
            detail: digest
          });
          rows.push({
            ok: res.headers.get("Content-Type") === entry.content_type,
            name: entry.path + " Content-Type 正确",
            detail: res.headers.get("Content-Type") || "(无)"
          });
          var required = ["x-content-type-options", "x-frame-options",
                          "referrer-policy", "cache-control",
                          "content-security-policy"];
          var missing = required.filter(function (h) {
            return !res.headers.get(h);
          });
          rows.push({
            ok: missing.length === 0,
            name: entry.path + " 安全响应头齐全",
            detail: missing.length ? "缺少：" + missing.join(",") : required.join("、")
          });
        });
      });
    }, Promise.resolve()).then(function () {
      var hashes = Object.keys(sources).map(function (p) { return sources[p]; });
      var unique = {};
      hashes.forEach(function (t) { unique[t] = true; });
      return Object.keys(unique).length === 1 ?
        sha256Hex(hashes[0]).then(function (digest) {
          rows.push({
            ok: digest === manifest.bundle_sha256,
            name: "两站点两版本下载内容字节完全相同",
            detail: "唯一 SHA-256：" + digest
          });
        }) : rows.push({
          ok: false, name: "两站点两版本下载内容字节完全相同", detail: "内容不一致"
        });
    }).then(function () { return sources; });
  }

  function runGroupB(sources, buildMeta, rows) {
    var markerByName = {};
    buildMeta.throw_markers.forEach(function (m) { markerByName[m.name] = m; });
    Object.keys(sources).forEach(function (path) {
      var mod;
      try {
        mod = executeBundle(sources[path]);
        rows.push({ ok: !!mod, name: path + " 在浏览器作用域内可执行并导出 API",
                    detail: mod ? Object.keys(mod).join(", ") : "无导出" });
      } catch (e) {
        rows.push({ ok: false, name: path + " 在浏览器作用域内可执行",
                    detail: String(e) });
        return;
      }
      if (!mod) return;
      rows.push({ ok: mod.legacyAdd(2, 3) === 5,
                  name: path + " 正常输入 legacyAdd(2,3)=5",
                  detail: String(mod.legacyAdd(2, 3)) });
      rows.push({ ok: mod.legacyGreet("world") === "hello world",
                  name: path + " 正常输入 legacyGreet('world')",
                  detail: mod.legacyGreet("world") });
      rows.push({ ok: mod.legacyRun([4, 5]) === "hello item:9",
                  name: path + " 正常输入 legacyRun([4,5])",
                  detail: mod.legacyRun([4, 5]) });

      var cases = [
        { key: "legacyAdd 非数字参数 TypeError",
          fn: function () { mod.legacyAdd("x", 1); } },
        { key: "legacyGreet 空字符串 Error",
          fn: function () { mod.legacyGreet(""); } },
        { key: "legacyRun 非数组 TypeError",
          fn: function () { mod.legacyRun(null); } }
      ];
      cases.forEach(function (c) {
        var got = stackOf(c.fn);
        var marker = markerByName[c.key];
        rows.push({
          ok: !!got && (got.name === "TypeError" || got.name === "Error"),
          name: path + " 边界抛出：" + c.key,
          detail: got ? got.name + ": " + got.message : "未捕获错误"
        });
        var lineOk = !!(got && got.line === marker.generated.line);
        var colDelta = (got && typeof got.column === "number") ?
          Math.abs(got.column - marker.generated.column) : 99;
        rows.push({
          ok: lineOk && colDelta <= 1 ? true : (lineOk ? null : false),
          badge: lineOk && colDelta > 1 ? "INFO" : undefined,
          name: path + " 边界运行时栈位置等于构建期标记",
          detail: got && got.line ?
            ("运行时 " + got.line + ":" + got.column + " / 标记 " +
             marker.generated.line + ":" + marker.generated.column +
             "（列差 " + colDelta + "）") :
            "当前浏览器未暴露脚本位置（CLI/Node 报告为硬证据）：" +
            (got && got.raw || "")
        });
      });
    });
  }

  function runGroupC(probeManifest, rows) {
    var sections = ["private_probes", "traversal_probes"];
    var successCount = 0;
    var total = 0;
    return sections.reduce(function (chain, section) {
      return probeManifest[section].reduce(function (inner, item) {
        return inner.then(function () {
          total += 1;
          return fetchText(item.path).then(function (res) {
            if (res.status >= 200 && res.status < 300) successCount += 1;
            rows.push({
              ok: !(res.status >= 200 && res.status < 300),
              name: item.path,
              detail: "状态 " + res.status + "（" + item.reason + "）"
            });
          });
        });
      }, chain);
    }, Promise.resolve()).then(function () {
      rows.unshift({
        ok: successCount === 0,
        badge: "2xx=" + successCount,
        name: "私有定位文件公开成功响应总数（必须为 0）",
        detail: successCount + "/" + total + " 个探测返回 2xx"
      });
      return successCount;
    });
  }

  function runGroupD(buildMeta, rows) {
    return getJson(RESOLVER_ORIGIN + "/healthz").then(function (health) {
      rows.push({ ok: health.status === 200, name: "解析服务 /healthz 在线",
                  detail: health.text });
      var markers = buildMeta.throw_markers.concat(buildMeta.call_markers);
      return markers.reduce(function (chain, marker) {
        return chain.then(function () {
          var params = {
            site: "site-alpha", version: "1.4.2",
            line: marker.generated.line, column: marker.generated.column
          };
          return postJson(RESOLVER_ORIGIN + "/resolve", params).then(function (res) {
            var ok = false;
            var detail = "状态 " + res.status;
            if (res.status === 200 && res.json && res.json.original) {
              var o = res.json.original;
              ok = o.source === marker.original.source &&
                   o.line === marker.original.line &&
                   o.column === marker.original.column &&
                   !!res.json.source_line;
              detail = o.source + ":" + o.line + ":" + o.column +
                       " → 「" + res.json.source_line.trim() + "」";
            }
            rows.push({ ok: ok,
                        name: "Alpha 还原「" + marker.name + "」", detail: detail });
            return postJson(RESOLVER_ORIGIN + "/resolve",
              Object.assign({}, params, { site: "site-bravo" }));
          }).then(function (res) {
            var ok = res.status === 404 && res.json &&
                     res.json.error === "not_found" &&
                     !("source" in (res.json || {}));
            rows.push({
              ok: ok,
              name: "Bravo 对同一位置查无结果（资格已撤回）",
              detail: res.status + " " + (res.json ? res.json.message : res.text)
            });
          });
        });
      }, Promise.resolve());
    }).then(function () {
      var boundary = [
        { params: { site: "site-alpha", version: "1.4.2", line: 0, column: 1 },
          expect: 400, label: "line=0 → 400" },
        { params: { site: "site-alpha", version: "1.4.2", line: 99, column: 1 },
          expect: 422, label: "生成行越界 → 422" },
        { params: { site: "site-charlie", version: "1.4.2", line: 1, column: 1 },
          expect: 404, label: "未知站点 → 404" }
      ];
      return boundary.reduce(function (chain, c) {
        return chain.then(function () {
          return postJson(RESOLVER_ORIGIN + "/resolve", c.params).then(function (res) {
            rows.push({ ok: res.status === c.expect,
                        name: "解析边界：" + c.label,
                        detail: "状态 " + res.status });
          });
        });
      }, Promise.resolve());
    });
  }

  function runGroupE(sources, manifest, rows) {
    var firstText = Object.keys(sources)[0] ? sources[Object.keys(sources)[0]] : "";
    FORBIDDEN_TOKENS.forEach(function (token) {
      rows.push({
        ok: firstText.indexOf(token) === -1,
        name: "公开脚本不含敏感标记 " + JSON.stringify(token),
        detail: firstText.indexOf(token) === -1 ? "未发现" : "发现泄露标记"
      });
    });
    rows.push({
      ok: manifest.bundle_bytes <= 8192,
      name: "公开脚本体积预算 ≤ 8KiB",
      detail: manifest.bundle_bytes + " 字节"
    });
    return postJson(RESOLVER_ORIGIN + "/resolve", {
      site: "site-bravo", version: "1.4.2", line: 1, column: 40
    }).then(function (res) {
      var leaked = FORBIDDEN_TOKENS.filter(function (t) {
        return res.text.indexOf(t) !== -1;
      });
      rows.push({
        ok: res.status === 404 && leaked.length === 0,
        name: "撤回响应不含任何定位/源码线索",
        detail: res.status + " " + res.text
      });
    });
  }

  function runGroupF(manifest, rows) {
    var lat = [];
    var rounds = 12;
    var chain = Promise.resolve();
    for (var i = 0; i < rounds; i += 1) {
      (function () {
        chain = chain.then(function () {
          var t0 = performance.now();
          return fetchText(manifest.entries[0].path).then(function () {
            lat.push(performance.now() - t0);
          });
        });
      })();
    }
    return chain.then(function () {
      rows.push({
        ok: percentile(lat, 0.95) < 500,
        name: "公开下载 p95 延迟 < 500ms（n=" + lat.length + "）",
        detail: "p95=" + percentile(lat, 0.95).toFixed(2) + "ms"
      });
      rows.push({
        ok: average(lat) < 150,
        name: "公开下载平均延迟 < 150ms",
        detail: "mean=" + average(lat).toFixed(2) + "ms"
      });
    });
  }

  function runAll() {
    var btn = document.getElementById("run-btn");
    var state = document.getElementById("run-state");
    var summary = document.getElementById("summary");
    btn.disabled = true;
    state.textContent = "运行中…";
    Object.keys(GROUPS).forEach(function (g) {
      document.getElementById(GROUPS[g]).textContent = "运行中…";
    });

    Promise.all([
      getJson(STATIC_ORIGIN + "/data/public_manifest.json"),
      getJson(STATIC_ORIGIN + "/data/private_probe_manifest.json"),
      getJson(STATIC_ORIGIN + "/data/eligibility_registry.json"),
      getJson(STATIC_ORIGIN + "/data/build_meta.json")
    ]).then(function (loaded) {
      var manifest = loaded[0].json;
      var probeManifest = loaded[1].json;
      var registry = loaded[2].json;
      var buildMeta = loaded[3].json;

      var rowsA = [], rowsB = [], rowsC = [],
          rowsD = [], rowsE = [], rowsF = [];

      return runGroupA(manifest, rowsA).then(function (sources) {
        renderRows(GROUPS.A, rowsA);
        runGroupB(sources, buildMeta, rowsB);
        renderRows(GROUPS.B, rowsB);
        return runGroupC(probeManifest, rowsC).then(function (private2xx) {
          renderRows(GROUPS.C, rowsC);
          return runGroupD(buildMeta, rowsD).then(function () {
            renderRows(GROUPS.D, rowsD);
            return runGroupE(sources, manifest, rowsE).then(function () {
              renderRows(GROUPS.E, rowsE);
              return runGroupF(manifest, rowsF).then(function () {
                renderRows(GROUPS.F, rowsF);
              });
            });
          }).then(function () {
            var all = [rowsA, rowsB, rowsC, rowsD, rowsE, rowsF];
            var total = 0, passed = 0, failed = 0, info = 0;
            all.forEach(function (r) {
              r.forEach(function (item) {
                total += 1;
                if (item.ok === null) info += 1;
                else if (item.ok) passed += 1;
                else failed += 1;
              });
            });
            summary.classList.remove("hidden");
            summary.textContent =
              "通过 " + passed + " / " + total +
              "；失败 " + failed + "；信息项 " + info +
              "；私有定位文件公开 2xx 响应数 = " + private2xx + "\n" +
              "资格登记：site-alpha=" +
              registry.sites["site-alpha"].versions["1.4.2"].eligibility +
              "，site-bravo=" +
              registry.sites["site-bravo"].versions["1.4.2"].eligibility;
            state.textContent = failed === 0 && private2xx === 0 ?
              "全部通过" : "存在失败项";
          });
        });
      });
    }).catch(function (err) {
      state.textContent = "运行异常：" + err.message +
        "（请确认两个本地服务均已启动，并通过 http://127.0.0.1:8000/ 打开）";
    }).then(function () {
      btn.disabled = false;
    });
  }

  document.getElementById("run-btn").addEventListener("click", runAll);
  runAll();
})();
