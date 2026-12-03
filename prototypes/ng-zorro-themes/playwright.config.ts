import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  fullyParallel: false,
  workers: 1,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  reporter: 'list',
  use: {
    browserName: 'chromium',
    headless: true,
    launchOptions: {
      executablePath: process.env['CHROME_PATH'] || '/usr/bin/google-chrome',
    },
    viewport: { width: 1280, height: 1000 },
    reducedMotion: 'reduce',
    screenshot: 'only-on-failure',
  },
  webServer: [
    {
      command:
        'npm exec --yes --package=node@22.22.3 -- node dist/ng-zorro-themes/server/server.mjs',
      url: 'http://127.0.0.1:4201',
      reuseExistingServer: !process.env.CI,
      timeout: 30_000,
      env: {
        PORT: '4201',
        NG_ALLOWED_HOSTS: '127.0.0.1,localhost',
      },
    },
    {
      command: 'node scripts/static-server.mjs',
      url: 'http://127.0.0.1:4202',
      reuseExistingServer: !process.env.CI,
      timeout: 30_000,
      env: { PORT: '4202' },
    },
  ],
});
