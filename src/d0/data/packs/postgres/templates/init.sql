-- SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
-- SPDX-License-Identifier: Apache-2.0
\set ON_ERROR_STOP on
SELECT format('CREATE ROLE app_migration LOGIN PASSWORD %L', :'migration_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_migration') \gexec
SELECT format('ALTER ROLE app_migration PASSWORD %L', :'migration_password') \gexec
SELECT format('CREATE ROLE app_runtime LOGIN PASSWORD %L', :'runtime_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_runtime') \gexec
SELECT format('ALTER ROLE app_runtime PASSWORD %L', :'runtime_password') \gexec
ALTER ROLE app_runtime NOCREATEDB NOCREATEROLE NOREPLICATION;
SELECT 'CREATE DATABASE app OWNER app_migration'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'app') \gexec
ALTER DATABASE app OWNER TO app_migration;
REVOKE ALL ON DATABASE app FROM PUBLIC;
GRANT CONNECT ON DATABASE app TO app_runtime;
