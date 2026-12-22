import os
import stat

import pytest

from abel_core.desk_store import MAX_PROJECTS, MAX_SHELLS, DeskError, DeskStore


@pytest.fixture
def store(tmp_path):
    return DeskStore(tmp_path / "state" / "desk.db")


@pytest.fixture
def project(store):
    return store.add_project("/tmp/lab")


def refused(code, work, *args):
    with pytest.raises(DeskError) as e:
        work(*args)
    assert e.value.code == code


def test_ids_are_never_used_again(store, project):
    first = store.add_terminal(project.id, "", "/tmp")
    store.drop(first.name)
    assert store.add_terminal(project.id, "", "/tmp").id > first.id


def test_a_folder_is_one_project(store, project):
    assert (project.name, project.folder) == ("lab", "/tmp/lab") and store.project_at("/tmp/lab") == project
    assert store.project_at("/tmp/other") is None
    refused("exists", store.add_project, "/tmp/lab")


def test_projects_are_by_name_and_keep_the_name_given(store):
    for folder, name in (("/1", "b"), ("/2", "A"), ("/3", "c")):
        store.add_project(folder, name)
    assert [p.name for p in store.projects()] == ["A", "b", "c"]


def test_the_limits(store, project):
    for _ in range(MAX_SHELLS):
        last = store.add_terminal(project.id, "", "/tmp")
    refused("full", store.add_terminal, project.id, "", "/tmp")
    store.ended(last.name, 0)
    again = store.add_terminal(project.id, "", "/tmp")  # an ended one is not counted
    refused("full", store.again, last.name)  # nor may it come back past the limit
    store.ended(again.name, 0)
    assert store.again(last.name).ended is None
    for n in range(MAX_PROJECTS - 1):
        store.add_project(f"/p{n}")
    refused("full", store.add_project, "/one-more")


def test_a_project_with_a_running_shell_is_not_forgotten(store, project):
    shell = store.add_terminal(project.id, "", "/tmp")
    refused("still_running", store.forget_project, project.id)
    store.ended(shell.name, 0)
    store.forget_project(project.id)
    assert store.projects() == [] and store.terminals() == []
    refused("not_found", store.forget_project, project.id)


def test_default_names(store, project):
    one, two = store.add_terminal(project.id, "", "/tmp"), store.add_terminal(project.id, "", "/tmp")
    assert (one.title, two.title) == ("shell 1", "shell 2")
    store.drop(one.name)
    assert store.add_terminal(project.id, "", "/tmp").title == "shell 1"


@pytest.mark.parametrize("bad", ["a\nb", "a\x1bb", "x" * 61, "‮abc", "\x00"])
def test_a_name_is_one_plain_line(store, project, bad):
    shell = store.add_terminal(project.id, "ok", "/tmp")
    refused("bad_text", store.add_terminal, project.id, bad, "/tmp")
    refused("bad_text", store.rename, shell.name, bad)
    refused("bad_text", store.add_project, "/x", bad)


def test_a_command_is_one_line_and_may_be_long(store, project):
    assert store.add_terminal(project.id, "", "/tmp", "ssh " + "x" * 900).command.startswith("ssh")
    refused("bad_text", store.add_terminal, project.id, "", "/tmp", "a\nb")
    refused("bad_text", store.add_terminal, project.id, "", "/tmp", "x" * 1001)


def test_a_folder_whose_name_is_not_plain_still_gets_a_name(store):
    assert store.add_project("/tmp/a\x1bb" + "x" * 80).name
    assert store.add_project("/").name


def test_an_empty_new_title_is_refused(store, project):
    refused("bad_text", store.rename, store.add_terminal(project.id, "", "/tmp").name, "  ")


def test_a_terminal_moves_and_keeps_its_folder(store, project):
    web, shell = store.add_project("/tmp/web"), store.add_terminal(project.id, "box", "/tmp/lab")
    moved = store.move(shell.name, web.id)
    assert (moved.project, moved.folder, moved.title) == (web.id, "/tmp/lab", "box") and store.terminals(project.id) == []
    refused("not_found", store.move, shell.name, 99)
    refused("not_found", store.move, "t99", web.id)
    assert store.terminal(shell.name).project == web.id


def test_ended_keeps_the_first_time_and_code(store, project):
    name = store.add_terminal(project.id, "", "/tmp").name
    store.ended(name, 3)
    first = store.terminal(name)
    store.ended(name, None)
    assert store.terminal(name) == first and first.code == 3 and first.ended
    back = store.again(name)
    assert back.ended is None and back.code is None and back.id == first.id


@pytest.mark.parametrize("name", ["t99", "t0", "99", "t1;", ""])
def test_an_unknown_terminal_is_not_found(store, name):
    refused("not_found", store.terminal, name)


def test_the_file_is_private_and_a_link_is_refused(tmp_path):
    store = DeskStore(tmp_path / "a" / "desk.db")
    store.projects()
    assert stat.S_IMODE(os.stat(store.path).st_mode) == 0o600
    link = tmp_path / "link.db"
    link.symlink_to(store.path)
    refused("io_error", DeskStore(link).projects)


def test_synthetic_lock_refuses_replacement_and_stale_writes(tmp_path):
    import sqlite3
    from contextlib import closing
    from abel_core.run_store import SyntheticDesk

    with SyntheticDesk(tmp_path) as desk:
        refused("busy", SyntheticDesk, tmp_path)
        with closing(sqlite3.connect(desk.path)) as db, db:
            db.execute("UPDATE run_executor SET epoch=epoch+1")
        refused("stale_executor", desk.add_project, "/no")
    with SyntheticDesk(tmp_path) as desk:
        assert desk.epoch == 3 and not desk.projects()
        lock = tmp_path / "desk.executor.lock"
        lock.rename(tmp_path / "old")
        lock.touch(mode=0o600)
        refused("unsafe", desk.projects)
        refused("busy", SyntheticDesk, tmp_path)
    refused("unsafe", SyntheticDesk, tmp_path)
    refused("stale_executor", desk.projects)


def test_executor_never_follows_a_link(tmp_path):
    from abel_core.run_store import SyntheticDesk

    target = tmp_path / "unrelated"
    target.touch()
    (tmp_path / "desk.executor.lock").symlink_to(target)
    with pytest.raises(OSError):
        SyntheticDesk(tmp_path)
    assert not (tmp_path / "desk.db").exists()
