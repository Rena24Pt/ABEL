"""One-time owner inspection for projects known before private agent Git."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

from abel_core import gitbox
from abel_core.audit import default_audit_path
from abel_core.desk_store import DeskError, DeskStore


def directory():
    return default_audit_path().parent / "git-review"


def inventory(store):
    root = directory()
    if store.path.parent != root.parent or (root / "previous").exists():
        return
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    folders = {row.folder for row in store.projects()}
    folders.update(row.repo or row.folder for row in store.terminals() if row.kind == "agent" or row.repo)
    pending = root / "previous.new"
    pending.write_text(json.dumps(sorted(folders)))
    pending.replace(root / "previous")


def receipt(at):
    info = at.common.stat()
    identity = f"{info.st_dev}:{info.st_ino}:{at.common}"
    return directory() / hashlib.sha256(os.fsencode(identity)).hexdigest()


def check(at):
    previous = directory() / "previous"
    if not previous.exists():
        if (previous.parent.parent / "desk.db").exists():
            raise gitbox.Unsafe("Start the new core once to inventory existing Git projects.")
        return
    if receipt(at).is_file():
        return
    folders = json.loads(gitbox.regular(previous, 8 << 20))
    if any(Path(folder).is_relative_to(at.common.parent) or at.common.parent.is_relative_to(folder) for folder in folders):
        raise gitbox.Unsafe("End older agents and review this repository with abel git-review FOLDER first.")


def report(at):
    # No setting values, script bodies or raw terminal control characters.
    config = gitbox.regular(at.common / "config")
    keys = sorted({key for key, _ in gitbox.fields(config)})
    hooks = at.common / "hooks"
    if hooks.is_symlink():
        raise gitbox.Unsafe("Check the linked hooks directory manually.")
    names = sorted(p.name for p in hooks.iterdir() if not p.name.endswith(".sample")) if hooks.is_dir() else []
    attrs = at.common / "info/attributes"
    stamps = [(p.lstat().st_ino, p.lstat().st_ctime_ns) for p in (attrs, *(hooks / n for n in names)) if os.path.lexists(p)]
    shown = {"repository": str(at.common.parent), "settings (values hidden)": keys,
             "hooks": names, "info/attributes": "present" if os.path.lexists(attrs) else "absent"}
    return shown, hashlib.sha256(config).digest(), stamps, receipt(at)


def review(folder):
    try:
        at = gitbox.layout(Path(folder))
        if not at:
            raise gitbox.Unsafe("No working checkout here.")
        shown = report(at)
        print(json.dumps(shown[0], indent=2, ensure_ascii=True))
        print("Inspect these files as text. ABEL will neither repair them nor enable local programs.")
        if input("All old agents stopped and metadata reviewed? Type yes to continue. ") != "yes":
            return 1
        db = directory().parent / "desk.db"
        if db.exists() and any(row.kind == "agent" and row.ended is None and
                               Path(row.repo or row.folder).is_relative_to(at.common.parent) for row in DeskStore(db).terminals()):
            print("An agent is still listed as running. End it and refresh the desk first.")
            return 1
        if at != gitbox.layout(Path(folder)) or report(at) != shown:
            raise gitbox.Unsafe("The repository changed. Review it again.")
        directory().mkdir(mode=0o700, parents=True, exist_ok=True)
        receipt(at).touch(mode=0o600)
        return 0
    except (OSError, EOFError, ValueError, DeskError, subprocess.SubprocessError):
        print("Git review incomplete. Check the checkout, metadata and state directory.")
        return 1
