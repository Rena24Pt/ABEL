"""Small runtime mounts for trusted hooks, protected shells and network pushes."""
from __future__ import annotations

import os
import pwd
import stat
from pathlib import Path

from abel_core.gitbox import Unsafe, regular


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
    if home.is_relative_to(parent) or parent in (Path("/tmp"), Path("/usr"), Path("/etc")):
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


def network(home, ssh, options, files, env, *, etc=Path("/etc")):
    options += ["--ro-bind", etc, "/etc"]
    resolver = etc / "resolv.conf"
    if resolver.is_symlink():
        try:
            target = resolver.resolve(strict=True)
            if not target.is_file():
                raise Unsafe("Check the resolver configuration file.")
            if not target.is_relative_to(etc):
                # Bind only the file named by the link. Never mount all of /run.
                dest = Path(os.path.normpath(os.path.join("/etc", os.readlink(resolver))))
                if not dest.is_relative_to("/run"):
                    raise Unsafe("Unsupported resolver link. Use a regular resolv.conf or a target under /run.")
                files.append((dest, regular(target)))
        except OSError as exc:
            raise Unsafe("Cannot read the target of /etc/resolv.conf. Check resolver setup.") from exc
    if not ssh:
        return

    # Root may be unmapped in the new user namespace. Validate the system
    # snippets on the outside, then present immutable copies with a mapped uid.
    snippets = etc / "ssh/ssh_config.d"
    if os.path.lexists(snippets):
        for path in (etc / "ssh", snippets, *sorted(snippets.glob("*.conf"))):
            info = path.lstat()
            if (info.st_uid not in (0, os.getuid()) or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode)):
                raise Unsafe(f"Check system SSH ownership and permissions on {path.name!r}.")
            if path.parent == snippets:
                files.append((Path("/etc/ssh/ssh_config.d") / path.name, regular(path)))
    if (home / ".ssh").is_dir():
        options += ["--ro-bind", home / ".ssh", home / ".ssh"]
    if sock := os.environ.get("SSH_AUTH_SOCK"):
        if not Path(sock).is_socket():
            raise Unsafe("SSH_AUTH_SOCK must name a live agent socket.")
        options += ["--ro-bind", sock, sock]
        env["SSH_AUTH_SOCK"] = sock
    env["GIT_SSH_COMMAND"] = "/usr/bin/ssh -o BatchMode=yes -o StrictHostKeyChecking=yes"
