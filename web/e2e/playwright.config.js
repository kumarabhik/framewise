// E2E suite for the Framewise web shop. Runs against an ALREADY RUNNING server (python -m framewise api);
// it never starts or stops one. Uses the locally installed Chromium so nothing large is downloaded.
import { defineConfig } from "@playwright/test";
import path from "node:path";

const chrome = process.env.FW_CHROME ||
  path.join(process.env.LOCALAPPDATA || "", "ms-playwright", "chromium-1223", "chrome-win64", "chrome.exe");

export default defineConfig({
  testDir: "./specs",
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1, // one shared server and database: keep runs sequential
  retries: 0,
  reporter: [["list"], ["json", { outputFile: "results.json" }]],
  use: {
    baseURL: process.env.FW_BASE_URL || "http://127.0.0.1:8000",
    viewport: { width: 1440, height: 900 },
    headless: true,
    launchOptions: { executablePath: chrome, args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader"] },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
});
