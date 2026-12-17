-- Tests of abel-agents.lua's pure part, without Hyprland: `lua contrib/hypr/test-abel-agents.lua` from the repository.
local M = dofile("contrib/hypr/abel-agents.lua")

local function reader(files)
    return function(path) return files[path] end
end
local function stat(pid, parent) return pid .. " (a (b) c) S " .. parent .. " 1 1 0" end

-- A window whose own process hides its environment: its parent's decides.
local files = { ["/proc/50/stat"] = stat(50, 40), ["/proc/40/environ"] = "HOME=/h\0ABEL_AGENT=t3\0PATH=/bin\0" }
assert(M.marker_of(50, reader(files)) == "t3")
-- The first environment that can be read decides: one without the marker is not caught by a parent that has it.
files["/proc/50/environ"] = "HOME=/h\0"
assert(M.marker_of(50, reader(files)) == nil)
-- No marker anywhere; a marker that is not one; a loop; init; a missing process.
assert(M.marker_of(40, reader({ ["/proc/40/environ"] = "HOME=/h\0" })) == nil)
for _, bad in ipairs({ "../x", "t0", "pid:0", "pid:1", "pid:" .. string.rep("9", 11), "T3", "t3 ", "" }) do
    assert(M.marker_of(40, reader({ ["/proc/40/environ"] = "ABEL_AGENT=" .. bad .. "\0" })) == nil, bad)
end
assert(M.marker_of(7, reader({ ["/proc/7/stat"] = stat(7, 8), ["/proc/8/stat"] = stat(8, 7) })) == nil)
assert(M.marker_of(1, reader({ ["/proc/1/environ"] = "ABEL_AGENT=t3\0" })) == nil)
assert(M.marker_of(99, reader({})) == nil)
assert(M.marker_of(nil, reader({})) == nil)

-- A marker counts only while its agent lives.
local alive = reader({ ["/run/abel/agents"] = "t3\nt12\n", ["/proc/77/stat"] = stat(77, 1) })
assert(M.catches("t3", alive, "/run/abel/agents") and M.catches("t12", alive, "/run/abel/agents"))
assert(not M.catches("t1", alive, "/run/abel/agents"), "a prefix is not a match")
assert(not M.catches("t3", alive, nil) and not M.catches("t3", reader({}), "/run/abel/agents"))
assert(M.catches("pid:77", alive, nil) and not M.catches("pid:78", alive, nil))
assert(not M.catches("../x", alive, "/run/abel/agents"))

-- One agent, one colour, one of six.
assert(M.colour("t3") == M.colour("t3") and M.colour("t3") >= 1 and M.colour("t3") <= 6)
assert(M.colour("pid:4242") >= 1 and M.colour("pid:4242") <= #M.COLOURS)
print("ok")
