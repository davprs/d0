// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import assert from 'node:assert/strict';
import { checkArtifacts } from './check-artifacts.mjs';

const measurement = { rules: 1, bytes: 200, gzipBytes: 100, sha256: 'a'.repeat(64) };
const totals = { totalBytes: 1000, totalGzipBytes: 400, baselineBytes: 800, baselineGzipBytes: 300 };
const localeThemes = Object.fromEntries(['en', 'it'].map((locale) => [locale, {
  light: { ...measurement },
  dark: { ...measurement },
}]));
const baseline = {
  'primeng-themed': {
    totalBytes: 2000,
    totalGzipBytes: 800,
    baselineBytes: 1600,
    baselineGzipBytes: 600,
    theme: { enabled: true, light: { ...measurement }, dark: { ...measurement }, localeTotals: localeThemes },
    localeTotals: { en: { ...totals }, it: { ...totals } },
  },
};
const report = {
  ui: 'primeng',
  tailwind: false,
  theme: { enabled: true, light: { ...measurement }, dark: { ...measurement }, localeTotals: structuredClone(localeThemes) },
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
  /de theme baseline/,
);
const totalRegression = structuredClone(report);
totalRegression.totalBytes += 201;
totalRegression.localeTotals.it.totalBytes += 201;
assert.throws(() => checkArtifacts(totalRegression, baseline), /totalBytes regressed/);
const themeRegression = structuredClone(report);
themeRegression.theme.light.bytes += 21;
assert.throws(() => checkArtifacts(themeRegression, baseline), /light theme bytes regressed/);
const localeThemeRegression = structuredClone(report);
localeThemeRegression.theme.localeTotals.it.light.bytes += 21;
assert.throws(() => checkArtifacts(localeThemeRegression, baseline), /it light theme bytes regressed/);
const englishOnly = structuredClone(report);
englishOnly.locales = ['en'];
englishOnly.localeTotals = { en: { ...totals } };
englishOnly.theme.localeTotals = { en: { ...localeThemes.en } };
for (const key of ['totalBytes', 'totalGzipBytes', 'baselineBytes', 'baselineGzipBytes']) {
  englishOnly[key] = totals[key];
}
assert.equal(checkArtifacts(englishOnly, baseline), 'primeng-themed');
console.log('Artifact budget rejects locale-only, total, missing-theme, identity, aggregate and per-locale light/dark regressions; subsets use their selected baselines.');
