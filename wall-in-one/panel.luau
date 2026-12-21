--!nonstrict
-- The app's player bar, unfolded: what each display shows and why, the
-- transport for the chosen displays, playlists, and links into the app.
-- Authoring stays in the standalone app. Every button is one runtime verb,
-- sent through the singleton service on COMMAND_KEY.

local STATE_KEY = "wall_in_one_state"
local MENU_KEY = "wall_in_one_menu"
local COMMAND_KEY = "wall_in_one_command"

local THUMB_WIDTH = 76
local THUMB_HEIGHT = 43
local COVER_SIZE = 30
-- Newer hosts call this colour surface_container and may drop the old name;
-- Noctalia 5.2 knows only the old one. ui.segmented tells them apart.
local CONTAINER = if ui.segmented then "surface_container" else "surface_variant"
local CARD_FILL = CONTAINER .. "/0.35"
local BANNER_FILL = CONTAINER .. "/0.55"

-- Pages every supported app accepts with `ctl open`. A newer app may list
-- deeper pages in status `open_pages`; each link names its fallback.
local LINKS = {
    { key = "panel.links.library", page = "media" },
    { key = "panel.links.playlists", page = "playlists" },
    { key = "panel.links.schedule", page = "schedules" },
    { key = "panel.links.displays", page = "displays" },
}

local wording = require("./lib/wording.luau")

local state = nil
local menu = nil
local commandSequence = 0
-- "all", or the connector the transport and playlist rows act on.
local scope = "all"
local moreOpen = false
-- Right-click menus, defined with the actions they run (API 28).
local openDisplayMenu, openPlaylistMenu
-- A one-line notice, such as a menu action that was refused because its
-- display went away while the menu was open.
local notice = nil

local function field(name)
    return if type(state) == "table" then state[name] else nil
end

local function running()
    return field("running") == true
end

local function starting()
    return field("launching") == true and field("lifecycle") ~= "conflict"
end

-- Two installs: the controls would only report an error, so they are off.
local function conflicted()
    return field("installConflict") == true
end

-- The transport and playlists act only on a running service with one install.
local function controlsLive()
    return running() and not conflicted()
end

local function stale()
    return field("stale") == true
end

local function displays()
    return if type(menu) == "table" and type(menu.displays) == "table" then menu.displays else {}
end

local function playlists()
    return if type(menu) == "table" and type(menu.playlists) == "table" then menu.playlists else {}
end

-- Separate control of each display exists only in independent mode, and only
-- matters with more than one display connected.
local function perDisplay()
    return field("displayMode") == "independent" and #displays() > 1
end

local function scopedDisplay()
    if scope == "all" or not perDisplay() then
        return nil
    end
    for _, display in ipairs(displays()) do
        if display.connector == scope then
            return display
        end
    end
    return nil
end

local function send(verb, argument, connector)
    local previous = noctalia.state.get(COMMAND_KEY)
    local previousSequence = if type(previous) == "table" then tonumber(previous.sequence) or 0 else 0
    commandSequence = math.max(commandSequence, previousSequence) + 1
    noctalia.state.set(COMMAND_KEY, {
        verb = verb,
        argument = argument,
        connector = connector,
        producer = "controls-panel",
        sequence = commandSequence,
    })
end

-- A runtime verb for the chosen scope: plain for all displays, or
-- `ctl on <connector> <verb>` for one.
local function act(verb, argument)
    local display = scopedDisplay()
    send(verb, argument, if display ~= nil then display.connector else nil)
end

-- An app advertises a page exactly ("library:problems"), or a family of
-- pages by a prefix ending in ":" ("playlist:" covers "playlist:frog-day").
local function advertised(page)
    local pages = field("openPages")
    if type(pages) == "table" then
        for _, candidate in ipairs(pages) do
            if candidate == page then
                return true
            end
            if type(candidate) == "string" and string.sub(candidate, -1) == ":"
                and string.sub(page, 1, #candidate) == candidate and #page > #candidate then
                return true
            end
        end
    end
    return false
end

-- Opens the app on `preferred` when the app says it has that page, else on
-- the fallback page every supported app accepts (nil = the main window).
local function openApp(preferred, fallback)
    send("open-app", if preferred ~= nil and advertised(preferred) then preferred else fallback)
    panel.close()
end

local reasonText = wording.reasonText

local function commonPlayback()
    local shared = nil
    for _, display in ipairs(displays()) do
        if shared == nil then
            shared = display.playbackState
        elseif shared ~= display.playbackState then
            return "mixed"
        end
    end
    return shared or "playing"
end

-- "eDP-1 · BOE 0x0BCA" from the compositor's own output description.
local function displayTitle(connector)
    for _, output in ipairs(noctalia.outputs() or {}) do
        if output.name == connector and tostring(output.description or "") ~= "" then
            return noctalia.tr("panel.tip.display", { display = connector, model = output.description })
        end
    end
    return connector
end

-- One line per display: "eDP-2: Rainy window · Frog night · your pick".
local function displayLines()
    local lines = {}
    for _, display in ipairs(displays()) do
        table.insert(lines, noctalia.tr("panel.tip.display_line", {
            display = tostring(display.connector or ""),
            name = tostring(display.name or ""),
            reason = reasonText(display),
        }))
    end
    return table.concat(lines, "\n")
end

-- What the panel says while the runtime is not answering. The service keeps
-- it up; nothing here is a call to action. `wait` names the countdown text.
local LIFECYCLE = {
    checking = { glyph = "loader", summary = "panel.summary.starting", title = "panel.life.checking" },
    starting = { glyph = "loader", summary = "panel.summary.starting", title = "panel.card.starting" },
    restarting = {
        glyph = "refresh",
        summary = "panel.summary.restarting",
        title = "panel.life.restarting",
        wait = "panel.life.restarting_in",
    },
    updating = {
        glyph = "package",
        summary = "panel.summary.updating",
        title = "panel.life.updating",
        subtitle = "panel.life.updating_detail",
    },
    ["config-error"] = {
        glyph = "alert-circle",
        summary = "panel.summary.config_error",
        title = "panel.life.config_error",
        subtitle = "panel.life.config_error_detail",
        wait = "panel.life.retrying_in",
        tone = "error",
        -- Only the app can fix a configuration the service rejects.
        openApp = true,
    },
    ["start-limit"] = {
        glyph = "alert-triangle",
        summary = "panel.summary.start_limit",
        title = "panel.life.start_limit",
        wait = "panel.life.retrying_in",
    },
    -- Two installs (Nix and a system package): the detail names both paths.
    conflict = {
        glyph = "alert-triangle",
        summary = "panel.summary.conflict",
        title = "panel.life.conflict",
        tone = "error",
    },
    ["not-installed"] = {
        glyph = "package-off",
        summary = "panel.summary.not_installed",
        title = "panel.life.not_installed",
        subtitle = "panel.life.not_installed_detail",
    },
    disabled = {
        glyph = "ban",
        summary = "panel.summary.disabled",
        title = "panel.life.disabled",
        subtitle = "panel.life.disabled_detail",
    },
    ["unit-unavailable"] = {
        glyph = "alert-triangle",
        summary = "panel.summary.unit_unavailable",
        title = "panel.life.unit_unavailable",
    },
    -- A status the companion could not read, or could not ask for.
    error = {
        glyph = "alert-circle",
        summary = "panel.summary.error",
        title = "panel.life.error",
        tone = "error",
        openApp = true,
    },
}

local function lifecycleInfo()
    if starting() then
        return LIFECYCLE.starting
    end
    local named = LIFECYCLE[tostring(field("lifecycle") or "")]
    if tostring(field("error") or "") ~= "" and (named == nil or named == LIFECYCLE.checking) then
        return LIFECYCLE.error
    end
    return named or LIFECYCLE.checking
end

-- Seconds until the service's next start attempt, or nil.
local function secondsToRestart()
    local at = tonumber(field("restartAt")) or 0
    if at <= 0 then
        return nil
    end
    return math.max(0, at - os.time())
end

-- "15 s", "4 min".
local function duration(seconds)
    if seconds < 60 then
        return noctalia.tr("panel.life.seconds", { count = math.max(1, seconds) })
    end
    return noctalia.tr("panel.life.minutes", { count = math.ceil(seconds / 60) })
end

-- The card's second line. A countdown lives on the header's status line, so
-- the card explains and reassures.
local function lifecycleSubtitle(info)
    if info == LIFECYCLE.error then
        return tostring(field("error") or "")
    end
    if info.subtitle ~= nil then
        return noctalia.tr(info.subtitle)
    end
    if info.wait ~= nil then
        return noctalia.tr("panel.card.last_stays")
    end
    local detail = tostring(field("lifecycleDetail") or "")
    return if detail ~= "" then detail else noctalia.tr("panel.card.last_stays")
end

-- The header's one line, as in the app's player bar.
local function summary()
    if stale() then
        return noctalia.tr("panel.summary.stale")
    end
    if not running() then
        local info = lifecycleInfo()
        local seconds = secondsToRestart()
        if info.wait ~= nil and seconds ~= nil and seconds > 0 then
            return noctalia.tr(info.wait, { time = duration(seconds) })
        end
        return noctalia.tr(info.summary)
    end
    local list = displays()
    if #list == 0 then
        return noctalia.tr("panel.summary.nothing")
    end
    local first = reasonText(list[1])
    for index = 2, #list do
        if reasonText(list[index]) ~= first then
            return noctalia.tr("panel.summary.different")
        end
    end
    local playback = commonPlayback()
    if playback == "paused" then
        return noctalia.tr("panel.summary.paused", { reason = first })
    elseif playback == "stopped" then
        return noctalia.tr("panel.summary.still_only", { reason = first })
    end
    return first
end

local function minutesUntilChange(display)
    local seconds = tonumber(display.nextChangeIn)
    if seconds == nil then
        return nil
    end
    local observed = if type(menu) == "table" then tonumber(menu.observedAt) else nil
    if observed ~= nil then
        seconds -= math.max(0, os.time() - observed)
    end
    return math.max(1, math.ceil(seconds / 60))
end

-- Glyph, text and color for a card's last line.
local function playbackLine(display)
    if display.rendererFailed == true or tostring(display.error or "") ~= "" then
        return "alert-triangle", noctalia.tr("panel.card.problem"), "error"
    end
    local glyph, key = "player-play", "panel.card.playing"
    if display.playbackState == "paused" then
        glyph, key = "player-pause", "panel.card.paused"
    elseif display.playbackState == "stopped" then
        glyph, key = "player-stop", "panel.card.still_only"
    end
    local text = noctalia.tr(key)
    local minutes = minutesUntilChange(display)
    local timing = if display.cycleEnabled == false
        then noctalia.tr("panel.card.not_changing")
        elseif minutes ~= nil
        then noctalia.tr("panel.card.next_in", { minutes = minutes })
        else ""
    if timing ~= "" then
        text = noctalia.tr("panel.card.timing", { state = text, timing = timing })
    end
    return glyph, text, "on_surface_variant"
end

-- Every node below has a key naming its role. Noctalia reuses a detached
-- node with the same type and key and keeps any prop the new render leaves
-- out, so unkeyed siblings that come and go (banners, cards, rows) would
-- inherit each other's glyphs, sizes and flex. Varying props are always set.

local function picture(key, path, width, height, glyph, tone)
    if path ~= "" and noctalia.fileExists(path) then
        return ui.image({ key = key, path = path, width = width, height = height, radius = 6, fit = "cover" })
    end
    return ui.column({
        key = key .. "-icon",
        width = width,
        height = height,
        radius = 6,
        fill = CARD_FILL,
        align = "center",
        justify = "center",
    }, {
        ui.glyph({
            key = "glyph",
            name = glyph,
            size = math.min(18, height - 10),
            color = tone or "on_surface_variant",
        }),
    })
end

local function displayCard(display, label)
    local connector = tostring(display.connector or "")
    local selected = perDisplay() and scope == connector
    local name = tostring(display.name or "")
    if name == "" then
        name = tostring(display.playlist or "")
    end
    if name == "" then
        name = noctalia.tr("panel.card.nothing")
    end
    local title = {
        ui.label({ key = "name", text = name, fontSize = 13, fontWeight = "bold", maxLines = 1, flexGrow = 1 }),
    }
    if label ~= "" then
        -- The display's name doubles as its handle: choose it for the
        -- controls, or right-click it for this display's own actions.
        table.insert(title, ui.button({
            key = "display",
            text = label,
            variant = "ghost",
            controlSize = "sm",
            fontSize = 11,
            tooltip = noctalia.tr("panel.tip.display_menu"),
            onClick = function()
                if perDisplay() then
                    scope = if scope == connector then "all" else connector
                    render()
                end
            end,
            onRightClick = function()
                openDisplayMenu(display, label)
            end,
        }))
    end
    local glyph, line, lineColor = playbackLine(display)
    local text = {
        ui.row({ key = "title", gap = 6, align = "center" }, title),
        ui.label({
            key = "why",
            text = reasonText(display),
            fontSize = 11,
            color = "on_surface_variant",
            maxLines = 2,
        }),
        ui.row({ key = "state", gap = 4, align = "center" }, {
            ui.glyph({ key = "glyph", name = glyph, size = 12, color = lineColor }),
            ui.label({ key = "text", text = line, fontSize = 11, color = lineColor, maxLines = 1, flexGrow = 1 }),
        }),
    }
    if display.manual == true and running() then
        table.insert(text, ui.row({ key = "resume-row" }, {
            ui.button({
                key = "resume",
                text = noctalia.tr("panel.resume"),
                variant = "outline",
                controlSize = "sm",
                fontSize = 11,
                onClick = function()
                    -- In mirrored mode a pick covers every display, so resuming
                    -- does too; separately run displays resume one at a time.
                    send("schedule-follow", nil, if perDisplay() then connector else nil)
                end,
            }),
        }))
    end
    local tip = { name, reasonText(display) }
    if connector ~= "" then
        table.insert(tip, displayTitle(connector))
    end
    return ui.row({
        key = "card-" .. connector,
        gap = 8,
        align = "center",
        padding = 6,
        radius = 10,
        fill = CARD_FILL,
        border = "primary",
        borderWidth = if selected then 1 else 0,
        opacity = if stale() then 0.55 else 1,
        tooltip = table.concat(tip, "\n"),
        -- Choosing a card points the transport at that display.
        onClick = if perDisplay()
            then function()
                scope = if scope == connector then "all" else connector
                render()
            end
            else nil,
    }, {
        picture("picture", tostring(display.image or ""), THUMB_WIDTH, THUMB_HEIGHT, "photo"),
        ui.column({ key = "text", gap = 2, flexGrow = 1 }, text),
    })
end

-- A placeholder card while the service starts.
-- The one card a state without displays shows. `action` adds its single
-- button, for the states only the app can fix.
local function messageCard(key, glyph, title, subtitle, action, tone)
    -- The detail behind a state (a start error, the lock being waited on)
    -- is there on hover rather than in the card.
    local detail = tostring(field("lifecycleDetail") or "")
    local text = {
        ui.label({ key = "title", text = title, fontSize = 13, fontWeight = "bold", maxLines = 2 }),
        ui.label({ key = "subtitle", text = subtitle, fontSize = 11, color = "on_surface_variant", maxLines = 3 }),
    }
    if action ~= nil then
        table.insert(text, ui.row({ key = "action-row" }, {
            ui.button({
                key = "action",
                text = action.text,
                variant = "outline",
                controlSize = "sm",
                fontSize = 12,
                onClick = action.run,
            }),
        }))
    end
    return ui.row({
        key = "message-" .. key,
        gap = 8,
        align = "center",
        padding = 6,
        radius = 10,
        fill = CARD_FILL,
        tooltip = if detail ~= "" then detail else nil,
    }, {
        picture("picture", "", THUMB_WIDTH, THUMB_HEIGHT, glyph, tone),
        ui.column({ key = "text", gap = 2, flexGrow = 1 }, text),
    })
end

local function cards()
    if not running() and not stale() then
        -- One status card for one condition: what is wrong, what the
        -- service is doing about it, and the one action when there is one.
        local info = lifecycleInfo()
        local key = if info == LIFECYCLE.error
            then "error"
            elseif starting() then "starting"
            else tostring(field("lifecycle") or "checking")
        local action = if info.openApp
            then {
                text = noctalia.tr("panel.open_app"),
                run = function()
                    openApp(nil, nil)
                end,
            }
            else nil
        return { messageCard(key, info.glyph, noctalia.tr(info.title), lifecycleSubtitle(info), action, info.tone) }
    end
    local list = displays()
    if #list == 0 then
        return {
            messageCard(
                "nothing",
                "photo",
                noctalia.tr("panel.card.nothing"),
                noctalia.tr("panel.card.nothing_detail")
            ),
        }
    end
    local result = {}
    if field("displayMode") ~= "independent" then
        -- One picture on every display: one card for all of them.
        table.insert(result, displayCard(list[1], if #list > 1 then noctalia.tr("panel.scope.all") else ""))
        return result
    end
    for _, display in ipairs(list) do
        table.insert(result, displayCard(display, if #list > 1 then tostring(display.connector or "") else ""))
    end
    return result
end

-- A condition and its one action: { key, glyph, tone, message, action, run }.
local function banner(spec)
    return ui.row({
        key = "banner-" .. spec.key,
        gap = 8,
        align = "center",
        paddingH = 10,
        paddingV = 6,
        radius = 8,
        fill = BANNER_FILL,
        -- The message is cut at three lines; the whole of it is on hover.
        tooltip = spec.message,
    }, {
        ui.glyph({ key = "glyph", name = spec.glyph, size = 16, color = spec.tone or "on_surface_variant" }),
        ui.label({ key = "message", text = spec.message, fontSize = 12, maxLines = 3, flexGrow = 1 }),
        ui.button({
            key = "action",
            text = spec.action,
            controlSize = "sm",
            fontSize = 12,
            variant = "outline",
            onClick = spec.run,
        }),
    })
end

local function runtimeProblem()
    local failed = tostring(field("error") or "")
    if failed ~= "" then
        return failed
    end
    local message = tostring(field("runtimeError") or "")
    if message ~= "" then
        return message
    end
    for _, display in ipairs(displays()) do
        local detail = tostring(display.error or "")
        if detail ~= "" then
            return detail
        end
    end
    for _, display in ipairs(displays()) do
        if display.rendererFailed == true then
            return noctalia.tr("panel.banner.renderer_failed")
        end
    end
    return tostring(field("outputError") or "")
end

-- One banner per condition, each with exactly one action.
local function banners()
    local result = {}
    if not running() then
        -- The status card is this condition's one banner.
        return result
    end
    if notice ~= nil then
        table.insert(result, banner({
            key = "notice",
            glyph = "alert-triangle",
            message = notice,
            action = noctalia.tr("panel.notice.dismiss"),
            run = function()
                notice = nil
                render()
            end,
        }))
    end
    local problem = runtimeProblem()
    if problem ~= "" then
        table.insert(result, banner({
            key = "error",
            glyph = "alert-circle",
            tone = "error",
            message = problem,
            action = noctalia.tr("panel.banner.open_app"),
            run = function()
                openApp("settings:log", nil)
            end,
        }))
    end
    if field("installConflict") == true then
        table.insert(result, banner({
            key = "install-conflict",
            glyph = "alert-triangle",
            tone = "error",
            message = noctalia.tr("panel.banner.install_conflict", {
                nix = tostring(field("installNix") or ""),
                system = tostring(field("installSystem") or ""),
            }),
            action = noctalia.tr("panel.banner.refresh"),
            run = function()
                send("status", nil)
            end,
        }))
    end
    if stale() then
        table.insert(result, banner({
            key = "stale",
            glyph = "refresh",
            message = noctalia.tr("panel.banner.stale"),
            action = noctalia.tr("panel.banner.refresh"),
            run = function()
                send("status", nil)
            end,
        }))
    end
    if field("animationsInhibited") == true then
        table.insert(result, banner({
            key = "battery",
            glyph = "battery-2",
            message = noctalia.tr(if field("animationInhibitionReason") == "battery"
                then "panel.banner.battery"
                else "panel.banner.power_unknown"),
            action = noctalia.tr("panel.banner.battery_settings"),
            run = function()
                openApp("settings:battery", "settings")
            end,
        }))
    end
    local skipped = tonumber(field("skippedCount")) or 0
    if skipped > 0 then
        table.insert(result, banner({
            key = "skipped",
            glyph = "alert-triangle",
            message = if skipped == 1
                then noctalia.tr("panel.banner.skipped_one")
                else noctalia.tr("panel.banner.skipped_many", { count = skipped }),
            action = noctalia.tr("panel.banner.review"),
            run = function()
                openApp("library:problems", "media")
            end,
        }))
    end
    return result
end

local function scopeRow()
    local buttons = {
        ui.button({
            key = "scope-all",
            text = noctalia.tr("panel.scope.all"),
            controlSize = "sm",
            selected = scope == "all",
            flexGrow = 0,
            onClick = function()
                scope = "all"
                render()
            end,
        }),
    }
    for _, display in ipairs(displays()) do
        local connector = tostring(display.connector or "")
        table.insert(buttons, ui.button({
            key = "scope-" .. connector,
            text = connector,
            controlSize = "sm",
            selected = scope == connector,
            flexGrow = 1,
            onClick = function()
                scope = connector
                render()
            end,
        }))
    end
    return ui.row({ key = "scope", gap = 4 }, buttons)
end

-- Playback, shuffle and change-automatically state for the chosen scope.
local function scopedModes()
    local display = scopedDisplay()
    if display ~= nil then
        return display.playbackState, display.shuffle == true, display.cycleEnabled == true
    end
    local playback = tostring(field("playbackState") or "")
    if playback ~= "playing" and playback ~= "paused" and playback ~= "stopped" and playback ~= "mixed" then
        playback = if field("stopped") == true
            then "stopped"
            elseif field("paused") == true
            then "paused"
            else "playing"
    end
    return playback, field("shuffle") == true, field("cycleEnabled") == true
end

-- An icon button in the transport. A toggle that is on gets the quiet filled
-- look; only the play button uses the primary color.
local function transportButton(key, glyph, tooltip, enabled, on, onClick)
    return ui.button({
        key = key,
        glyph = glyph,
        variant = if on then "default" else "ghost",
        controlSize = "md",
        tooltip = tooltip,
        enabled = enabled,
        onClick = onClick,
    })
end

local function transportRow()
    local live = controlsLive()
    local playback, shuffleOn, cycleOn = scopedModes()
    local glyph, tooltip, verb = "player-play", "panel.transport.resume", "play"
    if live and playback == "playing" then
        glyph, tooltip, verb = "player-pause", "panel.transport.pause", "pause"
    elseif playback == "mixed" then
        -- Explicit play, never toggle: a half-paused pair must not flip into
        -- its inverse.
        tooltip = "panel.transport.play_all"
    end
    return ui.row({ key = "transport", gap = 6, align = "center", justify = "center" }, {
        transportButton("shuffle", "arrows-shuffle", noctalia.tr("panel.transport.shuffle"), live, shuffleOn, function()
            act("shuffle", if shuffleOn then "off" else "on")
        end),
        transportButton("previous", "player-skip-back", noctalia.tr("panel.transport.previous"), live, false, function()
            act("previous")
        end),
        ui.button({
            key = "play",
            glyph = glyph,
            variant = "primary",
            controlSize = "lg",
            tooltip = noctalia.tr(tooltip),
            enabled = live,
            onClick = function()
                act(verb)
            end,
        }),
        transportButton("next", "player-skip-forward", noctalia.tr("panel.transport.next"), live, false, function()
            act("next")
        end),
        transportButton(
            "cycle",
            "repeat",
            noctalia.tr("panel.transport.change_automatically"),
            live,
            cycleOn,
            function()
                act("cycle", if cycleOn then "off" else "on")
            end
        ),
        transportButton("more", "dots", noctalia.tr("panel.transport.more"), live, moreOpen, function()
            moreOpen = not moreOpen
            render()
        end),
    })
end

-- The ⋯ actions, shown inline: panel context menus open only on right-click.
local function moreActions()
    local playback = scopedModes()
    local function item(key, text, glyph, enabled, onClick)
        return ui.button({
            key = key,
            text = text,
            glyph = glyph,
            variant = "ghost",
            controlSize = "sm",
            contentAlign = "start",
            enabled = enabled,
            onClick = onClick,
        })
    end
    local items = {
        item("random", noctalia.tr("panel.more.random"), "dice", controlsLive(), function()
            act("random")
        end),
        item("stop", noctalia.tr("panel.more.stop"), "player-stop", controlsLive() and playback ~= "stopped", function()
            act("stop")
        end),
    }
    if field("cycleSource") == "manual" or field("cycleSource") == "mixed"
        or field("shuffleSource") == "manual" or field("shuffleSource") == "mixed" then
        table.insert(items, item("defaults", noctalia.tr("panel.more.app_defaults"), "restore", controlsLive(), function()
            act("cycle", "default")
            act("shuffle", "default")
        end))
    end
    return ui.column({ key = "more", gap = 2 }, items)
end

local function playlistRows()
    local rows = {}
    local list = playlists()
    if #list == 0 then
        table.insert(rows, ui.label({
            key = "playlists-empty",
            text = noctalia.tr(if running() then "panel.playlists.empty" else "panel.playlists.unavailable"),
            fontSize = 12,
            color = "on_surface_variant",
        }))
        return rows
    end
    local live = controlsLive()
    local separate = perDisplay()
    for _, playlist in ipairs(list) do
        local id = tostring(playlist.id or "")
        local onScreen = {}
        for _, display in ipairs(displays()) do
            if display.playlistId == id and id ~= "" then
                table.insert(onScreen, tostring(display.connector or ""))
            end
        end
        local children = {
            picture("cover", tostring(playlist.cover or ""), COVER_SIZE, COVER_SIZE, "playlist"),
            ui.button({
                key = "name",
                text = tostring(playlist.name or ""),
                variant = "ghost",
                contentAlign = "start",
                enabled = live,
                flexGrow = 1,
                onClick = function()
                    act("playlist-use", id)
                end,
                onRightClick = function()
                    openPlaylistMenu(playlist)
                end,
            }),
        }
        if separate and #onScreen > 0 then
            table.insert(children, ui.label({
                key = "where",
                text = table.concat(onScreen, ", "),
                fontSize = 11,
                color = "primary",
                maxLines = 1,
            }))
        end
        table.insert(children, ui.label({
            key = "count",
            text = tostring(playlist.entries or 0),
            fontSize = 11,
            color = "on_surface_variant",
        }))
        -- A playlist on screen gets a quiet tint, like a selected list row;
        -- the fill is always set so a reused row never keeps an old tint.
        local count = noctalia.tr("panel.tip.wallpapers", { count = tonumber(playlist.entries) or 0 })
        table.insert(rows, ui.row({
            key = "playlist-" .. id,
            gap = 8,
            align = "center",
            paddingH = 4,
            radius = 8,
            fill = if #onScreen > 0 then "primary/0.12" else CONTAINER .. "/0",
            tooltip = if #onScreen > 0
                then noctalia.tr("panel.tip.on_screen", { count = count, displays = table.concat(onScreen, ", ") })
                else count,
        }, children))
    end
    return rows
end

local function menuItem(id, label, enabled)
    return { id = id, label = label, enabled = enabled ~= false }
end

openPlaylistMenu = function(playlist)
    local id = tostring(playlist.id or "")
    local live = controlsLive()
    local items = { { kind = "header", label = tostring(playlist.name or "") } }
    if perDisplay() then
        table.insert(items, menuItem("play|", noctalia.tr("panel.menu.play_all"), live))
        for _, display in ipairs(displays()) do
            local connector = tostring(display.connector or "")
            table.insert(items, menuItem("play|" .. connector,
                noctalia.tr("panel.menu.play_only", { display = connector }), live))
        end
    else
        table.insert(items, menuItem("play|", noctalia.tr("panel.menu.play_now"), live))
    end
    table.insert(items, { kind = "separator" })
    table.insert(items, menuItem("open|", noctalia.tr("panel.menu.open")))
    panel.openContextMenu({ items = items, onActivate = "onContextMenu", context = "playlist|" .. id })
end

openDisplayMenu = function(display, label)
    local connector = tostring(display.connector or "")
    local live = controlsLive()
    local items = {
        { kind = "header", label = if connector ~= "" and perDisplay() then displayTitle(connector) else label },
        if display.playbackState == "playing"
            then menuItem("pause", noctalia.tr("panel.transport.pause"), live)
            else menuItem("play", noctalia.tr("panel.transport.resume"), live),
        menuItem("next", noctalia.tr("panel.transport.next"), live),
        menuItem("previous", noctalia.tr("panel.transport.previous"), live),
        menuItem("random", noctalia.tr("panel.more.random"), live),
    }
    if display.manual == true then
        table.insert(items, menuItem("schedule-follow", noctalia.tr("panel.resume"), live))
    end
    table.insert(items, { kind = "separator" })
    table.insert(items, menuItem("open", noctalia.tr("panel.menu.open")))
    -- The context records the menu's intent: a connector for one display,
    -- empty for every display (mirrored). Noctalia keeps an open menu's
    -- actions across status updates, so intent cannot be re-derived later.
    local target = if perDisplay() then connector else ""
    panel.openContextMenu({ items = items, onActivate = "onContextMenu", context = "display|" .. target })
end

-- The connector a one-display action may still use: it must be connected
-- and still run on its own. nil means the action is obsolete.
local function currentTarget(connector)
    if connector == "" or not perDisplay() then
        return nil
    end
    for _, display in ipairs(displays()) do
        if display.connector == connector then
            return connector
        end
    end
    return nil
end

-- An open menu outlived its display (unplugged, or the mode became
-- mirrored). Never widen the action to every display: refuse and say so.
local function refuseObsolete(connector)
    notice = noctalia.tr("panel.notice.stale_display", { display = connector })
    render()
end

-- One handler for both menus: context is "playlist|<id>" or
-- "display|<connector>", with an empty connector for every display. A
-- playlist action carries its own: "play|" for every display, "play|eDP-2"
-- for one. Only the empty form is ever sent to every display.
function onContextMenu(actionId, context)
    local kind, value = string.match(tostring(context or ""), "^(%a+)|(.*)$")
    local action = tostring(actionId or "")
    if kind == "playlist" then
        local verb, connector = string.match(action, "^(%a+)|(.*)$")
        if verb == "play" then
            if connector == "" then
                send("playlist-use", value, nil)
            else
                local target = currentTarget(connector)
                if target == nil then
                    refuseObsolete(connector)
                    return
                end
                send("playlist-use", value, target)
            end
        elseif verb == "open" then
            openApp("playlist:" .. value, "playlists")
        end
    elseif kind == "display" then
        if action == "open" then
            openApp("displays:" .. value, "displays")
        elseif action == "play" or action == "pause" or action == "next" or action == "previous"
            or action == "random" or action == "schedule-follow" then
            if value == "" then
                send(action, nil, nil)
                return
            end
            local target = currentTarget(value)
            if target == nil then
                refuseObsolete(value)
                return
            end
            send(action, nil, target)
        end
    end
end

local function header()
    local live = running()
    return ui.row({ key = "header", gap = 8, align = "center", paddingH = 12, paddingV = 8 }, {
        ui.glyph({
            key = "glyph",
            name = if live then "library-photo" else "photo-off",
            size = 20,
            color = if live then "primary" else "on_surface_variant",
        }),
        ui.column({
            key = "titles",
            gap = 1,
            flexGrow = 1,
            -- "Different on each display" spelled out, one line per display.
            tooltip = if running() and #displays() > 1 then displayLines() else nil,
        }, {
            ui.label({ key = "title", text = noctalia.tr("panel.title"), fontSize = 14, fontWeight = "bold" }),
            ui.label({ key = "summary", text = summary(), fontSize = 11, color = "on_surface_variant", maxLines = 1 }),
        }),
        ui.button({
            key = "open",
            glyph = "external-link",
            variant = "ghost",
            tooltip = noctalia.tr("panel.open_app"),
            onClick = function()
                openApp(nil, nil)
            end,
        }),
        ui.button({
            key = "close",
            glyph = "close",
            variant = "ghost",
            tooltip = noctalia.tr("panel.close"),
            onClick = function()
                panel.close()
            end,
        }),
    })
end

local function footer()
    local links = {}
    for _, link in ipairs(LINKS) do
        table.insert(links, ui.button({
            key = "link-" .. link.page,
            text = noctalia.tr(link.key),
            variant = "ghost",
            controlSize = "sm",
            fontSize = 12,
            flexGrow = 1,
            onClick = function()
                openApp(nil, link.page)
            end,
        }))
    end
    return ui.row({ key = "footer", gap = 2, paddingH = 8, paddingV = 6 }, links)
end

local INSTALL_TEXT = {
    nix = "panel.install.nix",
    system = "panel.install.system",
    source = "panel.install.source",
}

-- The kind of install, as a quiet line under the links; nothing when unknown.
local function installLine()
    local kind = tostring(field("installKind") or "")
    if conflicted() or INSTALL_TEXT[kind] == nil then
        return nil
    end
    return ui.label({
        key = "install-kind",
        text = noctalia.tr(INSTALL_TEXT[kind]),
        fontSize = 10,
        color = "on_surface_variant",
        paddingH = 12,
        paddingV = 2,
    })
end

local MISMATCH_TEXT = {
    unit = "panel.install.mismatch_unit",
    direct = "panel.install.mismatch_direct",
    unknown = "panel.install.mismatch_unknown",
}
local KIND_TEXT = { nix = "panel.install.kind_nix", system = "panel.install.kind_system" }

-- Non-blocking: the running service is from another install than the one on
-- disk. Nothing is disabled; restarting it clears the line.
local function mismatchLines()
    if field("installMismatch") ~= true then
        return nil
    end
    local runningKind = tostring(field("installKindReported") or "")
    local found = if runningKind == "nix" then "system" else "nix"
    local mode = tostring(field("installMode") or "")
    local text = noctalia.tr(MISMATCH_TEXT[mode] or MISMATCH_TEXT.unknown, {
        running = noctalia.tr(KIND_TEXT[runningKind]),
        found = noctalia.tr(KIND_TEXT[found]),
    })
    local nodes = {
        ui.label({
            key = "install-mismatch",
            text = text,
            fontSize = 10,
            color = "on_surface_variant",
            maxLines = 4,
            paddingH = 12,
            paddingV = 2,
        }),
    }
    -- The unit file has a line of its own, so it never pushes the command out.
    local unitFile = tostring(field("installUnitPath") or "")
    if mode == "unit" and unitFile ~= "" then
        table.insert(nodes, ui.label({
            key = "install-unit-path",
            text = noctalia.tr("panel.install.unit_path", { path = unitFile }),
            fontSize = 10,
            color = "on_surface_variant",
            maxLines = 2,
            paddingH = 12,
            paddingV = 2,
        }))
    end
    return nodes
end

local function withInstallLine(nodes)
    local line = installLine()
    if line ~= nil then
        table.insert(nodes, line)
    end
    for _, node in ipairs(mismatchLines() or {}) do
        table.insert(nodes, node)
    end
    return nodes
end

-- A visible countdown needs a redraw each second; nothing else does.
local ticking = false
local function wantTicks(wanted)
    if wanted ~= ticking then
        ticking = wanted
        panel.setWantsSecondTicks(wanted)
    end
end

function render()
    local seconds = secondsToRestart()
    wantTicks(not running() and seconds ~= nil and seconds > 0)
    -- A display that went away, or a switch to mirrored mode, resets the
    -- scope rather than silently targeting nothing.
    if scope ~= "all" and scopedDisplay() == nil then
        scope = "all"
    end
    if not running() then
        moreOpen = false
    end

    local body = {}
    for _, node in ipairs(banners()) do
        table.insert(body, node)
    end
    for _, node in ipairs(cards()) do
        table.insert(body, node)
    end
    if not running() then
        -- Nothing in the transport or the playlists can work: the panel is
        -- the header's status line, the status card and the footer links.
        panel.render(ui.column({ flexGrow = 1, gap = 0 }, withInstallLine({
            header(),
            ui.scroll({ key = "body", flexGrow = 1, gap = 8, paddingH = 10, paddingV = 4 }, body),
            ui.separator({ key = "rule" }),
            footer(),
        })))
        return
    end
    if perDisplay() then
        table.insert(body, scopeRow())
    end
    table.insert(body, transportRow())
    if moreOpen then
        table.insert(body, moreActions())
    end
    table.insert(body, ui.label({
        key = "playlists-title",
        text = noctalia.tr("panel.playlists.title"),
        fontSize = 11,
        fontWeight = "bold",
        color = "on_surface_variant",
    }))
    for _, node in ipairs(playlistRows()) do
        table.insert(body, node)
    end

    panel.render(ui.column({ flexGrow = 1, gap = 0 }, withInstallLine({
        header(),
        ui.scroll({ key = "body", flexGrow = 1, gap = 8, paddingH = 10, paddingV = 4 }, body),
        ui.separator({ key = "rule" }),
        footer(),
    })))
end

function update()
    if ticking then
        render()
    end
end

function onClose()
    wantTicks(false)
end

function onOpen(_context)
    notice = nil
    state = noctalia.state.get(STATE_KEY)
    menu = noctalia.state.get(MENU_KEY)
    -- Opening only refreshes; the service starts and keeps up the runtime.
    send("status", nil)
    render()
end

noctalia.state.watch(STATE_KEY, function(nextState)
    state = nextState
    -- Every successful runtime status publishes MENU_KEY immediately after
    -- STATE_KEY. Let that second watcher render the complete atomic snapshot
    -- once instead of rebuilding the full playlist list twice. A stopped or
    -- stale status publishes STATE_KEY alone, so it renders here.
    if not running() or stale() then
        render()
    end
end)
noctalia.state.watch(MENU_KEY, function(nextMenu)
    menu = nextMenu
    render()
end)

state = noctalia.state.get(STATE_KEY)
menu = noctalia.state.get(MENU_KEY)
render()
