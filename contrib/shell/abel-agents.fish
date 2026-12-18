# Protected launches require a running ABEL core and a separate CLI login.
function claude --wraps claude
    command abel agent claude $argv
end
function codex --wraps codex
    command abel agent codex $argv
end
function agy --wraps agy
    command abel agent agy $argv
end
