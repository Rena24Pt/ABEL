"""Every store's database is private, also one that was made loose before."""

import os
import stat

import pytest

from abel_core.chats import Chats
from abel_core.courses import Courses
from abel_core.desk_store import DeskStore
from abel_core.memory import Memory


@pytest.mark.parametrize("make", [Chats, Memory, DeskStore, Courses])
def test_a_loose_database_is_made_private_when_opened(tmp_path, make) -> None:
    path = tmp_path / "state" / "a.db"
    path.parent.mkdir(mode=0o700)
    path.touch(mode=0o644)
    os.chmod(path, 0o644)
    store = make(path)
    if isinstance(store, DeskStore):
        store.terminals()
    else:
        store._open().close()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_the_courses_file_is_brought_up_to_date_once(tmp_path, monkeypatch) -> None:
    store = Courses(tmp_path / "courses.db")
    ran = []
    real = Courses._upgrade
    monkeypatch.setattr(Courses, "_upgrade", lambda self, db: (ran.append(1), real(self, db)))
    for _ in range(3):
        store._open().close()
    assert len(ran) == 1


def test_a_courses_file_deleted_while_running_is_made_again(tmp_path) -> None:
    store = Courses(tmp_path / "courses.db")
    store._open().close()
    (tmp_path / "courses.db").unlink()
    db = store._open()
    try:
        assert db.execute("SELECT count(*) FROM courses").fetchone() == (0,)
    finally:
        db.close()
