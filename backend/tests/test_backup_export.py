import json

import pytest

from app.backup import KEEP_LOCAL, make_backup, restore
from app.db import Database
from app.export import export
from app.runtime import Runtime


def test_backup_restores_the_same_creature(settings, tmp_path):
    db = Database(settings.database_path)
    rt = Runtime(settings, db)
    rt.boot()
    name = rt.sim.alive()[0].name
    file = make_backup(settings.database_path, tmp_path / "backups")  # taken while the app has it open
    db.close()

    new_machine = settings.model_copy(update={"database_path": tmp_path / "elsewhere" / "sandbox.db"})
    restore(file, new_machine.database_path)
    rt2 = Runtime(new_machine, Database(new_machine.database_path))
    rt2.boot()
    assert rt2.sim.alive()[0].name == name


def test_restore_keeps_the_world_it_replaces(settings, tmp_path):
    db = Database(settings.database_path)
    Runtime(settings, db).boot()
    file = make_backup(settings.database_path, tmp_path / "backups")
    db.close()
    restore(file, settings.database_path)
    assert list(settings.database_path.parent.glob("*.before-restore-*"))


def test_empty_database_is_not_a_backup(settings, tmp_path):
    Database(settings.database_path).close()
    with pytest.raises(SystemExit):
        make_backup(settings.database_path, tmp_path / "backups")
    assert not list((tmp_path / "backups").glob("*.gz"))


def test_old_local_backups_are_dropped(settings, tmp_path):
    Runtime(settings, Database(settings.database_path)).boot()
    folder = tmp_path / "backups"
    folder.mkdir()
    for i in range(10):
        (folder / f"fishbowl-2020010{i}T000000Z.db.gz").write_bytes(b"")
    newest = make_backup(settings.database_path, folder)
    left = sorted(folder.glob("*.gz"))
    assert len(left) == KEEP_LOCAL and left[-1] == newest


def test_export_writes_every_table(settings, tmp_path):
    db = Database(settings.database_path)
    rt = Runtime(settings, db)
    rt.boot()
    rt._begin_run()
    rt._log_research()
    counts = export(db, tmp_path / "out")
    assert counts["runs"] == 1 and counts["memory_log"] >= 2
    row = json.loads((tmp_path / "out" / "memory_log.jsonl").read_text().splitlines()[0])
    assert row["text"].startswith("You open your eyes")
