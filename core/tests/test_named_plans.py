import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from abel_core.desk_store import DeskError, DeskStore, _TABLES
from abel_core.objectives import Objectives, Objective


def legacy(path):
    with sqlite3.connect(path) as db:
        for table in _TABLES:
            db.execute(table)
        db.execute("ALTER TABLE objectives ADD COLUMN claim_id INTEGER DEFAULT 0")
        db.execute("INSERT INTO projects VALUES(4,'Lab','/lab')")
        db.execute("INSERT INTO plans VALUES(4,'Goal',31,28,55,?)", ("x"*4000,))
        db.execute("ALTER TABLE terminals ADD COLUMN branch TEXT DEFAULT ''")
        db.execute("INSERT INTO terminals VALUES(9,4,'agent','Agent','/tree','','today',NULL,NULL,'abel/old')")
        for i in range(1, 23):
            db.execute("""INSERT INTO objectives VALUES(4,?,?,?,?,'description','["check"]',?,'build','codex',?,?,?,?,12,17,14)""",
                       (f"O{i}", i, "O1" if i == 2 else "", f"Title {i}", '["O1"]' if i > 2 else '[]',
                        "in-progress" if i == 22 else "done" if i == 2 else "pending", "note" if i == 2 else "",
                        "t9" if i == 22 else "", "abel/old" if i == 22 else ""))
        return db.execute("SELECT * FROM objectives ORDER BY place").fetchall()


def test_upgrade(tmp_path):
    path = tmp_path / "desk.db"
    before = legacy(path)
    store = DeskStore(path)
    plans = Objectives(store)
    one = plans.get(4)
    assert (one.name, one.revision, one.stamp, one.wants) == ("Main", 31, 55, "x"*4000)
    assert plans.bindings() == {"t9": one.id} and store.terminal("t9").folder == "/tree"
    assert plans.summaries(4)[0]["running"] == 1
    original, = tmp_path.glob("desk.db.before-plans-*.bak")
    named, = tmp_path.glob("desk.db.before-v2-*.bak")
    with sqlite3.connect(original) as db:
        cols = ",".join(r[1] for r in db.execute("PRAGMA table_info(objectives)"))
    for version, file in enumerate((original, named, path)):
        assert file.stat().st_mode & 0o777 == 0o600
        with sqlite3.connect(file) as db:
            assert db.execute("PRAGMA user_version").fetchone() == (version,)
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert db.execute(f"SELECT {cols} FROM objectives ORDER BY place").fetchall() == before
    assert plans.save(4, 31, Objective("", "More", "Goal", ("ok",))).objectives[-1].key == "O28"


def test_interrupted_upgrade(tmp_path, monkeypatch):
    path = tmp_path / "desk.db"
    before = legacy(path)
    store = DeskStore(path)
    upgrade = store._upgrade

    def interrupt(db, version):
        upgrade(db, version)
        raise KeyboardInterrupt

    monkeypatch.setattr(store, "_upgrade", interrupt)
    with pytest.raises(KeyboardInterrupt):
        store.projects()
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0
        assert db.execute("SELECT * FROM objectives ORDER BY place").fetchall() == before
    assert len(Objectives(DeskStore(path)).get(4).objectives) == 22


def test_isolation(tmp_path):
    store = DeskStore(tmp_path / "desk.db")
    project = store.add_project("/repo").id
    other = store.add_project("/other").id
    plans = Objectives(store)

    def manage(plan, action, **kw):
        return plans.at(plan.id, plan.stamp).manage(project, plan.revision, action, **kw)

    a = plans.accept(project, 0, "Goal", [Objective("O1","One","a",("ok",),agent="codex"), Objective("O2","Two","b",("ok",),("O1",))], "Instructions")
    a = plans.claim(project, a.revision, "O1", "t7", "abel/old")
    b = manage(a, "duplicate", name="Copy")
    assert b.id != a.id and b.wants == a.wants and b.objectives[1].needs == ("O1",)
    assert b.objectives[0] == Objective("O1","One","a",("ok",),changed=1)
    assert Objectives(DeskStore(store.path)).get(project) == b
    with pytest.raises(DeskError):
        plans.at(a.id).get(other)
    with pytest.raises(DeskError):
        manage(b, "select", target=plans.get(other).id)
    with pytest.raises(DeskError):
        manage(b, "delete")
    b = plans.drop(project, b.revision, "O1")
    assert b.objectives[0].needs == () and plans.at(a.id).get(project) == a
    with pytest.raises(DeskError):
        store._do(lambda db: db.execute("UPDATE objectives SET parent='O1' WHERE plan=?", (b.id,)))
    b = manage(manage(b, "pause"), "resume")
    b = manage(manage(b, "archive", confirm=True), "restore")

    def rename(title):
        try:
            return manage(b, "rename", name=title)
        except DeskError as exc:
            assert exc.code == "old_plan"
            return None

    with ThreadPoolExecutor(2) as pool:
        assert sum(bool(p) for p in pool.map(rename, ["First", "Second"])) == 1
    assert manage(plans.get(project), "delete", confirm=True) == a
    with pytest.raises(DeskError):
        manage(a, "delete", confirm=True)


def test_unknown_version_and_backup_failure_leave_source_intact(tmp_path, monkeypatch):
    path = tmp_path / "desk.db"
    before = legacy(path)

    def no_space(**kwargs):
        raise OSError("no space")

    monkeypatch.setattr("abel_core.desk_store.tempfile.mkstemp", no_space)
    with pytest.raises(DeskError):
        DeskStore(path).projects()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT * FROM objectives ORDER BY place").fetchall() == before
        db.execute("PRAGMA user_version=99")
    with pytest.raises(DeskError, match="newer"):
        DeskStore(path).projects()


def test_completion_history_and_stale_status(tmp_path):
    store = DeskStore(tmp_path / "desk.db")
    project = store.add_project("/repo").id
    plans = Objectives(store)
    one = plans.save(project, 0, Objective("", "Task", "Goal", ("ok",)))
    seen = plans.at(one.id, one.stamp)
    seen.status(project, "O1", "in-progress")
    with pytest.raises(DeskError, match="changed"):
        seen.status(project, "O1", "done")
    done = plans.status(project, "O1", "done", "passed")
    completed = plans.at(done.id, done.stamp).manage(project, done.revision, "complete")
    assert completed.state == "completed" and completed.objectives[0].note == "passed"
    with pytest.raises(DeskError):
        plans.status(project, "O1", "pending")
    duplicate = plans.at(completed.id, completed.stamp).manage(project, completed.revision, "duplicate", "Fresh")
    assert duplicate.objectives[0].note == ""
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT plan,note FROM progress WHERE status='done'").fetchall() == [(one.id, "passed")]


def test_empty_plans_and_name_validation(tmp_path):
    store = DeskStore(tmp_path / "desk.db")
    project = store.add_project("/repo").id
    plans = Objectives(store)
    original = plans.get(project)
    seen = plans.at(original.id, 0)
    for name in ("", " ", "MAIN", "x"*61, "one\ntwo"):
        with pytest.raises(DeskError):
            seen.manage(project, 0, "create", name)
    other = seen.manage(project, 0, "create", "Other")
    with pytest.raises(DeskError):
        seen.goal(project, 0, "wrong")
    assert plans.at(original.id).get(project) == original
    assert plans.at(other.id, 0).manage(project, 0, "delete", confirm=True) == original
    assert seen.manage(project, 0, "delete", confirm=True).id > other.id


@pytest.fixture
def partial_tree(tmp_path):
    store = DeskStore(tmp_path / "desk.db")
    project = store.add_project("/repo").id
    plans = Objectives(store)
    other = plans.save(project, 0, Objective("", "Unrelated", "Keep this", ("ok",)))
    other = plans.status(project, "O1", "in-progress")
    plans.at(other.id, other.stamp).manage(project, other.revision, "create", "Tree")
    plans.accept(project, 0, "Goal", [
        Objective("O1", "Parent", "Goal", ("ok",)),
        Objective("O2", "First", "Goal", ("ok",), parent="O1"),
        Objective("O3", "Second", "Goal", ("ok",), parent="O1"),
    ])
    plans.status(project, "O2", "in-progress")
    tree = plans.status(project, "O2", "done")
    assert [o.status for o in tree.objectives] == ["in-progress", "done", "pending"]
    return plans, tree, other


@pytest.mark.parametrize("action", ["archive", "delete"])
def test_idle_partial_tree_can_be_archived_or_deleted(partial_tree, action):
    plans, tree, other = partial_tree
    result = plans.at(tree.id, tree.stamp).manage(tree.project, tree.revision, action, confirm=True)
    if action == "archive":
        assert result.id == tree.id and result.state == "archived"
        assert result.objectives == tree.objectives
    else:
        assert result == other
        assert [p["id"] for p in plans.summaries(tree.project)] == [other.id]
    assert plans.at(other.id).get(tree.project) == other


@pytest.mark.parametrize("action", ["archive", "delete"])
@pytest.mark.parametrize("handoff", [False, True])
def test_running_child_or_pending_handoff_protects_tree(partial_tree, action, handoff):
    plans, tree, _ = partial_tree
    if handoff:
        active = plans.claim(tree.project, tree.revision, "O3")
    else:
        active = plans.status(tree.project, "O3", "in-progress")
    with pytest.raises(DeskError) as error:
        plans.at(active.id, active.stamp).manage(tree.project, active.revision, action, confirm=True)
    assert error.value.code == "still_running"
    assert plans.get(tree.project) == active


def test_open_agent_prevents_deletion_after_child_finishes(partial_tree):
    plans, tree, other = partial_tree
    agent = plans.store.add_agent(tree.project, "codex", "Agent", "/tree")
    plans.claim(tree.project, tree.revision, "O3", agent.name)
    finished = plans.status(tree.project, "O3", "done")
    scope = plans.at(tree.id, finished.stamp)
    with pytest.raises(DeskError) as error:
        scope.manage(tree.project, tree.revision, "delete", confirm=True)
    assert error.value.code == "still_running"
    plans.store.ended(agent.name, 0)
    assert scope.manage(tree.project, tree.revision, "delete", confirm=True) == other


def test_tree_progress_excludes_parents_and_cancelled_children(partial_tree):
    plans, tree, _ = partial_tree

    def check_counts(done, total):
        summary = next(p for p in plans.summaries(tree.project) if p["id"] == tree.id)
        assert (summary["done"], summary["of"]) == plans.stamps()[tree.project][2:] == (done, total)

    check_counts(1, 2)
    plans.status(tree.project, "O3", "cancelled", "No longer needed")
    check_counts(1, 1)
    plans.status(tree.project, "O2", "pending")
    plans.status(tree.project, "O2", "cancelled", "No longer needed")
    check_counts(0, 0)
