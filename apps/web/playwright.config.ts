import { defineConfig } from "@playwright/test";

const port = Number(process.env.SF_E2E_WEB_PORT || "13010");
const localUrl = `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: "tests",
  timeout: 240000,
  workers: 1,
  webServer: process.env.SF_E2E_START_WEB === "1" ? {
    command: `npm run start -- --hostname 127.0.0.1 --port ${port}`,
    url: localUrl,
    timeout: 30000,
  } : undefined,
  use: {
    baseURL: process.env.SF_E2E_WEB_URL || localUrl,
    viewport: { width: 1460, height: 950 },
    screenshot: "only-on-failure",
    launchOptions: process.env.SF_BROWSER_EXECUTABLE ? { executablePath: process.env.SF_BROWSER_EXECUTABLE } : {},
  },
});
