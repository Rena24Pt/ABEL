# Protected launches require a running ABEL core and a separate CLI login.
claude() { command abel agent claude "$@"; }
codex() { command abel agent codex "$@"; }
agy() { command abel agent agy "$@"; }
