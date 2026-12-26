import { defineConfig, devices } from "@playwright/test";

// `npm test` runs "unit" without a browser. `make e2e` starts a separate stack and runs the rest.
export default defineConfig({
  testDir: "tests",
  outputDir: "test-results",
  workers: 1, // the browser tests change shared data
  forbidOnly: !!process.env.CI,
  reporter: [["list"]],
  timeout: 180_000, // generous, for machines that run other containers too
  expect: { timeout: 45_000 },
  use: {
    baseURL: process.env.E2E_URL ?? "http://localhost:3100",
    trace: "retain-on-failure",
    timezoneId: "Europe/Berlin", // Japanese users must see Japan time anywhere
  },
  projects: [
    { name: "unit", testDir: "tests/unit" },
    { name: "e2e", testDir: "tests/e2e", use: { ...devices["Desktop Chrome"], locale: "ja-JP" } },
  ],
});
