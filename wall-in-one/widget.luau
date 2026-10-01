--!nonstrict
-- Bar client. Presentation only: every configured click opens the same
-- controls panel, and the singleton service owns every call to the app.

local STATE_KEY = "wall_in_one_state"
local MENU_KEY = "wall_in_one_menu"
local MAX_TEXT = 22

local ROUTE_KEYS = {
    manual = "reason.manual",
    schedule = "reason.schedule",
    assignment = "reason.assignment",
    default = "reason.default",
}

local state = nil
local menu = nil
local hovered = false

local function widgetCfg(key)
    return noctalia.getConfig(key)
end

local function glyphCfg(key, fallback)
    local value = widgetCfg(key)
    if type(value) == "string" and string.find(value, "%S") ~= nil then
        return value
    end
    return fallback
end

local function running()
    return type(state) == "table" and state.running == true
end

local function starting()
    return type(state) == "table" and state.launching == true
end

local function shorten(value)
    local length = utf8.len(value)
    if length == nil or length <= MAX_TEXT then
        return value
    end
    -- Cut on a codepoint boundary; a filename is arbitrary UTF-8.
    local cut = utf8.offset(value, MAX_TEXT + 1)
    return if cut == nil then value else string.sub(value, 1, cut - 1) .. "…"
end

local function presentation()
    if type(state) == "table" and state.stale == true then
        return glyphCfg("glyph", "library-photo"), "on_surface_variant"
    end
    if not running() then
        return glyphCfg("stopped_glyph", "photo-off"), widgetCfg("stopped_color")
    end
    return glyphCfg("glyph", "library-photo"), widgetCfg("color")
end

-- Same wording as the panel: "Frog day · from schedule until 18:00".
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

local function displays()
    return if type(menu) == "table" and type(menu.displays) == "table" then menu.displays else {}
end

-- The names on screen and one shared reason, or one line per display when
-- the reasons differ, so a mixed pair never reads as "following schedule".
local function nowLines()
    local list = displays()
    if #list == 0 then
        local showing = tostring(state.showing or "")
        return { if showing ~= "" then showing else noctalia.tr("widget.nothing_applied") }
    end
    local first = reasonText(list[1])
    local same = true
    for index = 2, #list do
        if reasonText(list[index]) ~= first then
            same = false
        end
    end
    if same then
        local showing = tostring(state.showing or "")
        return { if showing ~= "" then showing else noctalia.tr("widget.nothing_applied"), first }
    end
    local lines = { noctalia.tr("panel.summary.different") }
    for _, display in ipairs(list) do
        table.insert(lines, noctalia.tr("widget.display_line", {
            display = tostring(display.connector or ""),
            name = tostring(display.name or ""),
            reason = reasonText(display),
        }))
    end
    return lines
end

local function tooltip()
    if type(state) == "table" and state.stale == true then
        return noctalia.tr("widget.title") .. "\n" .. noctalia.tr("state.status_unavailable")
            .. (if running() then "\n" .. noctalia.tr("state.last_known") .. ": " .. tostring(state.showing or "") else "")
    end
    if not running() then
        if starting() then
            return noctalia.tr("widget.title") .. "\n" .. noctalia.tr("widget.starting")
        end
        local detail = if type(state) == "table" then tostring(state.error or "") else ""
        if detail ~= "" then
            return noctalia.tr("widget.title") .. "\n" .. detail
        end
        return noctalia.tr("widget.title") .. "\n" .. noctalia.tr("widget.stopped_hint")
    end

    local lines = { noctalia.tr("widget.title") }
    for _, line in ipairs(nowLines()) do
        table.insert(lines, line)
    end
    table.insert(lines, if state.playbackState == "stopped"
        then noctalia.tr("widget.motion_stopped")
        elseif state.playbackState == "mixed"
        then noctalia.tr("widget.mixed")
        elseif state.playbackState == "paused" or state.paused == true
        then noctalia.tr("widget.paused")
        else noctalia.tr("widget.playing"))
    if state.animationsInhibited == true then
        table.insert(lines, noctalia.tr(if state.animationInhibitionReason == "battery"
            then "panel.banner.battery"
            else "panel.banner.power_unknown"))
    end
    local runtimeError = tostring(state.runtimeError or "")
    if runtimeError ~= "" then
        table.insert(lines, runtimeError)
    end
    table.insert(lines, "")
    table.insert(lines, noctalia.tr("widget.gestures"))
    return table.concat(lines, "\n")
end

local function render()
    local glyph, color = presentation()

    local text = if type(state) == "table" and state.stale == true
        then noctalia.tr("widget.status_unavailable")
        elseif running()
        then shorten(tostring(state.showing or ""))
        elseif starting()
        then noctalia.tr("widget.starting")
        else noctalia.tr("widget.stopped")
    local mode = tostring(widgetCfg("display_mode") or "always")
    if mode == "icon_only" or (mode == "on_hover" and not hovered) then
        text = ""
    end

    barWidget.setGlyph(tostring(glyph))
    barWidget.setText(text)
    barWidget.setTooltip(tooltip())
    barWidget.setGlyphColor(tostring(color or "on_surface"))
    barWidget.setColor(tostring(color or "on_surface"))
end

noctalia.state.watch(STATE_KEY, function(nextState)
    state = nextState
    render()
end)
noctalia.state.watch(MENU_KEY, function(nextMenu)
    menu = nextMenu
    render()
end)
state = noctalia.state.get(STATE_KEY)
menu = noctalia.state.get(MENU_KEY)
render()

function update()
    -- The service polls; this callback only repaints on host-driven ticks.
    noctalia.setUpdateInterval(60 * 60 * 1000)
    render()
end

function onHover(entered)
    hovered = entered == true
    render()
end

function onConfigChanged()
    render()
end
