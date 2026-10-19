--!nonstrict
-- Keep-alive policy for the Wall-in-One runtime: what a stopped service means
-- and when to try starting it again. Pure; the service runs the commands.
--
-- The packaged unit restarts itself after abnormal exits and exit 1
-- (Restart=on-abnormal, RestartForceExitStatus=1, RestartSec=5) and gives up
-- after five starts in 60 s (StartLimitBurst=5, StartLimitIntervalSec=60). It
-- deliberately stays down after a preflight failure or exit 78 (EX_CONFIG).
-- This module only acts when systemd itself has stopped trying, and paces
-- its own starts so they never approach that burst.

local M = {}

-- Seconds to wait before each restart attempt since the runtime was last
-- healthy: 5 s, 15 s, 60 s, then every 5 minutes. At most three starts can
-- fall inside any 60 s window.
M.DELAYS = { 5, 15, 60, 300 }
-- Configuration errors and start-limit-hit only change when something else
-- changes (the unit's preflight recompiles the configuration), so they are
-- retried on this cadence alone.
M.SLOW_SECONDS = 300
-- While the app holds an upgrade or migration lock: look again this often,
-- without counting it as a failed start.
M.LOCK_RECHECK_SECONDS = 5
-- systemd is starting, stopping, or about to restart the unit itself.
M.BUSY_RECHECK_SECONDS = 2
-- No user manager must be seen twice, more than the unit's RestartSec (5 s)
-- apart, before a direct start: a manager re-executing is not an absence.
M.NO_MANAGER_GAP_SECONDS = 5
M.NO_MANAGER_RECHECK_SECONDS = 6
-- The second sighting must follow the first within this window.
M.NO_MANAGER_WINDOW_SECONDS = 60
-- A failing `systemctl` with the manager socket present is rechecked every
-- BUSY_RECHECK_SECONDS this many times (about 30 s, outlasting a re-exec),
-- then only every SLOW_SECONDS. A successful `show` starts the count again.
M.TRANSIENT_FAST_ATTEMPTS = 15
-- A runtime that stays up this long resets the backoff.
M.HEALTHY_RESET_SECONDS = 120

M.UNIT = "wall-in-one.service"
M.SHOW = "systemctl --user show wall-in-one.service -p LoadState -p ActiveState -p SubState"
    .. " -p Result -p ExecMainStatus -p ExecStartPre -p FragmentPath"
M.START = "systemctl --user start wall-in-one.service"
M.RESET_FAILED = "systemctl --user reset-failed wall-in-one.service"

-- Seconds before the next attempt after `failures` failed starts.
function M.delay(failures)
    local index = math.max(1, math.min(#M.DELAYS, (tonumber(failures) or 0) + 1))
    return M.DELAYS[index]
end

-- `systemctl show` Key=Value lines. Exit statuses of both ExecStartPre
-- commands are collected: a preflight failure leaves ExecMainStatus at 0.
function M.parseUnit(text)
    local unit = { load = "", active = "", sub = "", result = "", mainStatus = 0, preStatus = {}, path = "" }
    for line in string.gmatch(tostring(text or ""), "[^\n]+") do
        local key, value = string.match(line, "^(%w+)=(.*)$")
        if key == "LoadState" then
            unit.load = value
        elseif key == "ActiveState" then
            unit.active = value
        elseif key == "SubState" then
            unit.sub = value
        elseif key == "Result" then
            unit.result = value
        elseif key == "FragmentPath" then
            unit.path = value
        elseif key == "ExecMainStatus" then
            unit.mainStatus = tonumber(value) or 0
        elseif key == "ExecStartPre" then
            for code in string.gmatch(value, "status=(%d+)") do
                table.insert(unit.preStatus, tonumber(code))
            end
        end
    end
    return unit
end

-- One of:
--   "not-installed"     no user unit; the service falls back to a direct start
--   "disabled"          the unit is masked
--   "unit-unavailable"  any other load state
--   "busy"              systemd is starting, stopping or restarting it
--   "start-limit"       systemd gave up after its start burst
--   "config-error"      exit 78 from the runtime or a preflight
--   "down"              stopped or failed for any other reason
function M.classify(unit)
    if unit.load == "not-found" then
        return "not-installed"
    elseif unit.load == "masked" then
        return "disabled"
    elseif unit.load ~= "loaded" then
        return "unit-unavailable"
    end
    local active = unit.active
    if active == "active" or active == "activating" or active == "deactivating" or active == "reloading"
        or unit.sub == "auto-restart" then
        return "busy"
    end
    if unit.result == "start-limit-hit" then
        return "start-limit"
    end
    if unit.mainStatus == 78 then
        return "config-error"
    end
    for _, code in ipairs(unit.preStatus) do
        if code == 78 then
            return "config-error"
        end
    end
    return "down"
end

local function absolute(value)
    return type(value) == "string" and string.sub(value, 1, 1) == "/"
end

-- The app's own exclusion locks, as wall_in_one.paths resolves them. All are
-- flock()ed and never unlinked:
--   1. the runtime singleton guard: held by a live runtime and by a
--      deployed upgrade, which takes it so no runtime can start under it;
--   2. the deployed-upgrade lock: held only during that upgrade;
--   3. the profile (legacy migration) lock: held by migrations, upgrades and
--      the unit's own startup preparation.
function M.lockPaths(getenv)
    local home = tostring(getenv("HOME") or "")
    local state = getenv("XDG_STATE_HOME")
    if not absolute(state) then
        state = home .. "/.local/state"
    end
    local runtime = getenv("XDG_RUNTIME_DIR")
    local runtimeDir = if absolute(runtime) then runtime else state .. "/wall-in-one"
    return {
        runtimeDir .. "/wall-in-one-runtime.sock.lock",
        state .. "/wall-in-one/.deployed-upgrade-v1.json.mutation.lock",
        state .. "/wall-in-one/.legacy-migration-v1.json.mutation.lock",
    }
end

-- Observes the locks without taking them, as the app's predecessor check
-- does: a trial flock could make the app's own non-blocking claim fail. Each
-- lock file's inode and mount point, the mount table (whose device numbers
-- match /proc/locks even on btrfs, unlike stat's), and the lock table.
M.PROBE_SCRIPT = table.concat({
    "for f in \"$@\"; do",
    "if [ -e \"$f\" ]; then printf 'F %s\\n' \"$(stat -Lc '%i %m' -- \"$f\" 2>/dev/null)\";",
    "else printf 'F -\\n'; fi; done;",
    "awk '{print \"M\", $3, $5}' /proc/self/mountinfo || echo X;",
    "awk '$2 != \"->\" {print \"L\", $6, $5}' /proc/locks || echo X",
}, " ")

function M.probeCommand(paths, quote)
    local parts = { "sh", "-c", quote(M.PROBE_SCRIPT), "wall-in-one-lock-probe" }
    for _, path in ipairs(paths) do
        table.insert(parts, quote(path))
    end
    return table.concat(parts, " ")
end

-- The index of a lock path some process holds, false when none is held, or
-- nil when the probe could not tell. A lock matches by inode and, when its
-- mount is found, by device; with no device it matches by inode alone, so an
-- uncertain answer errs towards "held" and never towards starting.
function M.heldLock(output, paths)
    local files, mounts, locks = {}, {}, {}
    for line in string.gmatch(tostring(output or ""), "[^\n]+") do
        if line == "X" then
            return nil
        end
        local kind, rest = string.match(line, "^(%u) ?(.*)$")
        if kind == "F" then
            table.insert(files, rest)
        elseif kind == "M" then
            local device, mount = string.match(rest, "^(%d+:%d+) (.+)$")
            if device ~= nil then
                -- A later, stacked mount at the same point is the visible one.
                mounts[mount] = device
            end
        elseif kind == "L" then
            local identity = string.match(rest, "^(%x+:%x+:%d+)")
            if identity ~= nil then
                table.insert(locks, identity)
            end
        end
    end
    if #files ~= #paths then
        return nil
    end
    for index, rest in ipairs(files) do
        if rest ~= "-" then
            local inode, mount = string.match(rest, "^(%d+) (.+)$")
            if inode == nil then
                return nil
            end
            local major, minor = string.match(mounts[mount] or "", "^(%d+):(%d+)$")
            for _, identity in ipairs(locks) do
                local lockMajor, lockMinor, lockInode = string.match(identity, "^(%x+):(%x+):(%d+)$")
                if lockInode == inode and (major == nil
                    or (tonumber(lockMajor, 16) == tonumber(major) and tonumber(lockMinor, 16) == tonumber(minor))) then
                    return index
                end
            end
        end
    end
    return false
end

return M
