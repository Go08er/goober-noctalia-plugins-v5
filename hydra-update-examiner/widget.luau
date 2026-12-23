--!nonstrict
-- HUE in the bar: the builds the update waits for next, and how many are left.

local bar = require("./lib/bar.luau")
local words = require("./lib/words.luau")

local STATUS_KEY = "hue_status"
local FRAME_MS, HOUR_MS = 16, 60 * 60 * 1000

local status = words.mine(noctalia.state.get(STATUS_KEY)) or words.NOTHING_YET
local startedAt = os.clock()
local hovered = false
local glide = bar.glide()

-- The settings of this place in the bar. A glyph can be empty.
local function look(s, part)
    if s.offline then
        return "cloud-off", "on_surface/0.6", "on_surface/0.5"
    end
    local name = if s.situation == "ready"
        then "launched"
        elseif part.failed > 0 or s.situation == "blocked" or s.situation == "no_channel" then "stalled"
        elseif s.close then "close"
        else "running"
    local color = noctalia.getConfig(name .. "_color")
    -- What is done keeps its color when something else failed.
    return noctalia.getConfig(name .. "_glyph"),
        color,
        if name == "stalled" then noctalia.getConfig("running_color") else color
end

local function render()
    local s = status
    -- The blockers, then the other builds: always what the update waits for next.
    local part = if s.blocking.left == 0 and s.blocking.failed == 0 then s.others else s.blocking
    local glyph, color, done = look(s, part)
    local vertical = barWidget.isVertical()
    local size = if vertical then { width = 22, height = 5, gap = 4 } else { width = 32, height = 6, gap = 5 }
    local graph, moving =
        bar.draw(part, size, { done = done, left = "on_surface/0.3", failed = color, hollow = true }, glide)

    local nodes = { graph }
    if glyph ~= "" then
        table.insert(nodes, ui.glyph({ key = "sign", name = glyph, color = color }))
    end
    local mode = noctalia.getConfig("display_mode")
    local counts = s.situation ~= "ready" and not s.offline and part.failed == 0 and (part.left or 0) > 0
    if counts and (mode == "always" or mode == "on_hover" and hovered) then
        -- Four characters are as wide as a vertical bar allows.
        local fontSize = if vertical then 10 else nil
        table.insert(nodes, ui.label({ key = "left", text = words.short(part.left), fontSize = fontSize }))
    end
    barWidget.render(
        (if vertical then ui.column else ui.row)({ gap = if vertical then 3 else 6, align = "center" }, nodes)
    )
    barWidget.setTooltip(words.tooltip(s))
    noctalia.setUpdateInterval(if moving then FRAME_MS else HOUR_MS)
end

noctalia.state.watch(STATUS_KEY, function(new)
    status = words.mine(new) or status
    render()
end)

function update()
    render()
end

function onHover(entered)
    hovered = entered == true
    if status == words.NOTHING_YET and os.clock() - startedAt >= words.SILENT_SECONDS then
        status = words.SILENT
    end
    render()
end

render()
