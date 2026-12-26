"""Read a narrow synthetic Git layout. Never create a Manual checkout or publish.

The trusted test setup supplies a bare repository per private generation. A linked
worktree of a bare repository deliberately fails gitbox.layout's Manual contract.
Only the collector knows this layout. A fake editor never receives a Git mount.
"""

from __future__ import annotations

import json
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path

from abel_core import git_index, git_state, gitbox
from abel_core.desk_store import DeskError
from abel_core.run_state import digest, require
from abel_core.run_storage import MAX_ENTRIES, MAX_FILE, allowed, entries, opaque, pin, read, sha

MAX_TREE = 16 << 20
_COMPONENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
_RESERVED = {"agents.md", "claude.md", "gemini.md", "instructions.md", "agents.override.md",
             "pyproject.toml", "conftest.py", "sitecustomize.py", "usercustomize.py",
             "setup.py", "setup.cfg", "pytest.ini", "tox.ini", "package.json", "makefile",
             "config", "config.json", "settings.json", "config.toml", "hooks.json", "dockerfile"}
_ARCHIVES = (".zip", ".tar", ".gz", ".xz", ".rar", ".7z", ".bz2", ".tgz", ".bundle", ".zst")


def safe_name(name):
    require(type(name) is str and len(name) <= 240, "unsupported_path")
    parts = name.split("/")
    require(len(parts) <= 8
            and all(_COMPONENT.fullmatch(p) and p.lower() not in _RESERVED for p in parts)
            and not name.lower().endswith(_ARCHIVES), "unsupported_path")
    return name


def plain(data):
    require(not data.startswith((b"PK\x03\x04", b"PK\x05\x06", b"\x1f\x8b", b"# v2 git bundle",
                                 b"# v3 git bundle")) and data[257:262] != b"ustar", "archive")
    try:
        text = data.decode()
    except UnicodeError:
        return False
    return all(c.isprintable() or c in "\t\r\n" for c in text)


def _small(path):
    return read(path, 4096)[0].decode().removesuffix("\n")


def _layout(root):
    # A pointer alone is insufficient. Verify the whole association again under lock.
    private = root / "private"
    pointer = _small(private / "current")
    name = json.loads(pointer)
    require(isinstance(name, str) and re.fullmatch("generation-[a-f0-9]{32}", name)
            and git_state.active(private) == private / name, "quarantine")
    common = private / name / "repository.git"
    top = root / "worktrees" / "candidate"
    return gitbox.Layout(top, common, common / "worktrees" / top.name)


def _oid(path):
    value = _small(path)
    require(gitbox.OID.fullmatch(value), "invalid_ref")
    return value


def _pins(root, at, base, *, checked_config=None):
    ref = "refs/heads/fixture-" + root.name
    require(at == _layout(root) and _small(at.own / "commondir") == "../.."
            and _small(at.own / "gitdir") == str(at.top / ".git")
            and _small(at.top / ".git") == "gitdir: " + str(at.own), "quarantine")
    common = at.common
    for folder, paths in (
        (common, ("packed-refs", "shallow", "commondir", "objects/info/alternates",
                  "info/attributes", "config.worktree", "refs/replace", "info/grafts")),
        (at.own, ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply",
                  "rebase-merge", "sequencer", "config.worktree")),
    ):
        require(not any(git_state.exists(folder / path) for path in paths), "unsupported_git")
    busy = False
    for path in (common / ref, common / "refs/heads/main", at.own / "index", at.own / "HEAD",
                 common / "packed-refs", common / "config"):
        try:
            info = Path(str(path) + ".lock").lstat()
        except FileNotFoundError:
            continue
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
                and not info.st_mode & 0o7022, "unsafe_lock")
        busy = True
    require(not busy, "git_busy")
    target = _oid(common / "refs/heads/main")
    require(target == base, "base_moved")
    head = _small(at.own / "HEAD")
    tip = _oid(common / ref)
    # No authority to create or import a commit. Even an otherwise valid
    # different private tip needs a new, independently checked binding.
    require(head == "ref: " + ref and tip == base, "stale_candidate")
    config = read(common / "config", 65536)[0]
    if checked_config is None:
        gitbox.config(config, writing=True, bare=True)
        settings = list(gitbox.fields(config))
        require(("core.bare", "true") in settings and all((key, value) in (
            ("core.repositoryformatversion", "0"), ("core.filemode", "true"), ("core.bare", "true"),
            ("core.logallrefupdates", "true")) for key, value in settings), "unsupported_git")
    else:
        require(sha(config) == checked_config, "unsupported_git")
    return dict(repository=pin(common), worktree=pin(at.top), own=pin(at.own),
                private=pin(root / "private"), generation=pin(common.parent),
                objects=pin(common / "objects"), lock=list(read(at.own / "commondir")[1]),
                base=base, head=head, actual=tip, private_tip=tip, ref=ref, config=sha(config))


def confirm(at, pins):
    """Local final check. The already parsed config must be byte-identical."""
    require(_pins(at.top.parent.parent, at, pins["base"], checked_config=pins["config"]) == pins,
            "quarantine")


@contextmanager
def lease(lab, checkout, base, expected=None):
    """The writer calls confirm before committing, never during lock release."""
    root = lab / "fixtures" / opaque(checkout)
    try:
        at = _layout(root)
        read(at.own / "commondir", 64)
        with git_state.exclusive(at):
            initial = _pins(root, at, base, checked_config=expected["config"] if expected else None)
            require(expected is None or initial == expected, "quarantine")
            yield at, initial
    except gitbox.Unsafe as exc:
        code = "git_busy" if "Another agent" in str(exc) else "unsupported_git"
        raise DeskError(code, "The private Git fixture is unavailable.") from None
    except (OSError, ValueError, RecursionError):
        raise DeskError("quarantine", "Preserve the private checkout and all generations.") from None


@contextmanager
def locked(*args):
    with lease(*args) as checkout:
        yield checkout
        confirm(*checkout)


def _work(top):
    files = {}

    def visit(path, depth):
        require(depth <= 8, "too_many")
        for name, info in entries(path).items():
            if path == top and name == ".git":
                continue
            rel = str((path / name).relative_to(top))
            require(len(rel) <= 240 and rel.isprintable() and name.lower() not in
                    (".git", ".gitattributes", ".gitmodules"), "unsupported_path")
            require(info.st_uid == os.getuid(), "unsafe_path")
            require(not info.st_mode & 0o7022 and info.st_mode & stat.S_IRUSR, "unsafe_mode")
            require(len(files) < MAX_ENTRIES, "too_many")
            files[rel] = info
            if stat.S_ISDIR(info.st_mode):
                visit(path / name, depth + 1)
            else:
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unsafe_file")
                require(name != ".gitignore" or path == top, "unsupported_git")

    visit(top, 0)
    return {path: st for path, st in files.items() if not stat.S_ISDIR(st.st_mode)}


def _stamp(work, index):
    return digest([index, {name: (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns,
                                 st.st_ctime_ns) for name, st in work.items()}])


def confirm_tree(at, pins, revision, stamp):
    """Recheck the complete inventory without invoking Git inside the desk writer."""
    index, identity = read(at.own / "index", 1 << 20)
    require(sha(index) == revision["index"] and _stamp(_work(at.top), identity) == stamp, "changed")
    confirm(at, pins)


def _records(data, stage):
    result = {}
    require(not data or data.endswith(b"\0"), "incomplete")
    for raw in data.split(b"\0")[:-1]:
        fields, path = raw.decode().split("\t", 1)
        mode, other, last = fields.split()
        oid = other if stage else last
        require((last == "0" if stage else other == "blob") and gitbox.OID.fullmatch(oid)
                and mode in ("100644", "100755") and path not in result
                and all(part not in ("", ".", "..", ".git", ".gitattributes", ".gitmodules")
                        for part in path.split("/")) and path.isprintable()
                and len(path) <= 240 and len(result) < MAX_ENTRIES, "unsupported_git")
        result[path] = (mode, oid)
    return result


def _blobs(git, ids):
    if not ids:
        return {}
    # Batch over stdin. Neither paths nor blob contents enter command arguments.
    raw = git("cat-file", "--batch", data="".join(k + "\n" for k in sorted(ids)).encode(),
              limit=MAX_TREE + 65536)
    result = {}
    pos = 0
    for key in sorted(ids):
        end = raw.index(b"\n", pos)
        oid, kind, size = raw[pos:end].decode().split()
        pos = end + 1
        require(oid == key and kind == "blob" and 0 <= int(size) <= MAX_FILE, "bad_object")
        body = raw[pos:pos + int(size)]
        pos += int(size)
        require(raw[pos:pos+1] == b"\n", "incomplete")
        pos += 1
        result[key] = body
    require(pos == len(raw), "incomplete")
    return result


def _changes(before, after):
    """Only unambiguous exact matches are renames. Retain both full maps."""
    removed = sorted(before.keys() - after.keys())
    added = sorted(after.keys() - before.keys())
    moves = {}
    for old in removed:
        key = before[old]["sha"]
        matches = [name for name in added if after[name]["sha"] == key]
        if len(matches) == 1 and sum(before[name]["sha"] == key for name in removed) == 1:
            moves[old] = matches[0]
    return dict(renamed=moves, deleted=sorted(set(removed) - moves.keys()),
                added=sorted(set(added) - set(moves.values())),
                modified=sorted(k for k in before.keys() & after.keys() if before[k] != after[k]))


def collect(at, pins, selection, policy):
    """Build a bounded base, index and working tree. Never ask Files for a diff."""
    require(0 < len(selection) <= MAX_ENTRIES, "bad_selection")
    selected = {safe_name(name) for name in selection}
    require(len(selected) == len(selection), "collision")
    work = _work(at.top)
    index, stamp = read(at.own / "index", 1 << 20)
    git_index._entries(index)  # Reject conflicts, sparse, assume-unchanged and intent-to-add.
    options = ["--dir", "/repo/refs", "--dir", "/work", "--ro-bind", at.common / "objects",
               "/repo/objects", "--chdir", "/work"]
    files = [("/repo/HEAD", (pins["actual"] + "\n").encode()), ("/repo/index", index)]
    if ".gitignore" in work:
        allowed(policy, at.top / ".gitignore")
        files.append(("/work/.gitignore", read(at.top / ".gitignore", 65536)[0]))
    require(not git_state.exists(at.common / "info/exclude")
            or not any(line.strip() and not line.startswith(b"#")
                       for line in read(at.common / "info/exclude", 65536)[0].splitlines()), "unsupported_git")

    def git(*args, data=b"", limit=1 << 20):
        code, result = gitbox.execute(options, [gitbox.GIT, "--git-dir=/repo", "--work-tree=/work", *args],
                                      files=files, data=data, limit=limit)
        require(code == 0 or (args[0] == "check-ignore" and code == 1), "unsupported_git")
        return result

    base = _records(git("ls-tree", "-rz", pins["base"]), False)
    staged = _records(git("ls-files", "--stage", "-z"), True)
    paths = sorted(set(base) | set(staged) | set(work))
    require(len(paths) <= MAX_ENTRIES and selected <= set(paths), "incomplete")
    require(len({name.casefold() for name in paths}) == len(paths), "collision")
    new = set(work) - set(staged)
    ignored = set()
    if new:
        raw = git("check-ignore", "--no-index", "-z", "--stdin",
                  data=b"".join(k.encode() + b"\0" for k in sorted(new)))
        ignored = set(raw.decode().split("\0")) - {""}
        require(not ignored & selected, "ignored")
    for path in paths:
        if path in selected or path in staged or path in base:
            allowed(policy, at.top / path)
        if path not in selected:
            require(base.get(path) == staged.get(path), "out_of_scope")

    objects = _blobs(git, {oid for layer in (base, staged) for _, oid in layer.values()})
    payload = bytearray()
    locations = {}

    def entry(mode, data):
        key = sha(data)
        if key not in locations:
            require(len(payload) + len(data) <= MAX_TREE, "too_large")
            locations[key] = len(payload), plain(data)
            payload.extend(data)
        offset, text = locations[key]
        return dict(mode=mode, sha=key, size=len(data), offset=offset, text=text)

    layers = {"base": {}, "index": {}, "work": {}}
    for name in paths:
        if name not in selected and name not in staged:
            continue
        current = None
        if name in work:
            data, stamp_file = read(at.top / name)
            mode = "100755" if stamp_file[3] & stat.S_IXUSR else "100644"
            current = (mode, data)
        if name not in selected:
            mode, oid = staged[name]
            require(current == (mode, objects[oid]), "out_of_scope")
            continue
        for label, source in (("base", base), ("index", staged)):
            if name in source:
                mode, oid = source[name]
                layers[label][name] = entry(mode, objects[oid])
        if current:
            layers["work"][name] = entry(*current)

    omitted = {name: "ignored" if name in ignored else "unselected" for name in paths if name not in selected}
    revision = dict(pins=pins, index=sha(index), layers=layers, omitted=omitted,
                    staged=_changes(layers["base"], layers["index"]),
                    unstaged=_changes(layers["index"], layers["work"]),
                    tree=digest(layers["work"]), selection=sorted(selected))
    confirm(at, pins)
    return bytes(payload), revision, _stamp(work, stamp)
