# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""Offline operational invariants; live evidence is collected by scripts/operations-test.sh."""

from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_backup_is_online_encrypted_and_failure_closed() -> None:
    script = (ROOT / "scripts/postgres/backup.sh").read_text()
    assert "pg_dump " in script
    assert "pg_dumpall " in script and "--globals-only" in script
    assert "restic backup" in script
    assert script.index("restic backup") < script.index("restic forget")
    assert "restic forget --group-by host,tags" in script
    assert "docker stop" not in script and "pg_ctl stop" not in script


def test_restore_replays_globals_only_into_explicit_fresh_isolation() -> None:
    script = (ROOT / "scripts/postgres/restore.sh").read_text()
    assert "CREATE DATABASE app_restore" in script
    assert "-d app_restore" in script
    assert "--no-owner --no-privileges" in script
    assert 'if [ "$RESTORE_POSTGRES_HOST" = "${D0_SERVICE_POSTGRES_HOST:-postgres}" ]' in script
    assert 'sed \'/^CREATE ROLE postgres;$/d\' "$globals" > "$replay"' in script
    globals_replay = (
        '-h "$RESTORE_POSTGRES_HOST" -U postgres -d postgres -v ON_ERROR_STOP=1 -f "$replay"'
    )
    assert globals_replay in script
    assert "pg_restore" in script and "No promotion" in script
    assert "CREATE DATABASE app;" not in script


def test_live_drill_injects_failure_and_retention_overrides() -> None:
    script = (ROOT / "scripts/operations-test.sh").read_text()
    assert "-e POSTGRES_ADMIN_PASSWORD=definitely-wrong" in script
    assert "-e RESTIC_PASSWORD=definitely-wrong" in script
    assert "-e D0_RETENTION_GENERATIONS=1" in script
    assert "-e D0_RETENTION_DAYS=0" in script
