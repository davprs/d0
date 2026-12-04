// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import assert from 'node:assert/strict';
import { checkArtifacts } from './check-artifacts.mjs';

const measurement = { rules: 1, bytes: 200, gzipBytes: 100, sha256: 'a'.repeat(64) };
const totals = { totalBytes: 1000, totalGzipBytes: 400, baselineBytes: 800, baselineGzipBytes: 300 };
const baseline = {
  'primeng-themed': {
    totalBytes: 2000,
    totalGzipBytes: 800,
    baselineBytes: 1600,
    baselineGzipBytes: 600,
    theme: { enabled: true, light: { ...measurement }, dark: { ...measurement } },
    localeTotals: { en: { ...totals }, it: { ...totals } },
  },
};
const report = {
  ui: 'primeng',
  tailwind: false,
  theme: { enabled: true, light: { ...measurement }, dark: { ...measurement } },
  locales: ['en', 'it'],
  localeTotals: { en: { ...totals }, it: { ...totals } },
  totalBytes: 2000,
  totalGzipBytes: 800,
  baselineBytes: 1600,
  baselineGzipBytes: 600,
};
assert.equal(checkArtifacts(report, baseline), 'primeng-themed');
assert.throws(() => checkArtifacts({ ...report, theme: { ...report.theme, enabled: false } }, baseline), /No reviewed artifact baseline for identity primeng-unthemed/);
assert.throws(
  () => checkArtifacts({ ...report, theme: { ...report.theme, dark: null } }, baseline),
  /dark rule-set/,
);
const localeRegression = structuredClone(report);
localeRegression.localeTotals.it.totalBytes += 111;
localeRegression.totalBytes += 111;
assert.throws(() => checkArtifacts(localeRegression, baseline), /it totalBytes regressed/);
const nestedRegression = structuredClone(report);
nestedRegression.localeTotals.de = { ...totals };
assert.throws(
  () => checkArtifacts({ ...nestedRegression, locales: ['en', 'it', 'de'] }, baseline),
  /per-locale baseline for de/,
);
const totalRegression = structuredClone(report);
totalRegression.totalBytes += 201;
totalRegression.localeTotals.it.totalBytes += 201;
assert.throws(() => checkArtifacts(totalRegression, baseline), /totalBytes regressed/);
const themeRegression = structuredClone(report);
themeRegression.theme.light.bytes += 21;
assert.throws(() => checkArtifacts(themeRegression, baseline), /light theme bytes regressed/);
console.log('Artifact budget rejects locale-only, total, missing-theme, identity, and light/dark regressions.');
