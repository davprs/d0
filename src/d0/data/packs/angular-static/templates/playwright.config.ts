// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  workers: 1,
  use: {
    baseURL: process.env.BASE_URL || 'http://127.0.0.1:8080',
    ignoreHTTPSErrors: process.env.D0_PLAYWRIGHT_INSECURE === '1',
    extraHTTPHeaders: process.env.D0_PLAYWRIGHT_FORWARDED_FOR
      ? { 'X-Forwarded-For': process.env.D0_PLAYWRIGHT_FORWARDED_FOR }
      : undefined,
    browserName: 'chromium',
    launchOptions: { executablePath: process.env.CHROMIUM_PATH },
  },
});
