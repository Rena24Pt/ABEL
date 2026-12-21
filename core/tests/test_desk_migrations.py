"""Synthetic desks only. No running terminals, agents or services."""
import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from uuid import UUID

import pytest
from test_worktrees import repo  # noqa: F401

from abel_core import desk_store, git_upgrade, gitbox
from abel_core.desk_store import DeskError, DeskStore
from abel_core.objectives import Objective, Objectives, waits_for


def version_one(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN")
        desk_store._v1(db)
        db.execute("PRAGMA user_version=1")
        db.execute("INSERT INTO projects VALUES(4,'Lab','/lab'), (9,'Other','/other')")
        db.execute("""INSERT INTO plans VALUES
            (8,4,'Old','archived',0,'a','b','Done','',2,3,7),
            (17,4,'Work','active',1,'c','d','Goal','Remember',12,35,22),
            (21,9,'Main','paused',1,'e','f','','',1,1,1)""")
        db.execute("""INSERT INTO terminals VALUES
            (3,4,'shell','Build','/lab','make','start','end',1,'','','','','','',NULL),
            (6,4,'agent','Agent','/tree','','start',NULL,NULL,'codex','abel/work','abc','/repo','session','launch',17),
            (7,4,'agent','Old','/old','','start','end',0,'codex','abel/old','def','/repo','prior','',8)""")
        # Forward references, non-contiguous places and repeated keys in different plans.
        db.execute("""INSERT INTO objectives VALUES
            (4,17,'O2',31,'O9','Child','Task','["check"]','["O5"]','build','codex','pending','','','',0,8,0),
            (4,17,'O9',10,'','Whole','Task','["check"]','[]','build','','pending','','','',0,7,0),
            (4,17,'O5',22,'','First','Task','["check"]','[]','fix','codex','in-progress','','t6','abel/work',11,9,22),
            (4,8,'O2',0,'','Old','Task','["check"]','[]','fix','codex','done','tested','t7','abel/old',2,2,6)""")
        db.execute("""INSERT INTO progress VALUES
            (8,6,'O2','in-progress','','t7','abel/old','then'),
            (8,7,'O2','done','tested','t7','abel/old','later'),
            (17,22,'O5','in-progress','','t6','abel/work','today')""")


def snapshot(path):
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        return (db.execute("PRAGMA user_version").fetchone()[0],
                {name: db.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall()
                 for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")})


def identities(path):
    with closing(sqlite3.connect(path)) as db:
        ids = dict(db.execute("SELECT id,uid FROM plans"))
    assert len(set(ids.values())) == len(ids)
    assert all(str(UUID(uid)) == uid and UUID(uid).version == 4 for uid in ids.values())
    return ids


def test_v1_all_rows_and_bindings_survive_concurrent_open_and_restart(tmp_path):
    path = tmp_path / "desk.db"
    version_one(path)
    before = snapshot(path)
    with ThreadPoolExecutor(4) as pool:
        plans = list(pool.map(lambda _: Objectives(DeskStore(path)).get(4), range(8)))
    assert all(plan == plans[0] for plan in plans)
    assert [o.key for o in plans[0].objectives] == ["O9", "O5", "O2"]
    assert waits_for(plans[0], "O2") == [plans[0].objectives[1]]
    ids = identities(path)
    assert set(ids) == {8, 17, 21}
    version, after = snapshot(path)
    assert version == 2
    for table, rows in before[1].items():
        assert [row[:len(rows[0])] for row in after[table]] == rows
    assert all(row[-4:] == ("",) * 4 for row in after["objectives"])
    assert all(row[-3:] == ("",) * 3 for row in after["terminals"])
    assert all(not after[table] for table in after.keys() - before[1].keys())

    store = DeskStore(path)
    objectives = Objectives(store)
    assert objectives.bindings() == {"t6": 17, "t7": 8}
    assert store.launch("t6") == "launch"
    assert store.terminal("t6").session == "session"
    with pytest.raises(DeskError, match="belongs to a plan"):
        store.move("t6", 9)
    done = objectives.status(4, "O5", "done", "passed")
    assert done.stamp == 23 and waits_for(done, "O2") == []
    added = objectives.save(4, 12, Objective("", "More", "Goal", ("ok",)))
    assert added.objectives[-1].key == "O35"
    assert identities(path) == ids
    backup, = tmp_path.glob("desk.db.before-v2-*.bak")
    assert backup.stat().st_mode & 0o777 == 0o600
    assert snapshot(backup) == before


def test_schema_matches_design_on_fresh_and_upgraded_desks(tmp_path):
    def schema(db):
        return {name: "".join(sql.split()) for name, sql in db.execute(
            "SELECT name,sql FROM sqlite_schema WHERE sql IS NOT NULL")}

    design = Path(__file__).resolve().parents[2] / "docs/workflow/00-design.md"
    ddl = design.read_text().split("## Storage\n", 1)[1].split("```sql\n", 1)[1].split("```", 1)[0]
    with closing(sqlite3.connect(":memory:")) as db:
        desk_store._v1(db)
        db.executescript("\n".join(line.partition("--")[0] for line in ddl.splitlines()))
        expected = schema(db)
    for name in ("fresh", "upgraded"):
        path = tmp_path / name
        if name == "upgraded":
            version_one(path)
        DeskStore(path).projects()
        with closing(sqlite3.connect(path)) as db:
            assert schema(db) == expected
            assert db.execute("PRAGMA user_version").fetchone() == (2,)


def test_fresh_desk_and_each_way_to_create_a_plan(tmp_path):
    store = DeskStore(tmp_path / "desk.db")
    project = store.add_project("/repo").id
    plans = Objectives(store)

    def manage(action, **kw):
        plan = plans.get(project)
        return plans.at(plan.id, plan.stamp).manage(project, plan.revision, action, **kw)

    main = identities(store.path)
    manage("rename", name="Renamed")
    manage("pause")
    manage("resume")
    assert identities(store.path) == main
    manage("create", name="New")
    manage("duplicate", name="Copy")
    ids = identities(store.path)
    assert len(ids) == 3 and ids.items() >= main.items()
    for _ in range(3):
        manage("delete", confirm=True)
    replacement = identities(store.path)
    assert len(replacement) == 1 and set(replacement.values()).isdisjoint(ids.values())
    assert Objectives(DeskStore(store.path)).get(project).name == "Main"
    assert identities(store.path) == replacement
    assert not list(tmp_path.glob("*.bak"))


def test_status_and_edits_keep_storage_only_fields(tmp_path):
    path = tmp_path / "desk.db"
    version_one(path)
    plans = Objectives(DeskStore(path))
    plans.get(4)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""UPDATE objectives SET model='m',effort='low',chosen='file',file_id='first'
                      WHERE key='O2'""")  # same file id in different plans
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE objectives SET file_id='first' WHERE key='O5'")
    plans.save(4, 12, Objective("O2", "Edited", "Task", ("ok",), parent="O9"))
    plans.status(4, "O2", "in-progress")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT model,effort,chosen,file_id FROM objectives WHERE key='O2'").fetchall() == [
            ("m", "low", "file", "first")] * 2
        assert db.execute("SELECT target FROM objective_links WHERE plan=17 AND source='O2'").fetchall() == [("O9",)]


def test_recovery_from_backup_includes_committed_wal(tmp_path):
    path = tmp_path / "desk.db"
    version_one(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("UPDATE projects SET name='Latest' WHERE id=4")
        db.commit()
        before = snapshot(path)
        DeskStore(path).projects()
    backup, = tmp_path.glob("*.bak")
    restored = tmp_path / "restored.db"
    shutil.copy(backup, restored)
    assert snapshot(restored) == before
    assert Objectives(DeskStore(restored)).get(4) == Objectives(DeskStore(path)).get(4)
    assert snapshot(backup) == before


@pytest.mark.parametrize("failure", ["copy", "verification", "publish", "sync"])
def test_failed_backup_never_starts_step(tmp_path, monkeypatch, failure):
    path = tmp_path / "desk.db"
    version_one(path)
    before = snapshot(path)
    connect = sqlite3.connect

    class Fault(sqlite3.Connection):
        def backup(self, target):
            if failure == "copy":
                raise sqlite3.OperationalError("copy failed")
            super().backup(target)

        def execute(self, sql, *args):
            if failure == "verification" and sql == "PRAGMA integrity_check":
                return super().execute("SELECT 'bad copy'")
            return super().execute(sql, *args)

    def reject(*args):
        raise OSError("publication failed")

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", lambda *a, **kw: connect(*a, **kw, factory=Fault))
        if failure == "publish":
            patch.setattr(desk_store.os, "link", reject)
        if failure == "sync":
            patch.setattr(desk_store.os, "fsync", reject)
        patch.setattr(desk_store, "_MIGRATIONS", (desk_store._v1, lambda db: pytest.fail("unprotected upgrade")))
        with pytest.raises(DeskError, match="backed up or upgraded"):
            DeskStore(path).projects()
    assert snapshot(path) == before
    if failure == "sync":
        published, = tmp_path.glob("*.bak")
        assert snapshot(published) == before
    else:
        assert not list(tmp_path.glob("*.bak"))
    DeskStore(path).projects()
    assert snapshot(path)[0] == 2


def test_fresh_installation_is_atomic_even_if_last_step_fails(tmp_path, monkeypatch):
    path = tmp_path / "desk.db"

    def broken(db):
        desk_store._v2(db)
        db.execute("INSERT INTO objective_links VALUES (77,'O1','O2')")

    with monkeypatch.context() as patch:
        patch.setattr(desk_store, "_MIGRATIONS", (desk_store._v1, broken))
        with pytest.raises(DeskError):
            DeskStore(path).projects()
    assert snapshot(path) == (0, {})
    assert DeskStore(path).projects() == []
    assert snapshot(path)[0] == 2
    assert not list(tmp_path.glob("*.bak"))


def test_failed_second_step_rolls_back_only_that_step_and_can_retry(tmp_path, monkeypatch):
    path = tmp_path / "desk.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(desk_store._TABLES[0])
        db.execute("INSERT INTO projects VALUES (42,'Lab','/lab')")
    original = snapshot(path)

    def broken(db):
        desk_store._v2(db)
        db.execute("UPDATE plans SET goal='interrupted'")
        raise sqlite3.OperationalError("no space")

    with monkeypatch.context() as patch:
        patch.setattr(desk_store, "_MIGRATIONS", (desk_store._v1, broken))
        with pytest.raises(DeskError):
            DeskStore(path).add_project("/other")
    first, = tmp_path.glob("*.before-plans-*.bak")
    second, = tmp_path.glob("*.before-v2-*.bak")
    assert snapshot(first) == original
    previous = snapshot(second)
    assert previous[0] == 1 and snapshot(path) == previous
    assert Objectives(DeskStore(path)).get(42).goal == ""
    assert len(list(tmp_path.glob("*.before-v2-*.bak"))) == 2
    assert snapshot(second) == previous


def test_append_step_and_refuse_newer_without_running_work(tmp_path, monkeypatch):
    path = tmp_path / "desk.db"
    version_one(path)

    def third(db):
        assert db.execute("PRAGMA user_version").fetchone() == (2,)
        db.execute("CREATE TABLE extra(value TEXT)")

    with monkeypatch.context() as patch:
        patch.setattr(desk_store, "_MIGRATIONS", (*desk_store._MIGRATIONS, third))
        DeskStore(path).projects()
    previous, = tmp_path.glob("*.before-v3-*.bak")
    assert snapshot(previous)[0] == 2
    assert identities(path) == identities(previous)
    before = path.read_bytes()
    with pytest.raises(DeskError, match="newer ABEL"):
        DeskStore(path).add_project("/another")
    assert path.read_bytes() == before
    assert len(list(tmp_path.glob("*.bak"))) == 2


def test_git_inventory_keeps_old_agent_paths_and_review_gate(tmp_path, monkeypatch, repo):
    path = tmp_path / "desk.db"
    version_one(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE terminals SET repo=? WHERE id=6", (str(repo),))
    root = tmp_path / "git-review"
    monkeypatch.setattr(git_upgrade, "directory", lambda: root)
    git_upgrade.inventory(DeskStore(path))
    assert set(json.loads((root / "previous").read_text())) == {"/lab", "/other", "/repo", "/tree", "/old", str(repo)}
    with pytest.raises(gitbox.Unsafe, match="git-review"):
        git_upgrade.check(gitbox.layout(repo))
    assert list(root.iterdir()) == [root / "previous"]
