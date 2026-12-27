--!nonstrict
-- The smooth bar of the panel and the widget: a track, how much of it is done,
-- and at the far end what failed. While anything is left it stops a little
-- short of the end, so one last build among 160,000 still shows. It starts as
-- a full circle.

local GLIDE_SECONDS = 0.4

local M = {}

-- A length that glides forward to its new value and otherwise stands still.
-- It goes back at once: a bar that drains would look like an error.
-- Returns where it is now, and whether it is still on its way.
function M.glide()
    local from, to, since = nil, nil, nil
    return function(length)
        if to == nil or length < to then
            from, to, since = length, length, -GLIDE_SECONDS
        end
        local left = 1 - math.min((os.clock() - since) / GLIDE_SECONDS, 1)
        local now = to - (to - from) * left ^ 3
        if length > to then
            from, to, since, left = now, length, os.clock(), 1
        end
        return now, left > 0
    end
end

-- `look` has the colors: done, left (the track), failed, and hollow if what
-- failed is drawn as a ring.
function M.draw(part, size, look, glide)
    local width, height = size.width, size.height
    local failed = if part.failed > 0 then math.clamp(width * part.failed / part.scale, height, width) else 0
    local free = width - failed - (if part.share ~= nil and part.share < 1 then size.gap else 0)
    local done = 0
    if part.share ~= nil and free >= height then
        done = math.min(math.max(height, width * part.share), free)
    end
    local moving
    done, moving = glide(done)

    local nodes = {}
    if done > 0 then
        table.insert(
            nodes,
            ui.box({
                key = "done",
                width = math.max(height, done),
                height = height,
                radius = height / 2,
                fill = look.done,
            })
        )
    end
    table.insert(nodes, ui.spacer({ key = "left", flexGrow = 1 }))
    if failed > 0 then
        table.insert(
            nodes,
            ui.box({
                key = "failed",
                width = failed,
                height = height,
                radius = height / 2,
                fill = if look.hollow then "surface/0" else look.failed,
                border = look.failed,
                borderWidth = if look.hollow then height / 4 else 0,
            })
        )
    end
    return ui.row(
        { key = "bar", width = width, height = height, radius = height / 2, fill = look.left, gap = 0 },
        nodes
    ),
        moving
end

return M
