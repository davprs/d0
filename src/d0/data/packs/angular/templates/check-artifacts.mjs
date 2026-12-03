// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import { readFile } from 'node:fs/promises';

const report = JSON.parse(await readFile(new URL('../artifacts/frontend-build.json', import.meta.url), 'utf8'));
const baseline = JSON.parse(await readFile(new URL('artifact-baseline.json', import.meta.url), 'utf8'));
const expected = baseline[`${report.ui}${report.tailwind ? '-tailwind' : ''}`];
if (!expected) throw new Error('No reviewed artifact baseline for this configuration');
for (const key of ['baselineBytes', 'baselineGzipBytes']) {
  const regression = (report[key] - expected[key]) / expected[key];
  if (regression > 0.1) {
    throw new Error(`${key} regressed ${(regression * 100).toFixed(1)}%; review evidence before updating the baseline`);
  }
}
console.log('Artifact measurements are within the reviewed 10% regression budget.');
