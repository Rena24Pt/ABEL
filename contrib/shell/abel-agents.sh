# ABEL: coding agents started from this shell open their windows on the agents' screen, never on the one you work on,
# and carry a marker (ABEL_AGENT=pid:<their own process id>) so that ABEL knows whose a window there is.
# Load it from ~/.bashrc with one line:   source /path/to/ABEL/contrib/shell/abel-agents.sh
# The program runs through sh only so that the marker can name the program's own process id ($$ after exec).
# Without ABEL running, `abel screen` prints nothing and the agent starts as it always did.
claude() { command sh -c 'export ABEL_AGENT="pid:$$"; eval "$(abel screen 2>/dev/null)"; exec "$@"' sh claude "$@"; }
codex() { command sh -c 'export ABEL_AGENT="pid:$$"; eval "$(abel screen 2>/dev/null)"; exec "$@"' sh codex "$@"; }
agy() { command sh -c 'export ABEL_AGENT="pid:$$"; eval "$(abel screen 2>/dev/null)"; exec "$@"' sh agy "$@"; }
