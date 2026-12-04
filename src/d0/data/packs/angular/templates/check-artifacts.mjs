// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

function enforceBudget(actual, expected, label) {
  if (!Number.isFinite(actual) || !Number.isFinite(expected) || expected < 0) {
    throw new Error(`Invalid measurement for ${label}`);
  }
  const regression = expected === 0 ? (actual === 0 ? 0 : Infinity) : (actual - expected) / expected;
  if (regression > 0.1) {
    throw new Error(`${label} regressed ${(regression * 100).toFixed(1)}%; review evidence before updating the baseline`);
  }
}

function checkTheme(actual, expected) {
  if (!actual || actual.enabled !== expected.enabled) {
    throw new Error('Theme identity differs from the reviewed themed/unthemed baseline');
  }
  for (const mode of ['light', 'dark']) {
    const measurement = actual[mode];
    const baseline = expected[mode];
    if (!measurement || !baseline || measurement.rules < 1 || !/^[a-f0-9]{64}$/.test(measurement.sha256)) {
      throw new Error(`Output is missing its stable ${mode} rule-set measurement`);
    }
    enforceBudget(measurement.bytes, baseline.bytes, `${mode} theme bytes`);
    enforceBudget(measurement.gzipBytes, baseline.gzipBytes, `${mode} theme gzip bytes`);
  }
}

export function checkArtifacts(report, baseline) {
  const identity = `${report.ui}${report.tailwind ? '-tailwind' : ''}-${report.theme?.enabled ? 'themed' : 'unthemed'}`;
  const expected = baseline[identity];
  if (!expected) throw new Error(`No reviewed artifact baseline for identity ${identity}`);
  checkTheme(report.theme, expected.theme);
  for (const key of ['totalBytes', 'totalGzipBytes', 'baselineBytes', 'baselineGzipBytes']) {
    enforceBudget(report[key], expected[key], key);
  }
  for (const locale of report.locales) {
    const actual = report.localeTotals?.[locale];
    const expectedLocale = expected.localeTotals?.[locale];
    if (!actual || !expectedLocale) throw new Error(`No reviewed per-locale baseline for ${locale}`);
    for (const key of ['totalBytes', 'totalGzipBytes', 'baselineBytes', 'baselineGzipBytes']) {
      enforceBudget(actual[key], expectedLocale[key], `${locale} ${key}`);
    }
  }
  return identity;
}

async function main() {
  const report = JSON.parse(await readFile(new URL('../artifacts/frontend-build.json', import.meta.url), 'utf8'));
  const baseline = JSON.parse(await readFile(new URL('artifact-baseline.json', import.meta.url), 'utf8'));
  const identity = checkArtifacts(report, baseline);
  console.log(`Artifact measurements for ${identity} and every locale are within the reviewed 10% regression budget.`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) await main();
