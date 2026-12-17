# ABEL: coding agents started from this shell carry a marker (ABEL_AGENT=pid:<their own process id>), so that the
# windows they open go to the agents' workspace instead of the screen you work on.
# Load it from ~/.bashrc with one line:   source /path/to/ABEL/contrib/shell/abel-agents.sh
# The program runs through sh only so that the marker can name the program's own process id ($$ after exec).
claude() { command sh -c 'export ABEL_AGENT="pid:$$"; exec "$@"' sh claude "$@"; }
codex() { command sh -c 'export ABEL_AGENT="pid:$$"; exec "$@"' sh codex "$@"; }
agy() { command sh -c 'export ABEL_AGENT="pid:$$"; exec "$@"' sh agy "$@"; }
