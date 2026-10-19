--!nonstrict
-- Which kind of Wall-in-One is installed: the Nix package, or a system
-- package (the Arch package, or any other native one). Pure and read-only:
-- it only asks whether known files exist.
--
-- This module cannot resolve symlinks (it only asks whether files exist), so
-- the location decides. `/usr/local/bin` is deliberately not a system
-- location: distribution packages never install there, so a file in it is a
-- hand-made link or a source install, and counting it caused false conflicts.
-- Every Nix profile entry is one kind, so two profile links to the same store
-- path are one install by construction. Having both kinds is a conflict: the
-- user must keep one.

local M = {}

-- `{HOME}` and `{USER}` are filled from the environment; an entry whose
-- variable is unset is skipped.
M.NIX = {
    "{HOME}/.nix-profile/bin/wall-in-one",
    "{HOME}/.local/state/nix/profile/bin/wall-in-one",
    "/etc/profiles/per-user/{USER}/bin/wall-in-one",
    "/run/current-system/sw/bin/wall-in-one",
    "/nix/var/nix/profiles/default/bin/wall-in-one",
}
M.SYSTEM = {
    "/usr/bin/wall-in-one",
}

-- Looking again is a handful of file checks, but still not worth doing on
-- every poll. A conflict is rechecked sooner so removing one install is
-- noticed.
M.RECHECK_SECONDS = 180
M.CONFLICT_RECHECK_SECONDS = 60

local function fill(template, getenv)
    local ok = true
    local path = string.gsub(template, "{(%u+)}", function(name)
        local value = tostring(getenv(name) or "")
        if value == "" or string.find(value, "/", 1, true) ~= nil and name == "USER" then
            ok = false
        end
        return value
    end)
    return if ok then path else nil
end

local function firstExisting(templates, getenv, exists)
    for _, template in ipairs(templates) do
        local path = fill(template, getenv)
        if path ~= nil and exists(path) then
            return path
        end
    end
    return nil
end

-- { kind = "nix" | "system" | "unknown", conflict, nix, system }. `unknown`
-- means no known location holds it (a PATH-only install, say) or both do.
function M.detect(rawGetenv, exists)
    -- A session without USER (some service managers) still has LOGNAME.
    local function getenv(name)
        local value = rawGetenv(name)
        if name == "USER" and (value == nil or value == "") then
            return rawGetenv("LOGNAME")
        end
        return value
    end
    local nix = firstExisting(M.NIX, getenv, exists)
    local system = firstExisting(M.SYSTEM, getenv, exists)
    local kind = if nix ~= nil and system == nil then "nix"
        elseif system ~= nil and nix == nil then "system"
        else "unknown"
    return { kind = kind, conflict = nix ~= nil and system ~= nil, nix = nix, system = system }
end

-- The kind of an executable the user chose explicitly. No conflict check is
-- made for it.
function M.classifyPath(path)
    local text = tostring(path or "")
    for _, prefix in ipairs({ "/nix/store/", "/run/current-system/", "/etc/profiles/", "/nix/var/nix/" }) do
        if string.sub(text, 1, #prefix) == prefix then
            return "nix"
        end
    end
    if string.find(text, "/.nix-profile/", 1, true) ~= nil or string.find(text, "/nix/profile/", 1, true) ~= nil then
        return "nix"
    end
    if string.sub(text, 1, #"/usr/local/") == "/usr/local/" then
        return "unknown"
    end
    if string.sub(text, 1, #"/usr/") == "/usr/" then
        return "system"
    end
    return "unknown"
end

return M
