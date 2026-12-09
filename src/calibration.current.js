/*
 * Team-owned calibration marker script — CURRENT release.
 * Synthetic localhost-only fixture. No network calls, no storage writes.
 * The single element below is the "calibration marker" for this release.
 */
(function () {
  "use strict";

  var CURRENT_RELEASE = "cal-2026-12-09";
  var MARKER_ID = "cal-marker";
  var MARKER_ATTR = "data-cal-release";

  function mountMarker() {
    if (document.getElementById(MARKER_ID)) {
      return; // exactly once, even if the script is somehow evaluated twice
    }
    var marker = document.createElement("div");
    marker.id = MARKER_ID;
    marker.setAttribute(MARKER_ATTR, CURRENT_RELEASE);
    marker.textContent = "calibration:" + CURRENT_RELEASE;
    document.body.appendChild(marker);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountMarker, { once: true });
  } else {
    mountMarker();
  }
})();
