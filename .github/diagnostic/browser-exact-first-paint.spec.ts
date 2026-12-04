// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { existsSync, unlinkSync } from 'node:fs';
import { chromium, expect, test } from '@playwright/test';

const iterations = 100;
const baseURL = process.env.BASE_URL || 'http://127.0.0.1:8080';

test('exact gated first paint with a fresh browser and failure net-log', async () => {
  test.setTimeout(20 * 60 * 1000);
  for (let iteration = 1; iteration <= iterations; iteration += 1) {
    const netLog = `/tmp/playwright-output/chromium-first-paint-${iteration}.json`;
    const browser = await chromium.launch({
      executablePath: process.env.CHROMIUM_PATH || undefined,
      args: [`--log-net-log=${netLog}`, '--net-log-capture-mode=ExcludeSensitive'],
    });
    let passed = false;
    try {
      await test.step(`exact-gated-first-paint-${iteration}`, async () => {
        const context = await browser.newContext({
          baseURL,
          ignoreHTTPSErrors: process.env.D0_PLAYWRIGHT_INSECURE === '1',
          extraHTTPHeaders: process.env.D0_PLAYWRIGHT_FORWARDED_FOR
            ? { 'X-Forwarded-For': process.env.D0_PLAYWRIGHT_FORWARDED_FOR }
            : undefined,
        });
        const page = await context.newPage();
        const errors: string[] = [];
        page.on('pageerror', (error) => errors.push(error.message));
        let release = () => {};
        const gate = new Promise<void>((resolve) => { release = resolve; });
        let delayed = false;
        await page.route(/\/main-[^/]+\.js$/, async (route) => {
          delayed = true;
          await gate;
          await route.continue();
        });
        try {
          await page.goto('/', { waitUntil: 'commit' });
          await page.waitForSelector('[data-hydration-probe]');
          await expect(page.locator('html')).not.toHaveAttribute('data-application-ready');
          expect(delayed).toBe(true);
          await page.evaluate(() => {
            const probe = document.querySelector('[data-hydration-probe]') as HTMLElement & { retained?: string };
            probe.retained = 'same-node';
          });
        } finally {
          release();
        }
        await expect(page.locator('html')).toHaveAttribute('data-application-ready', 'true');
        expect(await page.evaluate(() => {
          const probe = document.querySelector('[data-hydration-probe]') as HTMLElement & { retained?: string };
          return probe.retained;
        })).toBe('same-node');
        expect(errors).toEqual([]);
      });
      passed = true;
    } finally {
      await browser.close();
      if (passed && existsSync(netLog)) unlinkSync(netLog);
    }
  }
});
