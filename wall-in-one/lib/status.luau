--!nonstrict
-- Reduces one runtime status snapshot to what the companion presents: one
-- entry per connected display and the playlists. Pure apart from translating
-- the joined wallpaper names; the service owns every call to the app.

local M = {}

local function asString(value)
    return if type(value) == "string" then value else ""
end

-- The wallpaper's name until the app publishes `entry_name`: the still's file
-- name without its extension or the app's `-still` pairing suffix. A still
-- the app generated for a video is named by a hash, which is no name at all.
local function fileStem(path)
    local name = string.match(path, "([^/]+)/*$") or path
    local stem = string.match(name, "^(.+)%.[^.]*$") or name
    stem = string.match(stem, "^(.+)%-still$") or stem
    if string.match(stem, "^video%-%x+$") ~= nil then
        return ""
    end
    return stem
end

-- The connector whose wallpaper drives the desktop colors, if the runtime
-- names one. Used only for ordering; no color information is published.
local function colorsConnector(snapshot)
    if type(snapshot.theme_source) ~= "table" then
        return ""
    end
    local effective = asString(snapshot.theme_source.effective)
    return if effective ~= "" then effective else asString(snapshot.theme_source.configured)
end

local function stringList(value)
    local result = {}
    if type(value) == "table" then
        for _, item in ipairs(value) do
            if type(item) == "string" and item ~= "" then
                table.insert(result, item)
            end
        end
    end
    return result
end

local PLAYBACK_STATES = { playing = true, paused = true, stopped = true }
local ROUTES = { manual = true, schedule = true, assignment = true, default = true }

-- One connected display, reduced to what the panel and widget present. The
-- Release 2 fields (`entry_name`, `thumbnail`, `until`, `next_change_in_s`)
-- are optional; without them the name is the still's file stem, the picture
-- is the still itself, and no end time or countdown is shown.
local function normalizeDisplay(raw)
    local still = asString(raw.still)
    local name = asString(raw.entry_name)
    if name == "" and still ~= "" then
        name = fileStem(still)
    end
    local thumbnail = asString(raw.thumbnail)
    local manual = raw.manual_override == true
    local route = asString(raw.route_source)
    if manual then
        route = "manual"
    elseif ROUTES[route] ~= true then
        -- Never guess "from schedule" for a route the runtime did not name.
        route = ""
    end
    local playback = asString(raw.playback_state)
    if PLAYBACK_STATES[playback] ~= true then
        playback = if raw.stopped == true
            then "stopped"
            elseif raw.paused == true
            then "paused"
            else "playing"
    end
    local nextChange = tonumber(raw.next_change_in_s)
    return {
        connector = asString(raw.connector),
        name = name,
        image = if thumbnail ~= "" then thumbnail else still,
        entryId = asString(raw.entry_id),
        playlistId = asString(raw.playlist_id),
        playlist = asString(raw.playlist),
        route = route,
        manual = manual,
        -- `until` is a Luau keyword, hence the different published name.
        untilTime = asString(raw["until"]),
        nextChangeIn = if nextChange ~= nil and nextChange >= 0 then math.floor(nextChange) else nil,
        playbackState = playback,
        shuffle = raw.shuffle == true,
        cycleEnabled = raw.cycle_enabled == true,
        error = asString(raw.last_error),
        rendererFailed = raw.renderer_failed == true,
        skipped = raw.entry_taboo == true,
    }
end

-- Connected displays, the colors display first. A runtime without per-display
-- routes still reports one summary, which becomes a single display entry.
local function normalizeDisplays(snapshot)
    local result = {}
    if type(snapshot.displays) == "table" then
        for _, raw in ipairs(snapshot.displays) do
            if type(raw) == "table" and raw.connected ~= false then
                table.insert(result, normalizeDisplay(raw))
            end
        end
    end
    if #result == 0 and snapshot.status_version ~= nil then
        table.insert(result, normalizeDisplay({
            still = snapshot.still,
            entry_id = snapshot.entry_id,
            playlist_id = snapshot.playlist_id,
            playlist = snapshot.playlist,
            route_source = if snapshot.source == "manual" or snapshot.source == "schedule"
                then snapshot.source
                else nil,
            manual_override = snapshot.source == "manual",
            playback_state = snapshot.playback_state,
            paused = snapshot.paused,
            stopped = snapshot.stopped,
            shuffle = snapshot.shuffle,
            cycle_enabled = snapshot.cycle_enabled,
            last_error = snapshot.last_error,
            renderer_failed = snapshot.renderer_failed,
            entry_taboo = snapshot.entry_taboo,
        }))
    end
    local colors = colorsConnector(snapshot)
    if colors ~= "" then
        for index, display in ipairs(result) do
            if display.connector == colors and index > 1 then
                table.remove(result, index)
                table.insert(result, 1, display)
                break
            end
        end
    end
    return result
end

local function normalizePlaylists(snapshot)
    local result = {}
    if type(snapshot.playlists) ~= "table" then
        return result
    end
    for _, raw in ipairs(snapshot.playlists) do
        if type(raw) == "table" then
            local covers = if type(raw.cover_thumbnails) == "table" then raw.cover_thumbnails else {}
            table.insert(result, {
                id = asString(raw.id),
                name = asString(raw.name),
                entries = math.max(0, math.floor(tonumber(raw.entries) or 0)),
                active = raw.active == true,
                cover = asString(covers[1]),
            })
        end
    end
    return result
end

-- "Lily pond", "Lily pond and Rainy window", "Lily pond and 2 more".
local function showingText(displays, fallback)
    local names, seen = {}, {}
    for _, display in ipairs(displays) do
        if display.name ~= "" and seen[display.name] ~= true then
            seen[display.name] = true
            table.insert(names, display.name)
        end
    end
    if #names == 0 then
        return fallback
    elseif #names == 1 then
        return names[1]
    elseif #names == 2 then
        return noctalia.tr("names.pair", { first = names[1], second = names[2] })
    end
    return noctalia.tr("names.more", { first = names[1], count = #names - 1 })
end

-- The install kind the running service reports for its own build. Anything
-- but the three known values (including a 0.3 service's missing key) means
-- "not reported", an empty string.
local INSTALL_KINDS = { nix = true, system = true, source = true }
local function installKind(snapshot)
    local kind = if type(snapshot) == "table" then snapshot.install_kind else nil
    return if type(kind) == "string" and INSTALL_KINDS[kind] == true then kind else ""
end

M.asString = asString
M.installKind = installKind
M.colorsConnector = colorsConnector
M.stringList = stringList
M.fileStem = fileStem
M.normalizeDisplays = normalizeDisplays
M.normalizePlaylists = normalizePlaylists
M.showingText = showingText

return M
