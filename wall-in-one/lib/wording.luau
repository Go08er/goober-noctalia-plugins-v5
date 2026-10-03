--!nonstrict
-- The app's player-bar wording, shared by the panel and the bar widget so
-- both say "Frog day · from schedule until 18:00" the same way.

local M = {}

local ROUTE_KEYS = {
    manual = "reason.manual",
    schedule = "reason.schedule",
    assignment = "reason.assignment",
    default = "reason.default",
}

-- "Frog day · from schedule until 18:00", "Frog night · your pick". A route
-- the runtime did not name gets no reason at all, never a guessed one.
function M.reasonText(display)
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

return M
