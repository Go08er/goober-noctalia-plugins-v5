--!nonstrict
-- Can I update, and if not yet, what is left? Two bars, what they say in
-- words, and three jobs.

local bar = require("./lib/bar.luau")
local jobs = require("./lib/jobs.luau")
local words = require("./lib/words.luau")

local STATUS_KEY = "hue_status"
local WIDTH = 394
local QUIET, FAINT = "on_surface/0.78", "on_surface/0.2"

local status = words.NOTHING_YET
local open = false
local askedAt = nil -- until the service answers
local glides = {}

local function quiet(text, props)
    props.text, props.fontSize, props.color = text, props.fontSize or 13, props.color or QUIET
    return ui.label(props)
end

-- What is left, what failed, or a check mark.
local function right(part, color)
    local text
    if part.failed > 0 then
        text = noctalia.tr("panel.failed", { count = words.number(part.failed) })
    elseif part.left == 0 then
        return ui.glyph({ key = "check", name = "check", size = 18, color = color, translateY = -2 })
    elseif part.left ~= nil then
        text = noctalia.tr("panel.left", { count = words.number(part.left) })
    end
    return ui.label({ key = "right", text = text or "", fontSize = 14, fontWeight = "bold" })
end

local function section(name, part, count, height)
    local look = { done = if status.offline then "on_surface/0.5" else "primary", left = FAINT, failed = "error" }
    local graph, moving = bar.draw(part, { width = WIDTH, height = height, gap = 6 }, look, glides[name])
    return ui.column({ key = name, gap = 7 }, {
        ui.row({ key = "words", gap = 6, align = "end", height = 20 }, {
            ui.label({ text = noctalia.tr("panel." .. name), fontSize = 14, fontWeight = "bold" }),
            quiet(count, { fontSize = 12, flexGrow = 1, maxLines = 1, translateY = -1 }),
            right(part, look.done),
        }),
        graph,
    }),
        moving
end

local function job(one, onClick)
    local ready = one == jobs.UPDATE and status.ready
    -- Quieter, but it still works: the user's command may update more than NixOS.
    local idle = one == jobs.UPDATE and not status.ready
    return ui.row({
        key = one.name,
        flexGrow = 1,
        radius = 8,
        fill = if ready then "surface/0" elseif idle then "on_surface/0.04" else "on_surface/0.08",
    }, {
        ui.button({
            text = noctalia.tr("jobs." .. one.name),
            glyph = one.glyph,
            height = 38,
            flexGrow = 1,
            opacity = if idle then 0.8 else 1,
            variant = if ready then "primary" else "ghost",
            onClick = onClick,
            tooltip = jobs.describe(one, status),
        }),
    })
end

local function small(glyph, tooltip, onClick, enabled)
    return ui.button({
        glyph = glyph,
        tooltip = tooltip,
        onClick = onClick,
        enabled = enabled,
        variant = "ghost",
        controlSize = "sm",
        glyphSize = 17,
    })
end

local function render()
    local title, more = words.headline(status)
    local checked = words.checkedLine(status)
    local again = noctalia.tr("panel.again") .. (if checked ~= nil then " " .. checked else "")
    local blocking, blockingMoves =
        section("blocking", status.blocking, words.count(status.blocking, noctalia.tr("count.passed")), 14)
    local others, othersMove =
        section("others", status.others, words.count(status.others, noctalia.tr("count.finished")), 7)
    panel.render(ui.column({ gap = 14, flexGrow = 1, justify = "space_between" }, {
        ui.column({ gap = 0 }, {
            ui.row({ align = "center" }, {
                ui.label({ text = title, fontSize = 22, fontWeight = "bold", flexGrow = 1, maxLines = 1 }),
                small("refresh", again, "onRefresh", not status.loading),
                small("external-link", noctalia.tr("panel.open_hydra"), "onOpenHydra"),
                small("settings", noctalia.tr("panel.settings"), "onOpenSettings"),
            }),
            quiet(more, { maxLines = 1, maxWidth = WIDTH, color = "on_surface/0.92" }),
        }),
        blocking,
        others,
        ui.row({ gap = 8 }, {
            job(jobs.UPDATE, "onUpdate"),
            job(jobs.CLEAN, "onClean"),
            job(jobs.OPTIMIZE, "onOptimize"),
        }),
    }))
    panel.setNeedsFrameTick(blockingMoves or othersMove)
end

local function send(action)
    noctalia.state.set("hydra_command", action)
end

function onRefresh()
    send("refresh")
end

function onOpenHydra()
    panel.close()
    send("open")
end

function onOpenSettings()
    panel.close()
    noctalia.openSettings()
end

function onUpdate()
    panel.close()
    jobs.run(jobs.UPDATE)
end

function onClean()
    panel.close()
    jobs.run(jobs.CLEAN)
end

function onOptimize()
    panel.close()
    jobs.run(jobs.OPTIMIZE)
end

function onFrameTick()
    render()
end

function update() -- once a second, until the service answers
    if askedAt ~= nil and os.clock() - askedAt >= words.SILENT_SECONDS then
        askedAt = nil
        noctalia.state.set(STATUS_KEY, words.SILENT) -- the widget's tooltip says so too
    end
end

function onOpen()
    open = true
    glides = { blocking = bar.glide(), others = bar.glide() }
    status = words.mine(noctalia.state.get(STATUS_KEY)) or words.NOTHING_YET
    askedAt = os.clock()
    panel.setWantsSecondTicks(true)
    render()
    send("status") -- the installed version can have changed
end

function onClose()
    open, askedAt = false, nil
end

noctalia.state.watch(STATUS_KEY, function(new)
    if words.mine(new) == nil then
        return
    end
    status, askedAt = new, nil
    panel.setWantsSecondTicks(false)
    if open then
        render()
    end
end)
