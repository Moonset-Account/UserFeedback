/* Binding-station test suite — runs in the browser against the local server.
 * Open /tests/run-tests.html. Every fixture is synthetic and local.
 * Tests run sequentially because the two panels are shared DOM state. */
(function () {
  "use strict";
  var T = window.TF;
  var A = "panelA", B = "panelB";
  var BUDGET = { core: 3072, gzip: 11264, zbe: 13312, session: 14336 };
  var URLS = { core: "/js/core.js", gzip: "/js/gzip-view.js", zbe: "/js/zbe-view.js" };
  var M1 = "春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少。".repeat(4);
  var M2 = "装订台测试 📜✂️📦 首尾可见 😀 — 中间内容很长 — 结尾标记 🏁。";
  var M5 = "段落一二三四五六七八九十。".repeat(400);

  function headBytes(u) {
    return fetch(u).then(function (r) { return r.text(); })
      .then(function (s) { return s.length; });
  }
  function item(id) {
    return Binding.catalog.find(function (m) { return m.id === id; });
  }
  // compact core state: l=loading, e=error, otherwise ok
  function st(panel) {
    var s = Binding.pst[panel];
    if (!s) return s;
    s.status = s.l ? "loading" : (s.e ? "error" : "ok");
    if (s.m) s.message = s.m;
    if (s.sn) s.snippet = s.sn;
    return s;
  }
  function cp(text) {
    var c = Array.from(text);
    return { head: c.slice(0, 3).join(""), tail: c.slice(-3).join("") };
  }

  // ---------- 1. byte budgets ----------
  T.test("预算: core.js 正文 ≤ 3072 字节（首屏仅明文目录）", function () {
    return headBytes(URLS.core).then(function (n) {
      window.RESULT_CORE = n;
      T.eq(n <= BUDGET.core, true, "core.js " + n + " B");
    });
  });

  T.test("预算: gzip-view.js 正文 ≤ 11264 字节", function () {
    return headBytes(URLS.gzip).then(function (n) {
      window.RESULT_GZ = n;
      T.eq(n <= BUDGET.gzip, true, "gzip-view.js " + n + " B");
    });
  });

  T.test("预算: zbe-view.js 正文 ≤ 13312 字节", function () {
    return headBytes(URLS.zbe).then(function (n) {
      window.RESULT_ZBE = n;
      T.eq(n <= BUDGET.zbe, true, "zbe-view.js " + n + " B");
    });
  });

  // ---------- 2. cold page ----------
  T.test("冷页: 初始化后无 gzip/zbe 脚本请求，目录可操作", function () {
    T.eq(!!Binding.ready, true, "catalog ready");
    T.eq(Binding.bytes[URLS.gzip] == null, true, "gzip not loaded");
    T.eq(Binding.bytes[URLS.zbe] == null, true, "zbe not loaded");
    T.eq(Binding.catalog.length >= 5, true, "catalog populated");
  });

  // ---------- 3. plaintext ----------
  T.test("正常: 明文预览显示真实首尾字符", function () {
    return Binding.openPlain(A, item("m1")).then(function () {
      var s = st(A), e = cp(M1);
      T.eq(s.status, "ok"); T.eq(s.mode, "plain");
      T.eq(s.head, e.head, "head"); T.eq(s.tail, e.tail, "tail");
    });
  });

  // ---------- 4. gzip native ----------
  T.test("正常: gzip 解压（原生 DecompressionStream 优先）首尾正确", function () {
    return Binding.openGzip(A, item("m1")).then(function () {
      var s = st(A), e = cp(M1);
      T.eq(s.status, "ok"); T.eq(s.mode, "gzip");
      T.eq(s.head, e.head, "head"); T.eq(s.tail, e.tail, "tail");
      T.eq("DecompressionStream" in window, true, "native API available");
    });
  });

  // ---------- 5. pure-JS inflate fallback ----------
  T.test("边界: 纯 JS inflate 回退路径对全部真实 gzip 稿与明文一致", function () {
    return Binding.loadModule(URLS.gzip).then(function () {
      return Promise.all(Binding.catalog.map(function (m) {
        return Binding.fetchBytes(m.gzip).then(function (bytes) {
          var pure = GzipView.decodePure(bytes);
          return fetch(m.plain).then(function (r) { return r.text(); })
            .then(function (plain) {
              T.eq(pure, plain, m.id + " pure inflate == plaintext");
            });
        });
      }));
    });
  });

  // ---------- 6. emoji ----------
  T.test("边界: emoji 稿首尾按码点计算，不切断代理对", function () {
    return Binding.openGzip(A, item("m2")).then(function () {
      var s = st(A), e = cp(M2);
      T.eq(s.status, "ok");
      T.eq(s.head, e.head, "head keeps emoji");
      T.eq(s.tail, e.tail, "tail keeps emoji");
      T.eq(Array.from(s.tail).length, 3, "tail is 3 code points");
    });
  });

  // ---------- 7. custom gzip header ----------
  T.test("边界: 带 FEXTRA/FNAME/FCOMMENT 头的 gzip 正确解析", function () {
    return Binding.fetchBytes(item("m2").gzip).then(function (bytes) {
      T.eq(bytes[4] & 0x1C, 0x1C, "FEXTRA|FNAME|FCOMMENT flags");
      return GzipView.decodePure(bytes);
    }).then(function (text) {
      T.eq(text, M2, "header skipped, body intact");
    });
  });

  // ---------- 8. empty + single char ----------
  T.test("边界: 空稿与单字符稿 gzip 正确", function () {
    return Binding.fetchBytes(item("m3").gzip).then(GzipView.decodePure)
      .then(function (empty) {
        T.eq(empty, "", "empty gzip");
        return Binding.fetchBytes(item("m4").gzip);
      }).then(GzipView.decodePure).then(function (one) {
        T.eq(one, "终", "single char");
      });
  });

  // ---------- 9. large ----------
  T.test("边界: 大稿（长匹配/回溯）纯 JS inflate 与原文一致", function () {
    return Binding.fetchBytes(item("m5").gzip).then(GzipView.decodePure)
      .then(function (text) {
        T.eq(text, M5, "large decode");
        T.eq(text.length, M5.length, "length");
      });
  });

  // ---------- 10. corrupt gzip ----------
  T.test("边界: 损坏 gzip 触发 CRC/ISIZE 错误而非静默乱码", function () {
    return Binding.fetchBytes("/data/gzip/corrupt.gz").then(function (bytes) {
      return T.fails(function () { return GzipView.decodePure(bytes); },
        "corrupt gzip must reject");
    });
  });

  T.test("边界: 存储块/动态块 gzip 均可由纯 JS inflate 解开", function () {
    if (typeof CompressionStream === "undefined") return; // skip on old engines
    var sample = "存储块边界测试 ABC123 ".repeat(200);
    return new Response(new Blob([sample]).stream()
      .pipeThrough(new CompressionStream("gzip")))
      .arrayBuffer().then(function (ab) {
        var decoded = GzipView.decodePure(new Uint8Array(ab));
        T.eq(decoded, sample, "CompressionStream output decoded by pure inflate");
      });
  });

  // ---------- 11. interleaved panels + one-panel fallback ----------
  T.test("核心: 两面板交错打开同一 gzip，B 退回明文时 A 仍显示真实解压首尾",
    function () {
      var m = item("m2"), e = cp(M2);
      var pA = Binding.openGzip(A, m);
      var pB = Binding.openGzip(B, m).then(function () {
        return Binding.openPlain(B, m); // only B falls back
      });
      return Promise.all([pA, pB]).then(function () {
        var a = st(A), b = st(B);
        T.eq(a.mode, "gzip", "A stays gzip");
        T.eq(b.mode, "plain", "B is plaintext");
        T.eq(a.head, e.head, "A decoded head"); T.eq(a.tail, e.tail, "A decoded tail");
        T.eq(b.head, e.head, "B plaintext head"); T.eq(b.tail, e.tail, "B plaintext tail");
      });
    });

  T.test("核心: 真实失败自动回退 — 损坏稿 B 退明文，A 的健康 gzip 不受影响",
    function () {
      var base = item("m1");
      var bad = Object.assign({}, base, { id: "corruptcase",
                                          gzip: "/data/gzip/corrupt.gz" });
      return Binding.openGzip(B, bad).then(function () {
        T.eq(st(B).mode, "plain", "auto fallback to plaintext");
        T.eq(st(B).status, "ok", "fallback renders");
        return Binding.openGzip(A, item("m1"));
      }).then(function () {
        T.eq(st(A).mode, "gzip", "healthy gzip unaffected");
        T.eq(st(A).status, "ok", "healthy panel ok");
      });
    });

  // ---------- 12. fetch-once caching ----------
  T.test("性能: gzip 脚本只获取一次，重复打开同一稿走共享缓存", function () {
    var before = Binding.fetches[URLS.gzip] || 0;
    var dataBefore = Binding.fetches[item("m1").gzip] || 0;
    return Binding.openGzip(A, item("m1")).then(function () {
      return Binding.openGzip(B, item("m1"));
    }).then(function () {
      T.eq(Binding.fetches[URLS.gzip], before, "module fetched once total");
      T.eq(Binding.fetches[item("m1").gzip], dataBefore,
        "data fetched once (shared per-manuscript cache)");
    });
  });

  // ---------- 13. session budget without ZBE ----------
  T.test("预算: 未打开 ZBE 的整次会话 core+gzip 累计 ≤ 14336 字节", function () {
    T.eq(Binding.bytes[URLS.zbe] == null, true, "zbe module never loaded");
    var total = window.RESULT_CORE + (Binding.bytes[URLS.gzip] || 0);
    window.RESULT_SESSION_NO_ZBE = total;
    T.eq(total <= BUDGET.session, true, "session bytes " + total);
  });

  // ---------- 14. ZBE ----------
  T.test("正常: ZBE 封装解码首尾正确", function () {
    return Binding.openZbe(A, item("m1")).then(function () {
      var s = st(A), e = cp(M1);
      T.eq(s.status, "ok"); T.eq(s.mode, "zbe");
      T.eq(s.head, e.head, "head"); T.eq(s.tail, e.tail, "tail");
    });
  });

  T.test("边界: ZBE 编解码往返一致（空/单字符/emoji/多帧）", function () {
    ["", "终", "a", M2, "装订 📜 test".repeat(50)].forEach(function (txt) {
      var enc = ZbeView.encode(txt, 8);
      T.eq(ZbeView.decode(enc), txt, "round trip");
    });
  });

  T.test("边界: 损坏 ZBE 帧触发校验和错误", function () {
    return Binding.fetchBytes("/data/zbe/corrupt.zbe").then(function (bytes) {
      return T.fails(function () { return ZbeView.decode(bytes); },
        "corrupt zbe must reject");
    });
  });

  T.test("边界: 截断 ZBE 与错误魔数被拒绝", function () {
    var good = ZbeView.encode("截断测试内容内容", 4);
    return T.fails(function () { return ZbeView.decode(good.subarray(0, 6)); },
      "truncated rejected").then(function () {
      var bad = good.slice(); bad[0] = 0x58;
      return T.fails(function () { return ZbeView.decode(bad); },
        "bad magic rejected");
    });
  });

  T.test("边界: ZBE 多帧大稿与纯文本一致", function () {
    return Binding.fetchBytes(item("m5").zbe).then(ZbeView.decode)
      .then(function (text) { T.eq(text, M5, "large zbe decode"); });
  });

  // ---------- 15. weak link ----------
  T.test("弱网: 慢请求期间标题立即可见，另一面板不被阻塞", function () {
    var m = item("m1");
    // unique id => fresh per-manuscript cache, so the delayed URL really fetches
    var slow = Object.assign({}, m, { id: "m1-slow",
                                      gzip: m.gzip + "?delay=400" });
    var start = performance.now();
    var opened = Binding.openGzip(A, slow);
    return new Promise(function (r) { setTimeout(r, 100); }).then(function () {
      T.eq(st(A).status, "loading", "still loading at 100ms");
      var title = document.getElementById(A).querySelector(".panel-title")
        .textContent;
      T.eq(title.indexOf("gzip") >= 0, true, "gzip title already visible: " + title);
      return Binding.openPlain(B, item("m4"));
    }).then(function () {
      T.eq(st(B).status, "ok", "other panel operable during slow load");
      return opened;
    }).then(function () {
      T.eq(st(A).status, "ok", "slow panel finishes");
      T.eq(performance.now() - start >= 350, true, "server delay applied");
    });
  });

  // ---------- runner ----------
  window.runAll = function () {
    return T.run().then(function () {
      return T.report(function (summary) {
        var html = "<h2>" + summary.passed + "/" + summary.total +
          " 通过 · 失败 " + summary.failed + "</h2><ul>";
        summary.results.forEach(function (r) {
          html += "<li class='" + (r.pass ? "pass" : "fail") + "'>" +
            (r.pass ? "✔" : "✘") + " " + r.name +
            (r.pass ? "" : "<pre>" + r.error + "</pre>") + "</li>";
        });
        html += "</ul><h3>字节实测</h3><pre>core=" +
          window.RESULT_CORE + " B\ngzip-view=" + (window.RESULT_GZ || 0) +
          " B\nzbe-view=" + (window.RESULT_ZBE || 0) +
          " B\n会话(未开 ZBE)=" + window.RESULT_SESSION_NO_ZBE + " B</pre>";
        document.getElementById("report").innerHTML = html;
        document.getElementById("report").className =
          summary.failed ? "done fail" : "done pass";
        window.TEST_SUMMARY = summary;
        return summary;
      });
    });
  };
})();
