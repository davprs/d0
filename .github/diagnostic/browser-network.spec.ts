// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { expect, test, type Page } from '@playwright/test';

const iterations = 20;

async function interceptMain(page: Page) {
  await page.route(/\/main-[^/]+\.js$/, async (route) => route.continue());
}

for (let iteration = 1; iteration <= iterations; iteration += 1) {
  test(`routed-commit-${iteration}`, async ({ page }) => {
    await interceptMain(page);
    await page.goto('/', { waitUntil: 'commit' });
    await expect(page.locator('[data-hydration-probe]')).toBeVisible();
  });

  test(`unrouted-commit-${iteration}`, async ({ page }) => {
    await page.goto('/', { waitUntil: 'commit' });
    await expect(page.locator('[data-hydration-probe]')).toBeVisible();
  });

  test(`routed-load-${iteration}`, async ({ page }) => {
    await interceptMain(page);
    await page.goto('/', { waitUntil: 'load' });
    await expect(page.locator('[data-hydration-probe]')).toBeVisible();
  });

  test(`api-warmed-routed-commit-${iteration}`, async ({ page }) => {
    expect((await page.request.get('/')).ok()).toBe(true);
    await interceptMain(page);
    await page.goto('/', { waitUntil: 'commit' });
    await expect(page.locator('[data-hydration-probe]')).toBeVisible();
  });
}
