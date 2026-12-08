<?php
/**
 * SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Internal, bounded operational telemetry only. No configuration, database,
 * request, or visitor data is read. Missing files intentionally produce no
 * series so the absent-operation alert remains meaningful.
 */
declare(strict_types=1);
header('Content-Type: text/plain; version=0.0.4; charset=utf-8');
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');
http_response_code(200);
$lines = [
    '# HELP d0_matomo_operation_last_success_timestamp_seconds Unix timestamp of a completed Matomo operational job.',
    '# TYPE d0_matomo_operation_last_success_timestamp_seconds gauge',
];
foreach (['archive', 'retention', 'backup'] as $operation) {
    $path = __DIR__ . '/d0-operations/' . $operation . '.success';
    if (!is_file($path) || filesize($path) > 64) {
        continue;
    }
    $value = @file_get_contents($path);
    if ($value === false) {
        continue;
    }
    $value = trim($value);
    if (preg_match('/^' . preg_quote($operation, '/') . ' ([0-9]{1,10})$/D', $value, $matches) !== 1) {
        continue;
    }
    $lines[] = 'd0_matomo_operation_last_success_timestamp_seconds{operation="' . $operation . '"} ' . $matches[1];
}
echo implode("\n", $lines), "\n";
