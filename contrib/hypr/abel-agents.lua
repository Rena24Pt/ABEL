-- ABEL: windows that coding agents open go to a workspace of their own (special:abel-agents), never to the screen
-- you work on, and never with the keyboard. Super+` slides that workspace over the screen and away again.
--
-- Load it from ~/.config/hypr/hyprland.lua with one line:   dofile("/path/to/ABEL/contrib/hypr/abel-agents.lua")
-- Undo: delete that line, then `hyprctl reload`.
--
-- An agent carries ABEL_AGENT in its environment (t<N>: started by ABEL in terminal t<N>; pid:<N>: started through
-- contrib/shell, <N> its own process id), and every program it starts inherits it. Before a window is placed, this
-- reads /proc for the window's process; when that process hides its environment, its parents are read instead. The
-- first environment that can be read decides: a program that cleared the marker opens where you are.
-- A marker counts only while its agent lives: t<N> while ABEL lists it as running, pid:<N> while that process exists.

local M = {}

local WORKSPACE = "abel-agents"
M.COLOURS = { "6fd3ff", "c79bff", "9be27a", "7fdbca", "f7a8d8", "a0b4ff" } -- never amber or red: amber means "you are needed"

function M.valid(value)
    if type(value) ~= "string" then
        return false
    end
    if value:match("^t[1-9]%d*$") then
        return #value <= 10
    end
    if value:match("^pid:[1-9]%d*$") then
        return #value <= 14 and value ~= "pid:1"
    end
    return false
end

local function marker_in(environ)
    for entry in environ:gmatch("[^%z]+") do
        local value = entry:match("^ABEL_AGENT=(.*)$")
        if value then
            return M.valid(value) and value or nil
        end
    end
    return nil
end

-- The agent marker of a window's process: `read(path)` gives a file's text, or nil when it cannot be read.
function M.marker_of(pid, read)
    local seen = {}
    for _ = 1, 32 do
        if type(pid) ~= "number" or pid <= 1 or seen[pid] then
            return nil
        end
        seen[pid] = true
        local environ = read("/proc/" .. pid .. "/environ")
        if environ then
            return marker_in(environ) -- the first environment that can be read decides
        end
        local stat = read("/proc/" .. pid .. "/stat")
        local parent = stat and stat:match(".*%)%s+%S+%s+(%d+)") -- after the last ')': the state, then the parent
        pid = parent and tonumber(parent)
    end
    return nil
end

-- Whether a marker's agent still lives. `agents`: the path of ABEL's list of running agents.
function M.catches(marker, read, agents)
    if not M.valid(marker) then
        return false
    end
    local pid = marker:match("^pid:(%d+)$")
    if pid then
        return read("/proc/" .. pid .. "/stat") ~= nil
    end
    local listed = agents and read(agents)
    if not listed then
        return false
    end
    for line in listed:gmatch("[^\n]+") do
        if line == marker then
            return true
        end
    end
    return false
end

-- One of six colours, the same for every window of one agent.
function M.colour(marker)
    local sum = 0
    for n = 1, #marker do
        sum = sum + marker:byte(n)
    end
    return sum % #M.COLOURS + 1
end

local function read(path)
    local file = io.open(path, "rb")
    if not file then
        return nil
    end
    local text = file:read("a")
    file:close()
    return text
end

if hl then
    local runtime = os.getenv("XDG_RUNTIME_DIR")
    local agents = runtime and (runtime .. "/abel/agents")
    hl.on("window.open_early", function(w)
        pcall(function() -- whatever goes wrong here, the window opens as it would without ABEL
            local marker = M.marker_of(w.pid, read)
            if marker and M.catches(marker, read, agents) then
                local window = "address:" .. w.address
                hl.dispatch(hl.dsp.window.tag({ window = window, tag = "+abel-agent" }))
                hl.dispatch(hl.dsp.window.tag({ window = window, tag = "+abel-agent-" .. M.colour(marker) }))
            end
        end)
    end)
    hl.window_rule({
        name = "abel-agents",
        match = { tag = "abel-agent" },
        workspace = "special:" .. WORKSPACE .. " silent",
        no_initial_focus = true,
        suppress_event = "activate activatefocus",
    })
    for n, colour in ipairs(M.COLOURS) do
        hl.window_rule({ name = "abel-agent-" .. n, match = { tag = "abel-agent-" .. n }, border_color = "rgb(" .. colour .. ")" })
    end
    hl.bind("SUPER + grave", hl.dsp.workspace.toggle_special(WORKSPACE))
end

return M
