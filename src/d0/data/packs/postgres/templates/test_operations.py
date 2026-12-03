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


def test_restore_never_targets_application_or_replays_globals() -> None:
    script = (ROOT / "scripts/postgres/restore.sh").read_text()
    assert "CREATE DATABASE app_restore" in script
    assert "-d app_restore" in script
    assert "--no-owner --no-privileges" in script
    assert "psql" in script and "$globals" not in script.split("psql", 1)[1]
    assert "CREATE DATABASE app;" not in script
