--!nonstrict
-- What the panel and the widget say in each situation.

local M = {}

-- Read when this code is loaded, so it is the version of what runs. The service
-- signs what it says with it: after an update an old one can still be running.
M.VERSION = (noctalia.readFile("plugin.toml") or ""):match('\nversion = "(%d+%.%d+%.%d+)"\n')

-- What there is before the service has said anything, and if it never does.
M.NOTHING_YET = { situation = "checking", blocking = { failed = 0, names = {} }, others = { failed = 0, names = {} } }
M.SILENT = table.clone(M.NOTHING_YET)
M.SILENT.situation, M.SILENT.hue = "silent", M.VERSION
M.SILENT_SECONDS = 4 -- the service answers at once, also while it checks

-- What the service says, unless it is another version's.
function M.mine(status)
    return if status ~= nil and status.hue == M.VERSION then status else nil
end

function M.number(count) -- 160,531
    local text = tostring(count):reverse():gsub("(%d%d%d)", "%1,"):reverse()
    return (text:gsub("^,", ""))
end

-- 6.2k and 160k, for the bar only. Never rounded up, so nothing looks further
-- along than it is.
function M.short(count)
    if count < 1000 then
        return tostring(count)
    elseif count < 10000 then
        return `{count // 100 / 10}k`
    end
    return `{count // 1000}k`
end

-- Names, as many as fit into `room` letters: "a, b ×2, c and 12 more".
function M.names(list, room)
    local text, rest = "", 0
    for _, one in list do
        rest += one.count
    end
    for i, one in list do
        local name = if one.count > 1 then `{one.name} ×{one.count}` else one.name
        if i > 1 and #text + #name > room then
            return noctalia.tr("names.more", { names = text, count = rest })
        elseif i > 1 and i == #list then
            return noctalia.tr("names.last", { names = text, name = name })
        end
        text ..= (if i > 1 then ", " else "") .. name
        rest -= one.count
    end
    return text
end

local function checked(s)
    return noctalia.tr(
        if s.day ~= nil then "checked.earlier" else "checked.today",
        { day = s.day or "", time = s.time }
    )
end

-- The one thing to know, and the line under it.
function M.headline(s)
    local situation, blockers = s.situation, s.blocking
    if s.offline then
        local known = s.time ~= nil
        return noctalia.tr("headline.offline"),
            if known then noctalia.tr("detail.offline", { checked = checked(s) }) else noctalia.tr("detail.unreached")
    elseif situation == "failed" then
        return noctalia.trp("headline.failed", blockers.failed),
            noctalia.tr("detail.failed", { names = M.names(blockers.names, 30) })
    elseif situation == "waiting" then
        return noctalia.trp("headline.waiting", blockers.left), M.names(blockers.names, 46)
    elseif situation == "blocked" then
        return noctalia.trp("headline.failed", 1), noctalia.tr("detail.blocked")
    elseif situation == "passed" then
        return noctalia.tr("headline.passed"), noctalia.tr("detail.passed")
    elseif situation == "leaving" then
        return noctalia.tr("headline.passed"), noctalia.tr("detail.leaving")
    elseif situation == "ready" then
        return noctalia.tr("headline.ready"), noctalia.tr("detail.ready")
    elseif situation == "checking" then
        return noctalia.tr("headline.checking"), noctalia.tr("detail.checking")
    elseif situation == "silent" then
        return noctalia.tr("headline.silent"), noctalia.tr("detail.silent")
    elseif situation == "no_channel" then
        return noctalia.tr("headline.no_channel"), noctalia.tr("detail.no_channel")
    end
    local title = noctalia.tr(if s.ready == nil then "headline.unknown" else "headline.current")
    if situation == "begun" then
        return title, noctalia.tr("detail.begun")
    elseif situation == "building" then
        return title, noctalia.tr("detail.building")
    end
    return title, noctalia.tr("detail.nothing")
end

-- "204 of 207", or what is known without the numbers. Nothing beside a bar that
-- stands for fewer builds than there are: 157,000 of 158,000 isn't four fifths.
function M.count(part, all)
    if part.total ~= nil and part.scale < part.total then
        return if part.left == 0 and part.failed == 0 then all else ""
    elseif part.total ~= nil then
        return noctalia.tr("count.of", { done = M.number(part.done), total = M.number(part.total) })
    elseif part.left == 0 then
        return all
    end
    return if part.left == nil then noctalia.tr("count.unknown") else ""
end

-- The details behind it all, for tooltips only.
function M.checkedLine(s)
    return if s.time ~= nil then noctalia.tr("tooltip.checked", { checked = checked(s) }) else nil
end

function M.installedLine(s)
    return noctalia.tr("tooltip.installed", { version = s.version or noctalia.tr("count.unknown") })
end

local function progress(name, part, all)
    if part.total ~= nil then
        local numbers = { done = M.number(part.done), total = M.number(part.total) }
        return noctalia.tr("tooltip." .. name, numbers)
    end
    local known = if (part.left or 0) > 0
        then noctalia.tr("panel.left", { count = M.number(part.left) })
        else M.count(part, all)
    return noctalia.tr("panel." .. name) .. ": " .. known
end

function M.tooltip(s)
    local title, more = M.headline(s)
    local lines = { title, more }
    if s.channel ~= nil then
        table.insert(lines, progress("blocking", s.blocking, noctalia.tr("count.passed")))
        table.insert(lines, progress("others", s.others, noctalia.tr("count.finished")))
        table.insert(lines, "")
        table.insert(lines, noctalia.tr("tooltip.channel", { channel = s.channel }))
    end
    if s.situation ~= "silent" then
        table.insert(lines, M.installedLine(s))
    end
    table.insert(lines, M.checkedLine(s))
    table.insert(lines, s.problem)
    return table.concat(lines, "\n")
end

return M
