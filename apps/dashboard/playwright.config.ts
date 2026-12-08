import { existsSync } from "node:fs";
import { defineConfig } from "@playwright/test";

const chromePath = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const useSystemChrome = process.platform === "darwin" && existsSync(chromePath);

export default defineConfig({
  testDir: "./tests",
  workers: 1,
  projects: [
    {name: "desktop", use: {viewport: {width: 1440, height: 1000}}},
    {name: "mobile", use: {viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true}},
  ],
  use: {
    baseURL: "http://127.0.0.1:4181",
    ...(useSystemChrome
      ? {
          launchOptions: {
            executablePath: chromePath,
            args: ["--no-sandbox"],
          },
        }
      : {}),
  },
  webServer: {
    command:
      "npm run build && npx vite preview --host 127.0.0.1 --port 4181 --strictPort",
    port: 4181,
    reuseExistingServer: false,
  },
});
