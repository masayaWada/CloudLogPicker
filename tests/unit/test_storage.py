"""T23 history, T32 migration, F20 settings."""

import json
from pathlib import Path

import pytest

from cloudlogpicker.domain.errors import ValidationError
from cloudlogpicker.domain.models import JobState, LogType
from cloudlogpicker.storage.db import Database, MigrationError
from cloudlogpicker.storage.repository import JobRepository
from cloudlogpicker.storage.settings import Settings, SettingsStore
from tests.conftest import make_spec, utc


def test_settings_roundtrip_and_defaults(tmp_path: Path):
    st = SettingsStore(tmp_path / "settings.json")
    s = st.load()
    assert s.parallelism == 5 and s.aws_role_name == "" and s.history_retention_days == 0
    st.save(Settings(parallelism=8, language="en"))
    assert st.load().parallelism == 8


def test_settings_validation(tmp_path: Path):
    with pytest.raises(ValidationError):
        Settings(parallelism=21).validated()
    with pytest.raises(ValidationError):
        Settings(aws_role_name="bad role").validated()


def test_settings_corrupt_file_kept(tmp_path: Path):
    p = tmp_path / "settings.json"
    p.write_text("{broken")
    assert SettingsStore(p).load() == Settings()
    assert (tmp_path / "settings.json.broken").exists()


def test_settings_contains_no_secret_fields():
    names = set(Settings.__dataclass_fields__)
    assert not any(x in n for n in names for x in ("secret", "token", "password", "key"))


def test_db_wal_and_fk(tmp_path: Path):
    db = Database(tmp_path / "x.db")
    assert db.query("PRAGMA journal_mode")[0][0] == "wal"
    assert db.query("PRAGMA foreign_keys")[0][0] == 1


def test_migration_backup_and_failure_rollback(tmp_path: Path):
    db = Database(tmp_path / "x.db")
    from cloudlogpicker.storage import db as dbmod

    with pytest.raises(MigrationError):
        db.migrate([*dbmod.MIGRATIONS, "CREATE TABLE broken (;"])
    assert db.current_version() == len(dbmod.MIGRATIONS)
    assert (tmp_path / f"x.db.v{len(dbmod.MIGRATIONS)}.bak").exists()


def test_newer_db_refused(tmp_path: Path):
    db = Database(tmp_path / "x.db")
    db.execute("UPDATE schema_meta SET version=99")
    db.close()
    with pytest.raises(MigrationError):
        Database(tmp_path / "x.db")


def test_queue_and_history(tmp_path: Path, repo: JobRepository):
    a = repo.create(make_spec(tmp_path))
    b = repo.create(make_spec(tmp_path, LogType.AWS_WAF))
    assert repo.next_queued().job_id == a
    repo.set_state(a, JobState.COMPLETED)
    repo.set_state(b, JobState.PAUSED, reason="user")
    assert [j.job_id for j in repo.history()] == [a]
    assert repo.delete_history([a, b]) == 1  # unfinished job b kept
    assert repo.get(b).state is JobState.PAUSED


def test_history_retention(tmp_path: Path, repo: JobRepository):
    a = repo.create(make_spec(tmp_path))
    repo.set_state(a, JobState.COMPLETED)
    repo.db.execute("UPDATE jobs SET ended_at=? WHERE job_id=?", ("2020-01-01T00:00:00+00:00", a))
    assert repo.purge_history_older_than(0) == 0  # unlimited
    assert repo.purge_history_older_than(30, now=utc(2026, 1, 1)) == 1


def test_recover_active(tmp_path: Path, repo: JobRepository):
    a = repo.create(make_spec(tmp_path))
    repo.set_state(a, JobState.DOWNLOADING)
    assert repo.recover_active() == [a]
    r = repo.get(a)
    assert r.state is JobState.PAUSED and r.reason_code == "recovered"


def test_spec_roundtrip(tmp_path: Path):
    s = make_spec(tmp_path)
    from cloudlogpicker.domain.models import JobSpec

    assert JobSpec.from_json_dict(json.loads(json.dumps(s.to_json_dict()))) == s
