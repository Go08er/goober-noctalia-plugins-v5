--!nonstrict
-- The app's player bar, unfolded: what each display shows and why, the
-- transport for the chosen displays, playlists, and links into the app.
-- Authoring stays in the standalone app. Every button is one runtime verb,
-- sent through the singleton service on COMMAND_KEY.

local STATE_KEY = "wall_in_one_state"
local MENU_KEY = "wall_in_one_menu"
local COMMAND_KEY = "wall_in_one_command"

local THUMB_WIDTH = 84
local THUMB_HEIGHT = 48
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

local function thumbnail(path, width, height, radius, fallbackGlyph)
    if path ~= "" and noctalia.fileExists(path) then
        return ui.image({ path = path, width = width, height = height, radius = radius, fit = "cover" })
    end
    return ui.column({
        width = width,
        height = height,
        radius = radius,
        fill = CARD_FILL,
        align = "center",
        justify = "center",
    }, {
        ui.glyph({ name = fallbackGlyph, size = math.min(20, height - 8), color = "on_surface_variant" }),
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
    local reasonRow = {
        ui.label({
            text = reasonText(display),
            fontSize = 11,
            color = "on_surface_variant",
            maxLines = 1,
            flexGrow = 1,
        }),
    }
    if display.manual == true and running() then
        table.insert(reasonRow, ui.button({
            text = noctalia.tr("panel.resume"),
            variant = "ghost",
            controlSize = "sm",
            fontSize = 11,
            onClick = function()
                -- In mirrored mode a pick covers every display, so resuming
                -- does too; separately run displays resume one at a time.
                send("schedule-follow", nil, if perDisplay() then connector else nil)
            end,
        }))
    end
    local glyph, line, lineColor = playbackLine(display)
    local titleRow = {
        ui.label({ text = name, fontSize = 13, fontWeight = "bold", maxLines = 1, flexGrow = 1 }),
    }
    if label ~= "" then
        table.insert(titleRow, ui.label({ text = label, fontSize = 11, color = "on_surface_variant" }))
    end
    return ui.row({
        key = "card-" .. connector,
        gap = 10,
        align = "center",
        padding = 8,
        radius = 10,
        fill = CARD_FILL,
        border = if selected then "primary" else nil,
        borderWidth = if selected then 1 else nil,
        opacity = if stale() then 0.55 else 1,
        -- Choosing a card points the transport at that display.
        onClick = if perDisplay()
            then function()
                scope = if scope == connector then "all" else connector
                render()
            end
            else nil,
    }, {
        thumbnail(tostring(display.image or ""), THUMB_WIDTH, THUMB_HEIGHT, 6, "photo"),
        ui.column({ gap = 1, flexGrow = 1 }, {
            ui.row({ gap = 6, align = "center" }, titleRow),
            ui.row({ gap = 4, align = "center" }, reasonRow),
            ui.row({ gap = 4, align = "center" }, {
                ui.glyph({ name = glyph, size = 12, color = lineColor }),
                ui.label({ text = line, fontSize = 11, color = lineColor, maxLines = 1, flexGrow = 1 }),
            }),
        }),
    })
end

-- A placeholder card for states that have no display to describe.
local function messageCard(glyph, title, subtitle)
    return ui.row({ gap = 10, align = "center", padding = 8, radius = 10, fill = CARD_FILL }, {
        ui.column({
            width = THUMB_WIDTH,
            height = THUMB_HEIGHT,
            radius = 6,
            fill = CARD_FILL,
            align = "center",
            justify = "center",
        }, {
            ui.glyph({ name = glyph, size = 20, color = "on_surface_variant" }),
        }),
        ui.column({ gap = 2, flexGrow = 1 }, {
            ui.label({ text = title, fontSize = 13, fontWeight = "bold", maxLines = 1 }),
            ui.label({ text = subtitle, fontSize = 11, color = "on_surface_variant", maxLines = 2 }),
        }),
    })
end

local function cards()
    if starting() then
        return { messageCard("loader", noctalia.tr("panel.card.starting"), noctalia.tr("panel.card.last_stays")) }
    end
    local list = displays()
    if not running() and not stale() then
        return { messageCard("photo-off", noctalia.tr("panel.card.stopped"), noctalia.tr("panel.card.last_stays")) }
    end
    if #list == 0 then
        return { messageCard("photo", noctalia.tr("panel.card.nothing"), noctalia.tr("panel.card.nothing_detail")) }
    end
    local result = {}
    local mirrored = field("displayMode") ~= "independent"
    if mirrored then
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
        ui.glyph({ name = spec.glyph, size = 16, color = spec.tone or "on_surface_variant" }),
        ui.label({ text = spec.message, fontSize = 12, maxLines = 2, flexGrow = 1 }),
        ui.button({ text = spec.action, controlSize = "sm", variant = "outline", onClick = spec.run }),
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
            text = noctalia.tr("panel.scope.all"),
            controlSize = "sm",
            selected = scope == "all",
            flexGrow = 1,
            onClick = function()
                scope = "all"
                render()
            end,
        }),
    }
    for _, display in ipairs(displays()) do
        local connector = tostring(display.connector or "")
        table.insert(buttons, ui.button({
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
    return ui.row({ gap = 4 }, buttons)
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

local function transportRow()
    local live = running()
    local playback, shuffleOn, cycleOn = scopedModes()
    local play
    if not live then
        play = ui.button({
            glyph = "player-play",
            variant = "primary",
            controlSize = "lg",
            tooltip = noctalia.tr("panel.transport.start"),
            enabled = not starting(),
            onClick = function()
                send("launch", nil)
            end,
        })
    elseif playback == "playing" then
        play = ui.button({
            glyph = "player-pause",
            variant = "primary",
            controlSize = "lg",
            tooltip = noctalia.tr("panel.transport.pause"),
            onClick = function()
                act("pause")
            end,
        })
    else
        play = ui.button({
            glyph = "player-play",
            variant = "primary",
            controlSize = "lg",
            -- Explicit play, never toggle: a half-paused pair must not flip
            -- into its inverse.
            tooltip = noctalia.tr(if playback == "mixed" then "panel.transport.play_all" else "panel.transport.resume"),
            onClick = function()
                act("play")
            end,
        })
    end
    return ui.row({ gap = 6, align = "center", justify = "center" }, {
        ui.button({
            glyph = "arrows-shuffle",
            variant = "ghost",
            selected = shuffleOn,
            tooltip = noctalia.tr("panel.transport.shuffle"),
            enabled = live,
            onClick = function()
                act("shuffle", if shuffleOn then "off" else "on")
            end,
        }),
        ui.button({
            glyph = "player-skip-back",
            variant = "ghost",
            tooltip = noctalia.tr("panel.transport.previous"),
            enabled = live,
            onClick = function()
                act("previous")
            end,
        }),
        play,
        ui.button({
            glyph = "player-skip-forward",
            variant = "ghost",
            tooltip = noctalia.tr("panel.transport.next"),
            enabled = live,
            onClick = function()
                act("next")
            end,
        }),
        ui.button({
            glyph = "repeat",
            variant = "ghost",
            selected = cycleOn,
            tooltip = noctalia.tr("panel.transport.change_automatically"),
            enabled = live,
            onClick = function()
                act("cycle", if cycleOn then "off" else "on")
            end,
        }),
        ui.button({
            glyph = "dots",
            variant = "ghost",
            selected = moreOpen,
            tooltip = noctalia.tr("panel.transport.more"),
            enabled = live,
            onClick = function()
                moreOpen = not moreOpen
                render()
            end,
        }),
    })
end

-- The ⋯ actions, shown inline: panel context menus open only on right-click.
local function moreActions()
    local playback = scopedModes()
    local items = {
        ui.button({
            text = noctalia.tr("panel.more.random"),
            glyph = "dice",
            variant = "ghost",
            controlSize = "sm",
            contentAlign = "start",
            onClick = function()
                act("random")
            end,
        }),
        ui.button({
            text = noctalia.tr("panel.more.stop"),
            glyph = "player-stop",
            variant = "ghost",
            controlSize = "sm",
            contentAlign = "start",
            enabled = playback ~= "stopped",
            onClick = function()
                act("stop")
            end,
        }),
    }
    if field("cycleSource") == "manual" or field("cycleSource") == "mixed"
        or field("shuffleSource") == "manual" or field("shuffleSource") == "mixed" then
        table.insert(items, ui.button({
            text = noctalia.tr("panel.more.app_defaults"),
            glyph = "restore",
            variant = "ghost",
            controlSize = "sm",
            contentAlign = "start",
            onClick = function()
                act("cycle", "default")
                act("shuffle", "default")
            end,
        }))
    end
    return ui.column({ gap = 2 }, items)
end

local function playlistRows()
    local rows = {}
    local list = playlists()
    if #list == 0 then
        table.insert(rows, ui.label({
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
        local cover = tostring(playlist.cover or "")
        local children = {}
        if cover ~= "" and noctalia.fileExists(cover) then
            table.insert(children, ui.image({
                path = cover,
                width = COVER_SIZE,
                height = COVER_SIZE,
                radius = 6,
                fit = "cover",
            }))
        end
        table.insert(children, ui.button({
            text = tostring(playlist.name or ""),
            glyph = if #children == 0 then "playlist" else nil,
            variant = "ghost",
            contentAlign = "start",
            selected = #onScreen > 0,
            enabled = live,
            flexGrow = 1,
            onClick = function()
                act("playlist-use", id)
            end,
        }))
        if separate and #onScreen > 0 then
            table.insert(children, ui.label({
                text = table.concat(onScreen, ", "),
                fontSize = 11,
                color = "primary",
                maxLines = 1,
            }))
        end
        table.insert(children, ui.label({
            text = tostring(playlist.entries or 0),
            fontSize = 11,
            color = "on_surface_variant",
        }))
        table.insert(rows, ui.row({ key = "playlist-" .. id, gap = 8, align = "center" }, children))
    end
    return rows
end

local function header()
    local live = running()
    return ui.row({ gap = 8, align = "center", paddingH = 12, paddingV = 8 }, {
        ui.glyph({
            name = if live then "library-photo" else "photo-off",
            size = 20,
            color = if live then "primary" else "on_surface_variant",
        }),
        ui.column({ gap = 1, flexGrow = 1 }, {
            ui.label({ text = noctalia.tr("panel.title"), fontSize = 14, fontWeight = "bold" }),
            ui.label({ text = summary(), fontSize = 11, color = "on_surface_variant", maxLines = 1 }),
        }),
        ui.button({
            glyph = "external-link",
            variant = "ghost",
            tooltip = noctalia.tr("panel.open_app"),
            onClick = function()
                openApp(nil, nil)
            end,
        }),
        ui.button({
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
    return ui.row({ gap = 2, paddingH = 8, paddingV = 6 }, links)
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
        ui.scroll({ flexGrow = 1, gap = 8, paddingH = 12, paddingV = 4 }, body),
        ui.separator({}),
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
    -- once instead of rebuilding the full playlist list twice.
    if not running() then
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
