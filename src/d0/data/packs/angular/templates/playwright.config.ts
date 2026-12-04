// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  workers: 1,
  retries: 0,
  fullyParallel: false,
  use: {
    baseURL: process.env.BASE_URL || 'http://127.0.0.1:8080',
    ignoreHTTPSErrors: process.env.D0_PLAYWRIGHT_INSECURE === '1',
    extraHTTPHeaders: process.env.D0_PLAYWRIGHT_FORWARDED_FOR
      ? { 'X-Forwarded-For': process.env.D0_PLAYWRIGHT_FORWARDED_FOR }
      : undefined,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: {
        browserName: 'chromium',
        launchOptions: {
          ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {}),
          ...(process.env.D0_PLAYWRIGHT_CHROMIUM_NET_LOG
            ? {
                args: [
                  `--log-net-log=${process.env.D0_PLAYWRIGHT_CHROMIUM_NET_LOG}`,
                  '--net-log-capture-mode=ExcludeSensitive',
                ],
              }
            : {}),
        },
      },
    },
    { name: 'firefox', use: { browserName: 'firefox' } },
    { name: 'webkit', use: { browserName: 'webkit' } },
  ],
});
