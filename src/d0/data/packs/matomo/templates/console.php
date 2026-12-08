<?php
/**
 * SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Run the pinned core console with retained configuration outside its source tree.
 */
declare(strict_types=1);
$root = getenv('MATOMO_ROOT') ?: '/usr/src/matomo';
require __DIR__ . '/user-path.php';
require $root . '/console';
