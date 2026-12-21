"""Small runtime mounts for trusted hooks, protected shells and network pushes."""
from __future__ import annotations

import os
import pwd
import stat
from pathlib import Path

from abel_core.gitbox import Unsafe, regular
from abel_core.git_trust import dedicated_parent


def account(home):
    # getpwuid is used by ssh even when HOME is set. No other accounts are needed.
    if ":" in str(home) or not str(home).isprintable():
        raise Unsafe("Cannot represent this home directory in the protected account database.")
    uid, gid = os.getuid(), os.getgid()
    name = pwd.getpwuid(uid).pw_name
    return f"{name}:x:{uid}:{gid}:Git:{home}:/bin/sh\n".encode()


# Git sees only the configured events. Forward the original argv and stdin and
# preserve diagnostics. A failed process substitution can leave Bash's status
# zero, so reject common runtime errors on the veto-capable hooks as well.
_GATE = rb'''#!/usr/bin/python -I
import re, subprocess, sys
hook = HOOK_PATH
fault = re.compile(rb"command not found|no such file or directory|permission denied|cannot execute|bad interpreter|traceback \(most recent call last\)|: not found\b", re.I)
with subprocess.Popen([hook, *sys.argv[1:]], stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
    broken = False
    for line in child.stdout:
        sys.stderr.buffer.write(line)
        broken |= bool(fault.search(line))
    result = child.wait()
    if broken:
        print("Global hook reported a runtime failure. Check the scanner and its dependencies.", file=sys.stderr)
    sys.exit(1 if broken or result else 0)
'''


def hooks(settings, home, options, files):
    directory = settings.hooks
    if directory == Path("/dev/null"):
        return directory
    options += ["--proc", "/proc"]
    parent = directory.parent
    if not dedicated_parent(directory, home):
        options += ["--ro-bind", directory, directory]
        for helper in settings.helpers:
            options += ["--ro-bind", helper, helper]
    else:
        # A dedicated scanner parent can include private pattern data.
        options += ["--ro-bind", parent, parent]
    gate = Path("/opt/abel/owner-hooks")
    for event in settings.events:
        script = _GATE.replace(b"HOOK_PATH", ascii(str(directory / event)).encode())
        files.append((gate / event, script, 0o555))
    return gate


def _checked(path, kind, *, resolved_uid=None):
    info = path.lstat()
    if (not kind(info.st_mode) or info.st_uid not in (0, os.getuid(), resolved_uid)
            or not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o022):
        raise Unsafe(f"Check system configuration ownership, type and permissions on {str(path)!r}.")
    return info.st_dev, info.st_ino, info.st_ctime_ns


def _snapshot(path, *, resolved_uid=None):
    stamp = _checked(path, stat.S_ISREG, resolved_uid=resolved_uid)
    data = regular(path)
    if _checked(path, stat.S_ISREG, resolved_uid=resolved_uid) != stamp:
        raise Unsafe("System configuration changed while reading it. Retry the push.")
    return data


def _system_file(root, destination):
    # Pin the OS account once for the generated file and its immediate
    # directory only. A missing account grants no additional ownership.
    resolved_uid = None
    if destination in (Path("/run/systemd/resolve/stub-resolv.conf"), Path("/run/systemd/resolve/resolv.conf")):
        try:
            resolved_uid = pwd.getpwnam("systemd-resolve").pw_uid
        except (KeyError, OSError):
            pass

    # Only the named link may redirect a lookup. Check the real directories
    # from the system root down, including packaged and runtime parents.
    source = root / destination.relative_to("/")
    path = root
    for part in destination.parts[1:-1]:
        path /= part
        _checked(path, stat.S_ISDIR, resolved_uid=resolved_uid if path == source.parent else None)
    return _snapshot(source, resolved_uid=resolved_uid)


def _link(path, origin):
    stamp = _checked(path, stat.S_ISLNK)
    raw = os.readlink(path)
    dest = Path(os.path.normpath(origin.parent / raw))
    if (raw not in (str(dest), os.path.relpath(dest, origin.parent))
            or _checked(path, stat.S_ISLNK) != stamp):
        raise Unsafe(f"Ambiguous system configuration link at {str(origin)!r}.")
    return dest


def _resolver(etc, options, files):
    origin = Path("/etc/resolv.conf")
    resolver = etc / origin.name
    if not resolver.is_symlink():
        files.append((origin, _snapshot(resolver)))
        return
    dest = _link(resolver, origin)
    if dest.is_relative_to("/var/run"):
        # The sandbox has a private /var. Recreate just this system alias.
        _checked(etc.parent / "var", stat.S_ISDIR)
        if _link(etc.parent / "var/run", Path("/var/run")) != Path("/run"):
            raise Unsafe("The resolver needs a trusted /var/run link to /run.")
        options += ["--symlink", "/run", "/var/run"]
        dest = Path("/run") / dest.relative_to("/var/run")
    if not dest.is_relative_to("/run") and not dest.is_relative_to("/etc"):
        raise Unsafe("Unsupported resolver link. Use a regular resolv.conf or a target under /run or /etc.")
    files.append((dest, _system_file(etc.parent, dest)))


def _ssh_config(etc, files):
    # OpenSSH may see the packaged owner as unmapped in a user namespace.
    # Snapshot the main config and snippets with a mapped uid.
    ssh = etc / "ssh"
    if not os.path.lexists(ssh):
        return
    _checked(ssh, stat.S_ISDIR)
    if os.path.lexists(ssh / "ssh_config"):
        files.append((Path("/etc/ssh/ssh_config"), _snapshot(ssh / "ssh_config")))
    directory = Path("/etc/ssh/ssh_config.d")
    snippets = ssh / directory.name
    if not os.path.lexists(snippets):
        return
    stamp = _checked(snippets, stat.S_ISDIR)
    contents = {}
    for path in sorted(snippets.iterdir()):
        if path.is_symlink():
            dest = _link(path, directory / path.name)
            if (path.name != "20-systemd-ssh-proxy.conf"
                    or dest != Path("/usr/lib/systemd/ssh_config.d") / path.name):
                raise Unsafe(f"Unsupported system SSH include link {path.name!r}. Check the packaged configuration.")
            contents[path.name] = _system_file(etc.parent, dest)
        else:
            contents[path.name] = _snapshot(path)
    if _checked(snippets, stat.S_ISDIR) != stamp:
        raise Unsafe("System SSH includes changed during setup. Retry the push.")
    files.append((directory, contents))


def network(home, ssh, options, files, env, *, etc=Path("/etc")):
    options += ["--ro-bind", etc, "/etc"]
    try:
        _checked(etc, stat.S_ISDIR)
        _resolver(etc, options, files)
        if not ssh:
            return
        _ssh_config(etc, files)
    except OSError as exc:
        raise Unsafe("Cannot verify system resolver or SSH files. Check links and permissions.") from exc
    if (home / ".ssh").is_dir():
        options += ["--ro-bind", home / ".ssh", home / ".ssh"]
    if sock := os.environ.get("SSH_AUTH_SOCK"):
        if not Path(sock).is_socket():
            raise Unsafe("SSH_AUTH_SOCK must name a live agent socket.")
        options += ["--ro-bind", sock, sock]
        env["SSH_AUTH_SOCK"] = sock
    env["GIT_SSH_COMMAND"] = "/usr/bin/ssh -o BatchMode=yes -o StrictHostKeyChecking=yes"
