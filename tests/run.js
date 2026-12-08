// tests/run.js — 测试入口：node tests/run.js
import "./locator.test.js";
import "./checker.test.js";
import "./loader.test.js";
import "./build.test.js";
import { runAll } from "./harness.js";

runAll();
