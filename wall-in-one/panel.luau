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
local CARD_FILL = "surface_variant/0.35"
local BANNER_FILL = "surface_variant/0.55"

-- Pages every supported app accepts with `ctl open`. A newer app may list
-- deeper pages in status `open_pages`; each link names its fallback.
local LINKS = {
    { key = "panel.links.library", page = "browse" },
    { key = "panel.links.playlists", page = "playlists" },
    { key = "panel.links.schedule", page = "schedules" },
    { key = "panel.links.displays", page = "displays" },
}

local ROUTE_KEYS = {
    manual = "reason.manual",
    schedule = "reason.schedule",
    assignment = "reason.assignment",
    default = "reason.default",
}

local state = nil
local menu = nil
local commandSequence = 0
-- "all", or the connector the transport and playlist rows act on.
local scope = "all"
local moreOpen = false

local function field(name)
    return if type(state) == "table" then state[name] else nil
end

local function running()
    return field("running") == true
end

local function starting()
    return field("launching") == true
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

local function advertised(page)
    local pages = field("openPages")
    if type(pages) == "table" then
        for _, candidate in ipairs(pages) do
            if candidate == page then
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

-- "Frog day · from schedule until 18:00", "Frog night · your pick".
local function reasonText(display)
    local key = ROUTE_KEYS[display.route or ""]
    local reason = if key ~= nil then noctalia.tr(key) else ""
    local untilTime = tostring(display.untilTime or "")
    if reason ~= "" and display.route ~= "manual" and untilTime ~= "" then
        reason = noctalia.tr("reason.until", { reason = reason, time = untilTime })
    end
    local playlist = tostring(display.playlist or "")
    if playlist ~= "" and reason ~= "" then
        return noctalia.tr("reason.line", { playlist = playlist, reason = reason })
    end
    return if playlist ~= "" then playlist else reason
end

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

-- The header's one line, as in the app's player bar.
local function summary()
    if stale() then
        return noctalia.tr("panel.summary.stale")
    end
    if starting() then
        return noctalia.tr("panel.summary.starting")
    end
    if not running() then
        return noctalia.tr("panel.summary.stopped")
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

local function picture(key, path, width, height, glyph)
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
        ui.glyph({ key = "glyph", name = glyph, size = math.min(18, height - 10), color = "on_surface_variant" }),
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
        table.insert(title, ui.label({ key = "label", text = label, fontSize = 11, color = "on_surface_variant" }))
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
local function messageCard(key, glyph, title, subtitle)
    return ui.row({ key = "message-" .. key, gap = 8, align = "center", padding = 6, radius = 10, fill = CARD_FILL }, {
        picture("picture", "", THUMB_WIDTH, THUMB_HEIGHT, glyph),
        ui.column({ key = "text", gap = 2, flexGrow = 1 }, {
            ui.label({ key = "title", text = title, fontSize = 13, fontWeight = "bold", maxLines = 2 }),
            ui.label({ key = "subtitle", text = subtitle, fontSize = 11, color = "on_surface_variant", maxLines = 2 }),
        }),
    })
end

local function cards()
    if starting() then
        return {
            messageCard(
                "starting",
                "loader",
                noctalia.tr("panel.card.starting"),
                noctalia.tr("panel.card.last_stays")
            ),
        }
    end
    if not running() and not stale() then
        -- The banner and the header already say it; a third card would only
        -- repeat them.
        return {}
    end
    local list = displays()
    if #list == 0 then
        return {
            messageCard("nothing", "photo", noctalia.tr("panel.card.nothing"), noctalia.tr("panel.card.nothing_detail")),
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
    if not running() and not starting() then
        local controlError = tostring(field("error") or "")
        -- A failed start or control call explains itself; otherwise the
        -- service is simply not running.
        table.insert(result, banner({
            key = if controlError ~= "" then "error" else "stopped",
            glyph = if controlError ~= "" then "alert-circle" else "power",
            tone = if controlError ~= "" then "error" else nil,
            message = if controlError ~= "" then controlError else noctalia.tr("panel.banner.stopped"),
            action = noctalia.tr(if controlError ~= "" then "panel.banner.try_again" else "panel.banner.start"),
            run = function()
                send("launch", nil)
            end,
        }))
        return result
    end
    if starting() then
        return result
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
                openApp("library:problems", "browse")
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
    local live = running()
    local playback, shuffleOn, cycleOn = scopedModes()
    local glyph, tooltip, verb = "player-play", "panel.transport.resume", "play"
    if not live then
        tooltip, verb = "panel.transport.start", "launch"
    elseif playback == "playing" then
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
            enabled = live or not starting(),
            onClick = function()
                if verb == "launch" then
                    send("launch", nil)
                else
                    act(verb)
                end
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
        item("random", noctalia.tr("panel.more.random"), "dice", true, function()
            act("random")
        end),
        item("stop", noctalia.tr("panel.more.stop"), "player-stop", playback ~= "stopped", function()
            act("stop")
        end),
    }
    if field("cycleSource") == "manual" or field("cycleSource") == "mixed"
        or field("shuffleSource") == "manual" or field("shuffleSource") == "mixed" then
        table.insert(items, item("defaults", noctalia.tr("panel.more.app_defaults"), "restore", true, function()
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
    local live = running()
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
        table.insert(rows, ui.row({
            key = "playlist-" .. id,
            gap = 8,
            align = "center",
            paddingH = 4,
            radius = 8,
            fill = if #onScreen > 0 then "primary/0.12" else "surface_variant/0",
        }, children))
    end
    return rows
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
        ui.column({ key = "titles", gap = 1, flexGrow = 1 }, {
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

function render()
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
    if running() and perDisplay() then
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

    panel.render(ui.column({ flexGrow = 1, gap = 0 }, {
        header(),
        ui.scroll({ key = "body", flexGrow = 1, gap = 8, paddingH = 10, paddingV = 4 }, body),
        ui.separator({ key = "rule" }),
        footer(),
    }))
end

function onOpen(_context)
    state = noctalia.state.get(STATE_KEY)
    menu = noctalia.state.get(MENU_KEY)
    -- Opening only refreshes. Starting a stopped service is the explicit
    -- Start action, never a side effect of looking.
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
