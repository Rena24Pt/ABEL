# ABEL: coding agents started from this shell carry a marker (ABEL_AGENT=pid:<their own process id>), so that the
# windows they open go to the agents' workspace instead of the screen you work on.
# Load it from ~/.config/fish/config.fish with one line:   source /path/to/ABEL/contrib/shell/abel-agents.fish
# The program runs through sh only so that the marker can name the program's own process id ($$ after exec).
function claude --wraps claude
    command sh -c 'export ABEL_AGENT="pid:$$"; exec "$@"' sh claude $argv
end
function codex --wraps codex
    command sh -c 'export ABEL_AGENT="pid:$$"; exec "$@"' sh codex $argv
end
function agy --wraps agy
    command sh -c 'export ABEL_AGENT="pid:$$"; exec "$@"' sh agy $argv
end
