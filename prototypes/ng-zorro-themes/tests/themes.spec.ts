import { test, expect, type Page } from '@playwright/test';
import { mkdir, readFile, writeFile } from 'node:fs/promises';

type Mode = 'ssr' | 'static';
const modes: Mode[] = ['ssr', 'static'];
const base: Record<Mode, string> = {
  ssr: 'http://127.0.0.1:4201',
  static: 'http://127.0.0.1:4202',
};
const errors = new WeakMap<Page, string[]>();
const details: unknown[] = [];
const outcomes: unknown[] = [];

function record(label: string, value: unknown) {
  details.push({ label, value });
}

async function choose(page: Page, preference: 'System' | 'Light' | 'Dark') {
  await page
    .locator('label[nz-radio]')
    .filter({ hasText: new RegExp(`^${preference}$`) })
    .click();
}

async function boot(page: Page, mode: Mode, path = '') {
  await page.goto(`${base[mode]}/${path}`);
  await expect(page.locator('[data-hydration-probe]')).toBeVisible();
  await expect(page.locator('#bootstrap-state')).toHaveText('early bootstrap');
  await page.waitForLoadState('networkidle');
}

async function snapshot(page: Page) {
  return page.evaluate(() => {
    const read = (selector: string) => {
      const element = document.querySelector(selector);
      if (!element) return null;
      const style = getComputedStyle(element);
      return {
        color: style.color,
        background: style.backgroundColor,
        border: style.borderColor,
        boxShadow: style.boxShadow,
      };
    };
    return {
      theme: document.documentElement.getAttribute('data-theme'),
      preference: document.documentElement.getAttribute('data-theme-preference'),
      colorScheme: getComputedStyle(document.documentElement).colorScheme,
      body: read('body'),
      primary: read('#primary-action'),
      disabled: read('#disabled-action'),
      input: read('#enabled-input'),
      disabledInput: read('#disabled-input'),
      invalidInput: read('#invalid-input'),
      invalid: read('.ant-form-item-explain-error'),
      success: read('#success-alert .ant-alert'),
      error: read('#error-alert .ant-alert'),
      selectOverlay: read('.ant-select-dropdown'),
      modal: read('.ant-modal-content'),
      tooltip: read('.ant-tooltip-inner'),
    };
  });
}

test.beforeEach(async ({ page }) => {
  errors.set(page, []);
  page.on('pageerror', (error) => errors.get(page)?.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') errors.get(page)?.push(message.text());
  });
  await page.addInitScript(() => {
    const target = window as unknown as { __cspViolations: string[] };
    target.__cspViolations = [];
    document.addEventListener('securitypolicyviolation', (event) => {
      target.__cspViolations.push(`${event.effectiveDirective}: ${event.blockedURI}`);
    });
  });
});

test.afterEach(async ({ page }, testInfo) => {
  const pageErrors = errors.get(page) || [];
  const allowedFailure = testInfo.title.includes('bootstrap failure')
    ? pageErrors.filter((error) => !error.includes('net::ERR_FAILED'))
    : pageErrors;
  const violations = await page
    .evaluate(() => {
      return (window as unknown as { __cspViolations?: string[] }).__cspViolations ?? [];
    })
    .catch(() => []);
  outcomes.push({
    test: testInfo.title,
    status: testInfo.status,
    consoleErrors: pageErrors,
    cspViolations: violations,
  });
  expect(violations, 'enforced CSP violations').toEqual([]);
  expect(allowedFailure, 'console/page errors').toEqual([]);
});

test.afterAll(async () => {
  await mkdir('evidence', { recursive: true });
  await writeFile(
    'evidence/results.json',
    JSON.stringify(
      {
        generatedAt: new Date().toISOString(),
        browser: 'system Google Chrome via Playwright',
        details,
        outcomes,
      },
      null,
      2,
    ) + '\n',
  );
});

for (const mode of modes) {
  test.describe(mode, () => {
    test(`${mode}: dark first paint precedes Angular and hydration reuses SSR/prerendered DOM`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: 'light' });
      await page.addInitScript(() => localStorage.setItem('prototype.theme', 'dark'));
      let release = () => {};
      const gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      let delayed = false;
      await page.route(/\/main-[^/]+\.js$/, async (route) => {
        delayed = true;
        await gate;
        await route.continue();
      });

      try {
        await page.goto(`${base[mode]}/${mode === 'static' ? 'forms/deep' : ''}`, {
          waitUntil: 'commit',
        });
        await page.waitForSelector('[data-hydration-probe]');
        await expect.poll(() => page.locator('html').getAttribute('data-theme')).toBe('dark');
        await page.waitForFunction(() => {
          const primary = document.querySelector('#primary-action');
          return (
            getComputedStyle(document.body).backgroundColor === 'rgb(0, 0, 0)' &&
            primary &&
            getComputedStyle(primary).backgroundColor === 'rgb(23, 125, 220)'
          );
        });
        const beforeMain = await snapshot(page);
        const neutralText = {
          preference: await page.locator('#preference').textContent(),
          effective: await page.locator('#effective').textContent(),
          bootstrap: await page.locator('#bootstrap-state').textContent(),
        };
        await page.evaluate(() => {
          (
            document.querySelector('[data-hydration-probe]') as unknown as { __marker: string }
          ).__marker = 'retained';
        });
        await page.screenshot({ path: `evidence/${mode}-first-paint-dark.png`, fullPage: true });
        expect(delayed).toBe(true);
        expect(beforeMain.body?.background).toBe('rgb(0, 0, 0)');
        expect(beforeMain.primary?.background).toBe('rgb(23, 125, 220)');
        expect(neutralText).toEqual({
          preference: 'system',
          effective: 'light',
          bootstrap: 'fallback light',
        });
        record(`${mode} before Angular main`, { beforeMain, neutralText });
      } finally {
        release();
      }

      await page.waitForLoadState('networkidle');
      await expect(page.locator('#preference')).toHaveText('dark');
      await expect(page.locator('#effective')).toHaveText('dark');
      const retained = await page.evaluate(() => {
        return (
          document.querySelector('[data-hydration-probe]') as unknown as { __marker?: string }
        ).__marker;
      });
      expect(retained, 'same DOM node survives hydration').toBe('retained');
    });

    test(`${mode}: system, explicit preference, invalid storage, reload, and OS changes`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: 'dark' });
      await boot(page, mode);
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
      await expect(page.locator('#preference')).toHaveText('system');

      await page.emulateMedia({ colorScheme: 'light' });
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
      await choose(page, 'Dark');
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
      expect(await page.evaluate(() => localStorage.getItem('prototype.theme'))).toBe('dark');
      await page.emulateMedia({ colorScheme: 'light' });
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');

      await choose(page, 'System');
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
      await page.emulateMedia({ colorScheme: 'dark' });
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
      await choose(page, 'Light');
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
      await page.reload();
      await expect(page.locator('#preference')).toHaveText('light');
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
      record(
        `${mode} preference lifecycle`,
        'missing -> OS; explicit overrides OS; system follows OS; explicit choice survives reload',
      );
    });

    test(`${mode}: corrupt storage falls back to system and can be repaired`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: 'dark' });
      await page.addInitScript(() => localStorage.setItem('prototype.theme', 'not-a-theme'));
      await boot(page, mode);
      await expect(page.locator('#preference')).toHaveText('system');
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
      await choose(page, 'Light');
      expect(await page.evaluate(() => localStorage.getItem('prototype.theme'))).toBe('light');
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    });

    test(`${mode}: blocked storage remains usable in memory`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: 'light' });
      await page.addInitScript(() => {
        Storage.prototype.getItem = () => {
          throw new DOMException('Blocked', 'SecurityError');
        };
        Storage.prototype.setItem = () => {
          throw new DOMException('Blocked', 'SecurityError');
        };
      });
      await boot(page, mode);
      await expect(page.locator('#preference')).toHaveText('system');
      await choose(page, 'Dark');
      await expect(page.locator('#preference')).toHaveText('dark');
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
      await expect(page.locator('#primary-action')).toHaveCSS(
        'background-color',
        'rgb(23, 125, 220)',
      );
      await choose(page, 'Light');
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    });

    test(`${mode}: bootstrap failure leaves stable light and allows manual recovery`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: 'dark' });
      await page.route('**/theme-bootstrap.js', (route) => route.abort());
      await page.goto(base[mode]);
      await expect(page.locator('[data-hydration-probe]')).toBeVisible();
      await expect(page.locator('#bootstrap-state')).toHaveText('fallback light');
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
      await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(255, 255, 255)');
      await choose(page, 'Dark');
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
      await expect(page.locator('#bootstrap-state')).toHaveText('early bootstrap');
    });

    test(`${mode}: forms and open overlays switch together without theme requests`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: 'light' });
      await boot(page, mode);
      await page.locator('#enabled-input').focus();
      await page.waitForTimeout(350);
      const focusShadow = await page
        .locator('#enabled-input')
        .evaluate((element) => getComputedStyle(element).boxShadow);
      expect(focusShadow).not.toBe('none');
      await expect(page.locator('#disabled-action')).toBeDisabled();
      await page.emulateMedia({ colorScheme: 'dark' });
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
      await page.waitForTimeout(350);
      const darkFocusShadow = await page
        .locator('#enabled-input')
        .evaluate((element) => getComputedStyle(element).boxShadow);
      expect(darkFocusShadow).not.toBe('none');
      await page.emulateMedia({ colorScheme: 'light' });
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');

      const stylesheetRequests: string[] = [];
      page.on('request', (request) => {
        if (request.resourceType() === 'stylesheet') stylesheetRequests.push(request.url());
      });
      await page.locator('.ant-select-selector').click();
      await expect(page.locator('.ant-select-dropdown')).toBeVisible();
      await page.waitForTimeout(350);
      const light = await snapshot(page);
      await page.emulateMedia({ colorScheme: 'dark' });
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
      await page.waitForTimeout(350);
      const dark = await snapshot(page);
      await expect(page.locator('.ant-select-dropdown')).toBeVisible();

      expect(light.primary?.background).toBe('rgb(24, 144, 255)');
      expect(dark.primary?.background).toBe('rgb(23, 125, 220)');
      expect(light.body?.background).not.toBe(dark.body?.background);
      expect(light.input?.background).not.toBe(dark.input?.background);
      expect(light.selectOverlay?.background).toBe('rgb(255, 255, 255)');
      expect(dark.selectOverlay?.background).toBe('rgb(31, 31, 31)');
      expect(light.input?.background).toBe('rgb(255, 255, 255)');
      expect(dark.input?.background).toBe('rgba(0, 0, 0, 0)');
      expect(light.success?.background).not.toBe(dark.success?.background);
      expect(light.error?.background).not.toBe(dark.error?.background);
      expect(light.disabled?.background).not.toBe(dark.disabled?.background);
      expect(light.disabledInput?.background).not.toBe(dark.disabledInput?.background);
      expect(light.invalidInput?.border).not.toBe('rgba(0, 0, 0, 0)');
      expect(dark.invalidInput?.border).not.toBe('rgba(0, 0, 0, 0)');
      expect(dark.colorScheme).toBe('dark');

      await page.keyboard.press('Escape');
      await page.locator('#open-modal').click();
      await expect(page.locator('.ant-modal-content')).toBeVisible();
      await page.waitForTimeout(350);
      const darkModal = await snapshot(page);
      await page.locator('#modal-theme-toggle').click();
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
      await page.waitForTimeout(350);
      const lightModal = await snapshot(page);
      await expect(page.locator('.ant-modal-content')).toBeVisible();
      expect(darkModal.modal?.background).toBe('rgb(31, 31, 31)');
      expect(lightModal.modal?.background).toBe('rgb(255, 255, 255)');

      await page.locator('.ant-modal-footer .ant-btn-primary').click();
      await page.emulateMedia({ colorScheme: 'light' });
      await choose(page, 'System');
      await page.locator('#tooltip-action').hover();
      await expect(page.locator('.ant-tooltip-inner')).toBeVisible();
      const lightTooltip = await snapshot(page);
      expect(lightTooltip.tooltip?.background).not.toBe('rgba(0, 0, 0, 0)');
      await page.emulateMedia({ colorScheme: 'dark' });
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
      await expect(page.locator('.ant-tooltip-inner')).toBeVisible();
      const darkTooltip = await snapshot(page);
      expect(darkTooltip.tooltip?.background).not.toBe('rgba(0, 0, 0, 0)');
      expect(lightTooltip.tooltip?.background).not.toBe(darkTooltip.tooltip?.background);
      expect(stylesheetRequests).toEqual([]);
      record(`${mode} component and overlay snapshots`, {
        focusShadow,
        darkFocusShadow,
        light,
        dark,
        darkModal,
        lightModal,
        lightTooltip,
        darkTooltip,
        stylesheetRequests,
      });
    });

    test(`${mode}: cross-tab storage events synchronize preference`, async ({ page, context }) => {
      await page.emulateMedia({ colorScheme: 'light' });
      await boot(page, mode);
      const other = await context.newPage();
      await other.goto(base[mode]);
      await expect(other.locator('#bootstrap-state')).toHaveText('early bootstrap');
      await choose(page, 'Dark');
      await expect(other.locator('html')).toHaveAttribute('data-theme', 'dark');
      await expect(other.locator('#preference')).toHaveText('dark');
      await choose(page, 'System');
      await expect(other.locator('html')).toHaveAttribute('data-theme', 'light');
      await expect(other.locator('#preference')).toHaveText('system');
      await other.close();
    });
  });
}

test('SSR response nonces match style DOM and are fresh; static output is byte-identical at deep links', async ({
  request,
}) => {
  const first = await request.get(`${base.ssr}/forms/deep`);
  const second = await request.get(`${base.ssr}/forms/deep`);
  expect(first.status()).toBe(200);
  const html = await first.text();
  const csp = first.headers()['content-security-policy'] || '';
  const nonce = /style-src 'self' 'nonce-([^']+)'/.exec(csp)?.[1];
  const secondNonce = /style-src 'self' 'nonce-([^']+)'/.exec(
    second.headers()['content-security-policy'] || '',
  )?.[1];
  expect(nonce).toBeTruthy();
  expect(secondNonce).toBeTruthy();
  expect(secondNonce).not.toBe(nonce);
  expect(first.headers()['cache-control']).toBe('no-store');
  expect(html).toContain(`data-csp-nonce="${nonce}"`);
  expect(html).toContain('ng-server-context="ssr"');
  for (const match of html.matchAll(/<style\b([^>]*)>/g)) {
    expect(match[1]).toContain(`nonce="${nonce}"`);
  }
  const inlineScripts = [...html.matchAll(/<script\b([^>]*)>/g)]
    .map((match) => match[1])
    .filter(
      (attributes) => !attributes.includes('src=') && !attributes.includes('application/json'),
    );
  expect(inlineScripts).toEqual([]);

  for (const path of ['', 'forms/deep']) {
    const response = await request.get(`${base.static}/${path}`);
    expect(response.status()).toBe(200);
    const served = await response.body();
    const emitted = await readFile(
      `dist-static/ng-zorro-themes/browser/${path ? `${path}/` : ''}index.html`,
    );
    expect(served.equals(emitted), `unchanged static ${path || 'root'} bytes`).toBe(true);
    const staticCsp = response.headers()['content-security-policy'] || '';
    expect(staticCsp).toContain("script-src 'self'");
    expect(staticCsp).toContain("style-src 'self' 'unsafe-inline'");
    expect(response.headers()['cache-control']).toBe('no-cache');
    const text = served.toString();
    expect(text).toContain('ng-server-context="ssg"');
    expect(text).not.toContain('data-csp-nonce');
    expect(text).not.toContain('ng-event-dispatch-contract');
  }
  record('response and unchanged-artifact checks', {
    ssrNonceFresh: true,
    staticDeepLinksByteIdentical: ['/', '/forms/deep'],
  });
});
