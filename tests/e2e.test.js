const { test } = require("node:test");
const { spawnSync } = require("node:child_process");

test("end-to-end exhibition checks", () => {
  const run = spawnSync("python3", ["-I", "tests/run_tests.py"], {
    encoding: "utf8",
    stdio: "inherit",
  });
  if (run.status !== 0) {
    throw new Error(`e2e suite failed with exit ${run.status}`);
  }
});
