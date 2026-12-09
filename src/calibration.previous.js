/*
 * Team-owned calibration marker script — PREVIOUS release fixture.
 * This byte sequence stands in for a node that still serves the prior
 * release. Its SHA-256 differs from the current release on purpose so the
 * current page's subresource-integrity metadata must reject it.
 * Synthetic localhost-only fixture. No network calls, no storage writes.
 */
(function () {
  "use strict";

  var PREVIOUS_RELEASE = "cal-2026-11-11";
  var MARKER_ID = "cal-marker";
  var MARKER_ATTR = "data-cal-release";

  function mountMarker() {
    if (document.getElementById(MARKER_ID)) {
      return;
    }
    var marker = document.createElement("div");
    marker.id = MARKER_ID;
    marker.setAttribute(MARKER_ATTR, PREVIOUS_RELEASE);
    marker.textContent = "calibration:" + PREVIOUS_RELEASE;
    document.body.appendChild(marker);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountMarker, { once: true });
  } else {
    mountMarker();
  }
})();
