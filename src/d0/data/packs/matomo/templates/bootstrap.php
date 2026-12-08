<?php
/**
 * SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Operations against the Matomo core bundled in the pinned image. No plugin or
 * runtime download is performed. The command never prints credentials or rows.
 */

declare(strict_types=1);

use Piwik\Access;
use Piwik\Application\Environment;
use Piwik\Common;
use Piwik\Config;
use Piwik\Container\StaticContainer;
use Piwik\Db;
use Piwik\DbHelper;
use Piwik\Plugin\Manager;
use Piwik\Plugins\PrivacyManager\API as PrivacyApi;
use Piwik\Plugins\PrivacyManager\IPAnonymizer;
use Piwik\Plugins\PrivacyManager\LogDataPurger;
use Piwik\Plugins\PrivacyManager\PrivacyManager;
use Piwik\Plugins\PrivacyManager\ReportsPurger;
use Piwik\Plugins\SitesManager\API as SitesApi;
use Piwik\Plugins\UsersManager\API as UsersApi;
use Piwik\Plugins\UsersManager\UserUpdater;
use Piwik\Updater;
use Piwik\Version;

/**
 * A pack-authored failure whose message contains no credential values or rights data.
 * Messages from Matomo, PDO, and other dependencies are not safe to expose verbatim.
 */
final class MatomoOperationException extends RuntimeException
{
}

function requiredEnvironment(string $name): string
{
    $value = getenv($name);
    if ($value === false || $value === '') {
        throw new MatomoOperationException("Missing required environment variable {$name}");
    }
    return $value;
}

function numericEnvironment(string $name, int $minimum, int $maximum): int
{
    $value = requiredEnvironment($name);
    if (preg_match('/^[0-9]+$/D', $value) !== 1) {
        throw new MatomoOperationException("{$name} must be numeric");
    }
    $number = filter_var($value, FILTER_VALIDATE_INT);
    if ($number === false || $number < $minimum || $number > $maximum) {
        throw new MatomoOperationException("{$name} is outside its finite bounds");
    }
    return $number;
}

function administrativePdo(): PDO
{
    $host = requiredEnvironment('MATOMO_DB_HOST');
    $pdo = new PDO(
        "mysql:host={$host};port=3306;dbname=mysql;charset=utf8mb4",
        'root',
        requiredEnvironment('MATOMO_DB_ADMIN_PASSWORD'),
        [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION, PDO::ATTR_EMULATE_PREPARES => false]
    );
    return $pdo;
}

function upsertUser(PDO $pdo, string $login, string $passwordEnvironment): void
{
    if (preg_match('/^[a-z_]+$/D', $login) !== 1) {
        throw new MatomoOperationException('Invalid fixed database login');
    }
    $password = $pdo->quote(requiredEnvironment($passwordEnvironment));
    $pdo->exec("CREATE USER IF NOT EXISTS '{$login}'@'%' IDENTIFIED BY {$password}");
    $pdo->exec("ALTER USER '{$login}'@'%' IDENTIFIED BY {$password}");
}

function prepareDatabase(bool $restore): void
{
    $database = requiredEnvironment('MATOMO_DB_NAME');
    $expected = $restore ? 'matomo_restore' : 'matomo';
    if ($database !== $expected) {
        throw new MatomoOperationException('Unexpected fixed database name');
    }
    $pdo = administrativePdo();
    if ($restore) {
        $statement = $pdo->prepare('SELECT SCHEMA_NAME FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME = ?');
        $statement->execute([$database]);
        if ($statement->fetchColumn() !== false) {
            throw new MatomoOperationException('Restore database already exists; a fresh target is required');
        }
    }
    $pdo->exec("CREATE DATABASE IF NOT EXISTS `{$database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci");
    upsertUser($pdo, 'matomo_runtime', 'MATOMO_DB_RUNTIME_PASSWORD');
    upsertUser($pdo, 'matomo_backup', 'MATOMO_DB_BACKUP_PASSWORD');
    $pdo->exec("GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, REFERENCES, CREATE TEMPORARY TABLES, LOCK TABLES, SHOW VIEW, TRIGGER ON `{$database}`.* TO 'matomo_runtime'@'%'");
    $pdo->exec("GRANT SELECT, SHOW VIEW, TRIGGER ON `{$database}`.* TO 'matomo_backup'@'%'");
}

function bootstrapCore(): void
{
    $root = getenv('MATOMO_ROOT') ?: '/usr/src/matomo';
    $userPath = getenv('MATOMO_USER_PATH') ?: '/matomo-data';
    foreach (['config', 'tmp', 'tmp/assets', 'tmp/cache', 'tmp/logs', 'tmp/templates_c', 'tmp/tcpdf', 'd0-operations'] as $directory) {
        $path = $userPath . '/' . $directory;
        if (!is_dir($path) && !mkdir($path, 0750, true) && !is_dir($path)) {
            throw new MatomoOperationException('Could not create Matomo user directory');
        }
    }
    define('PIWIK_DOCUMENT_ROOT', $root);
    define('PIWIK_INCLUDE_PATH', $root);
    define('PIWIK_USER_PATH', $userPath);
    define('PIWIK_ENABLE_DISPATCH', 0);
    define('PIWIK_ENABLE_ERROR_HANDLER', 0);
    $configPath = $userPath . '/config/config.ini.php';
    if (!is_file($configPath) && file_put_contents($configPath, "; <?php exit; ?> DO NOT REMOVE THIS LINE\n") === false) {
        throw new MatomoOperationException('Could not create the initial Matomo configuration');
    }
    require_once $root . '/core/bootstrap.php';
    // Match Matomo 6 Console::initEnvironment(): this creates and pushes the
    // root DI container required by Config, StaticContainer, and core services.
    (new Environment('cli'))->init();
}

function setConfigValue(string $sectionName, string $key, mixed $value): void
{
    $config = Config::getInstance();
    $section = $config->$sectionName;
    $section[$key] = $value;
    $config->$sectionName = $section;
}

function setDatabaseConfig(string $username, string $passwordEnvironment): void
{
    $database = Config::getInstance()->database;
    $database['host'] = requiredEnvironment('MATOMO_DB_HOST');
    $database['username'] = $username;
    $database['password'] = requiredEnvironment($passwordEnvironment);
    $database['dbname'] = requiredEnvironment('MATOMO_DB_NAME');
    $database['tables_prefix'] = 'matomo_';
    $database['adapter'] = 'MYSQLI';
    $database['charset'] = 'utf8mb4';
    $database['collation'] = 'utf8mb4_unicode_ci';
    Config::getInstance()->database = $database;
}

function setRetentionConfig(int $rawDays, int $reportMonths): void
{
    $values = [
        'delete_logs_enable' => 1,
        'delete_logs_schedule_lowest_interval' => 1,
        'delete_logs_older_than' => $rawDays,
        'delete_logs_max_rows_per_query' => 100000,
        'delete_logs_unused_actions_schedule_lowest_interval' => 1,
        'delete_logs_unused_actions_max_rows_per_query' => 100000,
        'enable_auto_database_size_estimate' => 0,
        'enable_database_size_estimate' => 0,
    ];
    foreach ($values as $key => $value) {
        setConfigValue('Deletelogs', $key, $value);
    }
    $reports = [
        'delete_reports_enable' => 1,
        'delete_reports_older_than' => $reportMonths,
        'delete_reports_keep_basic_metrics' => 0,
        'delete_reports_keep_day_reports' => 0,
        'delete_reports_keep_week_reports' => 0,
        'delete_reports_keep_month_reports' => 0,
        'delete_reports_keep_year_reports' => 0,
        'delete_reports_keep_range_reports' => 0,
        'delete_reports_keep_segment_reports' => 0,
    ];
    foreach ($reports as $key => $value) {
        setConfigValue('Deletereports', $key, $value);
    }
    PrivacyManager::savePurgeDataSettings(array_merge($values, $reports));
}

function installMatomo(): void
{
    $rawDays = numericEnvironment('MATOMO_RAW_RETENTION_DAYS', 1, 36500);
    $reportMonths = numericEnvironment('MATOMO_REPORT_RETENTION_MONTHS', 2, 1200);
    $siteId = numericEnvironment('MATOMO_SITE_ID', 1, 2147483647);
    setDatabaseConfig('matomo_runtime', 'MATOMO_DB_RUNTIME_PASSWORD');
    $general = Config::getInstance()->General;
    if (empty($general['salt'])) {
        $general['salt'] = Common::generateUniqId();
    }
    $general['trusted_hosts'] = ['matomo', 'frontend', '127.0.0.1', 'localhost'];
    // Public origins are enforced by the canonical-host Nginx layer. Matomo's
    // internal admin/operations endpoints are never publicly proxied.
    $general['enable_trusted_host_check'] = 0;
    $general['enable_browser_archiving_triggering'] = 0;
    $general['enable_browser_archiving_triggering_for_range'] = 0;
    $general['enable_internet_features'] = 0;
    $general['enable_auto_update'] = 0;
    $general['enable_update_communication'] = 0;
    $general['enable_plugin_upload'] = 0;
    $general['enable_plugins_admin'] = 0;
    $general['enable_installer'] = 0;
    $general['enable_general_settings_admin'] = 0;
    $general['emails_enabled'] = 0;
    $general['enable_tracking_failures_notification'] = 0;
    $general['disable_tracking_matomo_app_links'] = 1;
    Config::getInstance()->General = $general;
    setConfigValue('Tracker', 'record_statistics', 1);
    Config::getInstance()->forceSave();

    Manager::getInstance()->loadPluginTranslations();
    Manager::getInstance()->loadActivatedPlugins();
    DbHelper::checkDatabaseVersion();
    DbHelper::createTables();
    Db::query(
        'INSERT IGNORE INTO ' . Common::prefixTable('option')
        . ' (option_name, option_value, autoload) VALUES (?, UUID(), 0)',
        ['d0_operations_instance_uuid']
    );
    $anonymous = Db::fetchOne('SELECT login FROM ' . Common::prefixTable('user') . ' WHERE login = ?', ['anonymous']);
    if ($anonymous === false) {
        DbHelper::createAnonymousUser();
    }
    DbHelper::recordInstallVersion();
    Manager::getInstance()->installLoadedPlugins();

    Access::doAsSuperUser(function (): void {
        $updater = new Updater();
        $updates = $updater->getComponentUpdates();
        if (!empty($updates)) {
            $result = $updater->updateComponents($updates);
            if (is_array($result) && (!empty($result['coreError']) || !empty($result['errors']))) {
                throw new MatomoOperationException('Matomo core component update failed');
            }
        }
        Updater::recordComponentSuccessfullyUpdated('core', Version::VERSION);
    });
    setRetentionConfig($rawDays, $reportMonths);
    IPAnonymizer::activate();
    $privacy = new Piwik\Plugins\PrivacyManager\Config();
    $privacy->ipAddressMaskLength = 2;
    $privacy->useAnonymizedIpForVisitEnrichment = true;

    Access::doAsSuperUser(function () use ($siteId): void {
        $users = UsersApi::getInstance();
        if ($users->userExists('admin')) {
            $superusers = array_column($users->getUsersHavingSuperUserAccess(), 'login');
            if (!in_array('admin', $superusers, true)) {
                throw new MatomoOperationException('Existing Matomo admin is not a superuser');
            }
        } else {
            $users->addUser('admin', requiredEnvironment('MATOMO_ADMIN_PASSWORD'), 'admin@example.invalid');
            (new UserUpdater())->setSuperUserAccessWithoutCurrentPassword('admin', true);
        }
        $sites = array_map('intval', SitesApi::getInstance()->getAllSitesId());
        if (!in_array($siteId, $sites, true)) {
            if (!empty($sites) || $siteId !== 1) {
                throw new MatomoOperationException('Configured numeric site ID is absent; it will not be remapped');
            }
            $created = SitesApi::getInstance()->addSite('d0', ['http://frontend:8081'], 0);
            if ($created !== 1) {
                throw new MatomoOperationException('Unexpected initial Matomo site ID');
            }
        }
    });

    // Persistent web configuration never retains the root database credential.
    setDatabaseConfig('matomo_runtime', 'MATOMO_DB_RUNTIME_PASSWORD');
    $general = Config::getInstance()->General;
    unset($general['installation_in_progress'], $general['installation_first_accessed']);
    Config::getInstance()->General = $general;
    Config::getInstance()->forceSave();
}

function loadApplication(): void
{
    Manager::getInstance()->loadPluginTranslations();
    Manager::getInstance()->loadActivatedPlugins();
    Db::createDatabaseObject();
    Access::getInstance();
}

function purgeData(): void
{
    $rawDays = numericEnvironment('MATOMO_RAW_RETENTION_DAYS', 1, 36500);
    $reportMonths = numericEnvironment('MATOMO_REPORT_RETENTION_MONTHS', 2, 1200);
    loadApplication();
    $settings = PrivacyManager::getPurgeDataSettings();
    $expected = [
        'delete_logs_enable' => 1,
        'delete_logs_older_than' => $rawDays,
        'delete_reports_enable' => 1,
        'delete_reports_older_than' => $reportMonths,
        'delete_reports_keep_basic_metrics' => 0,
        'delete_reports_keep_day_reports' => 0,
        'delete_reports_keep_week_reports' => 0,
        'delete_reports_keep_month_reports' => 0,
        'delete_reports_keep_year_reports' => 0,
        'delete_reports_keep_range_reports' => 0,
        'delete_reports_keep_segment_reports' => 0,
    ];
    foreach ($expected as $key => $value) {
        if (!array_key_exists($key, $settings) || (int) $settings[$key] !== $value) {
            throw new MatomoOperationException('Persisted retention differs from overlay; refusing to purge');
        }
    }
    Access::doAsSuperUser(static function () use ($settings): void {
        // This is a non-interactive scheduled task, not the password-confirmed
        // admin API. Invoke the same pinned core services with forced purge.
        if ((int) $settings['delete_logs_enable'] === 1) {
            StaticContainer::get(LogDataPurger::class)->purgeData($settings['delete_logs_older_than'], true);
        }
        if ((int) $settings['delete_reports_enable'] === 1) {
            ReportsPurger::make($settings, PrivacyManager::getAllMetricsToKeep())->purgeData(true);
        }
    });
}

function rightsOperation(array $arguments): void
{
    $action = $arguments[0] ?? '';
    $site = filter_var($arguments[1] ?? null, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
    $visit = filter_var($arguments[2] ?? null, FILTER_VALIDATE_INT, ['options' => ['min_range' => 1]]);
    if (!in_array($action, ['export', 'delete'], true) || $site === false || $visit === false) {
        throw new MatomoOperationException('Invalid rights operation');
    }
    loadApplication();
    $descriptor = [['idsite' => $site, 'idvisit' => $visit]];
    if ($action === 'export') {
        $output = $arguments[3] ?? '';
        if ($output === '' || isset($arguments[4])) {
            throw new MatomoOperationException('Export requires one explicit output path');
        }
        $payload = Access::doAsSuperUser(static fn(): array => PrivacyApi::getInstance()->exportDataSubjects($descriptor));
        $json = json_encode($payload, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
        $handle = @fopen($output, 'x');
        if ($handle === false) {
            throw new MatomoOperationException('Export output already exists or cannot be opened');
        }
        try {
            if (fwrite($handle, $json . "\n") !== strlen($json) + 1 || !fflush($handle)) {
                throw new MatomoOperationException('Could not write complete rights export');
            }
            chmod($output, 0600);
        } finally {
            fclose($handle);
        }
        return;
    }
    if (isset($arguments[3])) {
        throw new MatomoOperationException('Delete accepts only numeric site and visit IDs');
    }
    Access::doAsSuperUser(static fn(): array => PrivacyApi::getInstance()->deleteDataSubjects($descriptor));
}

function suppressRestore(): void
{
    setDatabaseConfig('matomo_runtime', 'MATOMO_DB_RUNTIME_PASSWORD');
    $general = Config::getInstance()->General;
    $general['emails_enabled'] = 0;
    $general['enable_internet_features'] = 0;
    $general['enable_auto_update'] = 0;
    $general['enable_update_communication'] = 0;
    $general['enable_browser_archiving_triggering'] = 0;
    $general['enable_browser_archiving_triggering_for_range'] = 0;
    $general['enable_tracking_failures_notification'] = 0;
    $general['enable_plugin_upload'] = 0;
    $general['enable_plugins_admin'] = 0;
    $general['enable_installer'] = 0;
    $general['disable_tracking_matomo_app_links'] = 1;
    Config::getInstance()->General = $general;
    setConfigValue('Tracker', 'record_statistics', 0);
    Config::getInstance()->forceSave();

    loadApplication();
    Db::exec('UPDATE ' . Common::prefixTable('report') . ' SET deleted = 1');
    $outboundPlugins = [
        'ScheduledReports', 'MobileMessaging', 'Marketplace', 'ProfessionalServices',
        'Feedback', 'CoreUpdater', 'Tour', 'AIAgents', 'AIProviders',
    ];
    foreach ($outboundPlugins as $plugin) {
        if (Manager::getInstance()->isPluginActivated($plugin)) {
            Manager::getInstance()->deactivatePlugin($plugin);
        }
    }
    Config::getInstance()->forceSave();
}

function verifyRestore(): void
{
    $config = Config::getInstance();
    $general = $config->General;
    $tracker = $config->Tracker;
    $database = $config->database;
    $disabled = [
        'emails_enabled', 'enable_internet_features', 'enable_auto_update',
        'enable_update_communication', 'enable_browser_archiving_triggering',
        'enable_browser_archiving_triggering_for_range', 'enable_installer',
    ];
    foreach ($disabled as $key) {
        if (!array_key_exists($key, $general) || (int) $general[$key] !== 0) {
            throw new MatomoOperationException('Restore suppression setting is not persisted');
        }
    }
    if ((int) ($tracker['record_statistics'] ?? 1) !== 0) {
        throw new MatomoOperationException('Restored tracking is not disabled');
    }
    if (($database['host'] ?? '') !== requiredEnvironment('MATOMO_DB_HOST')
        || ($database['dbname'] ?? '') !== 'matomo_restore'
        || ($database['username'] ?? '') !== 'matomo_runtime'
    ) {
        throw new MatomoOperationException('Restored configuration points at an unexpected database');
    }
}

$mode = $argv[1] ?? '';
try {
    if ($mode === 'database') {
        prepareDatabase(false);
        return;
    }
    if ($mode === 'database-restore') {
        prepareDatabase(true);
        return;
    }
    bootstrapCore();
    switch ($mode) {
        case 'version':
            echo Version::VERSION;
            break;
        case 'install':
            installMatomo();
            break;
        case 'retention':
            purgeData();
            break;
        case 'rights':
            rightsOperation(array_slice($argv, 2));
            break;
        case 'suppress-restore':
            suppressRestore();
            break;
        case 'verify-restore':
            verifyRestore();
            break;
        default:
            throw new MatomoOperationException('Unknown bootstrap operation');
    }
} catch (Throwable $error) {
    // Exception classes are safe development diagnostics. Only pack-authored
    // messages are exposed: dependency messages may contain DSNs, credentials,
    // SQL values, or sensitive rights output.
    $knownOperations = [
        'database', 'database-restore', 'install', 'retention', 'rights',
        'suppress-restore', 'verify-restore',
    ];
    $operation = in_array($mode, $knownOperations, true) ? $mode : 'bootstrap';
    $diagnostic = 'Matomo ' . $operation . ' operation failed: ' . get_class($error);
    if ($error instanceof MatomoOperationException) {
        $diagnostic .= ': ' . $error->getMessage();
    }
    fwrite(STDERR, $diagnostic . "\n");
    exit(1);
}
