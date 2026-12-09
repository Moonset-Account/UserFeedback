/*
 * First-screen crop dimension manifest (synchronous classic script in <head>).
 *
 * The page reserves layout from THIS list before any image response arrives:
 * every figure has a narrow edition (80 CSS px wide) and a wide edition
 * (120 CSS px wide), and the two editions have deliberately different aspect
 * ratios / crop windows.
 *
 * Shipped synthetic fixtures use 8 deterministic slot crops (slot-0..7) with
 * an interleaved landscape/portrait pattern. `tools/generate_assets.py` can
 * additionally regenerate one unique fig-XX asset set per figure and replace
 * this file with the same manifest shape (sources point at crops/{edition}/fig-XX.svg).
 */
(function () {
  var PATTERN = [
    { orientation: "landscape", nw: 80, nh: 54,  ww: 120, wh: 80  }, // S0 横
    { orientation: "portrait",  nw: 80, nh: 108, ww: 120, wh: 150 }, // S1 竖
    { orientation: "landscape", nw: 80, nh: 54,  ww: 120, wh: 80  }, // S2 横
    { orientation: "portrait",  nw: 80, nh: 108, ww: 120, wh: 150 }, // S3 竖
    { orientation: "portrait",  nw: 80, nh: 108, ww: 120, wh: 150 }, // S4 竖
    { orientation: "landscape", nw: 80, nh: 54,  ww: 120, wh: 80  }, // S5 横
    { orientation: "portrait",  nw: 80, nh: 108, ww: 120, wh: 150 }, // S6 竖
    { orientation: "landscape", nw: 80, nh: 54,  ww: 120, wh: 80  }  // S7 横
  ];

  var FIGURE_COUNT = 40;
  var figures = [];
  for (var i = 0; i < FIGURE_COUNT; i++) {
    var s = PATTERN[i % PATTERN.length];
    var slot = i % PATTERN.length;
    figures.push({
      id: "fig-" + String(i).padStart(2, "0"),
      index: i,
      slot: slot,
      orientation: s.orientation,
      narrow: { src: "assets/crops/narrow/slot-" + slot + ".svg", w: s.nw, h: s.nh },
      wide:   { src: "assets/crops/wide/slot-" + slot + ".svg",   w: s.ww, h: s.wh }
    });
  }

  window.__CROP_MANIFEST__ = {
    schema: "crop-manifest/v1",
    source: "web/assets/manifest.js (shipped slot fixtures; generator optional)",
    narrowWidthCssPx: 80,
    wideWidthCssPx: 120,
    figureCount: FIGURE_COUNT,
    orientationPattern: PATTERN.map(function (p) { return p.orientation; }),
    figures: figures
  };
})();
