// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { chromium, expect, test, type Browser, type Page } from '@playwright/test';

const iterations = 10;
const baseURL = process.env.BASE_URL || 'http://127.0.0.1:8080';

async function openPage(browser: Browser): Promise<Page> {
  const context = await browser.newContext({
    baseURL,
    ignoreHTTPSErrors: process.env.D0_PLAYWRIGHT_INSECURE === '1',
    extraHTTPHeaders: process.env.D0_PLAYWRIGHT_FORWARDED_FOR
      ? { 'X-Forwarded-For': process.env.D0_PLAYWRIGHT_FORWARDED_FOR }
      : undefined,
  });
  return context.newPage();
}

for (const variant of ['routed-commit', 'unrouted-commit', 'routed-load', 'settled-routed-commit']) {
  test(`${variant} with a fresh browser`, async () => {
    test.setTimeout(10 * 60 * 1000);
    for (let iteration = 1; iteration <= iterations; iteration += 1) {
      const browser = await chromium.launch({
        executablePath: process.env.CHROMIUM_PATH || undefined,
      });
      try {
        const page = await openPage(browser);
        if (variant.startsWith('routed') || variant.startsWith('settled')) {
          await page.route(/\/main-[^/]+\.js$/, async (route) => route.continue());
        }
        if (variant.startsWith('settled')) await page.waitForTimeout(2000);
        await test.step(`${variant}-${iteration}`, async () => {
          await page.goto('/', { waitUntil: variant.endsWith('load') ? 'load' : 'commit' });
          await expect(page.locator('[data-hydration-probe]')).toBeVisible();
        });
      } finally {
        await browser.close();
      }
    }
  });
}
