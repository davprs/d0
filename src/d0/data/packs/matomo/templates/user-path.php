<?php
/**
 * SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
 * SPDX-License-Identifier: Apache-2.0
 */
declare(strict_types=1);
if (!defined('PIWIK_USER_PATH')) {
    define('PIWIK_USER_PATH', getenv('MATOMO_USER_PATH') ?: '/matomo-data');
}
