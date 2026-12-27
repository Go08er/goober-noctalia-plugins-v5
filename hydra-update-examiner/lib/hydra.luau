--!nonstrict
-- What Hydra says about a channel, when to ask it again, and what it means.
--
-- An entry is everything known about one channel: a plain table the service
-- keeps and saves as JSON. The tables inside it are replaced, never changed,
-- so a check that fails half way leaves the previous entry whole. `tries` is
-- the exception: an attempt counts even when the check around it fails.

local HYDRA = "https://hydra.nixos.org"
local MINUTE, HOUR, DAY = 60, 3600, 86400
local MAX_TRIES = 3

local M = {}

-- A time in the future means the clock was set back since: that is due too.
local function due(at, age, now)
    return at == nil or now < at or now - at >= age
end

-- The channels a name can stand for, most likely first: a stable alias means
-- the release of May or November, or the one before until that one exists.
local function candidates(name, year, month)
    local small = name:match("^nixos%-stable(.*)$")
    if small ~= "" and small ~= "-small" then
        return { name }
    end
    local half = if month >= 5 and month < 11 then 5 else 11
    if month < 5 then
        year -= 1
    end
    local names = {}
    for _ = 1, 3 do
        table.insert(names, string.format("nixos-%02d.%02d%s", year % 100, half, small))
        half = 16 - half
        if half == 11 then
            year -= 1
        end
    end
    return names
end

-- The Hydra project and jobset that feed a channel, and the job it waits for.
local function source(channel)
    if channel == "nixpkgs-unstable" then
        return "nixpkgs", "unstable", "unstable"
    end
    local release = channel:match("^nixos%-(.+)$") or ""
    if release == "unstable" or release == "unstable-small" then
        return "nixos", release, "tested"
    elseif release:match("^%d%d%.%d%d$") or release:match("^%d%d%.%d%d%-small$") then
        return "nixos", "release-" .. release, "tested"
    end
    return nil
end

function M.listUrl(channel)
    local project, jobset = source(channel)
    return `{HYDRA}/jobset/{project}/{jobset}/evals`
end

-- When every evaluation in the list began, by revision. Noctalia looks at its
-- time limit at each step of a pattern, which makes one over the whole page
-- 200 times slower than it is elsewhere: only plain searches here.
local function began(html)
    local TIME, REVISION = 'data-timestamp="', "copyToClipboard('"
    local times = {}
    local at = html:find(TIME, 1, true)
    while at ~= nil do
        local from = html:find(REVISION, at, true)
        if from == nil then
            break
        end
        from += #REVISION
        times[html:sub(from, from + 39)] = tonumber(html:sub(at + #TIME, at + #TIME + 9))
        at = html:find(TIME, from, true)
    end
    return times
end

-- The first row of a jobset's evaluation list: its number, revision and job
-- counts. A count Hydra leaves out is zero; one that is not a number makes
-- the row unusable, and only the number is returned.
local function newestEvaluation(html)
    local first = html:find("<tbody", 1, true) or 1
    local row = html:sub(first, html:find("</tr>", first, true) or #html)
    local id = tonumber(row:match("/eval/(%d+)"))
    if id == nil then
        return nil
    end
    local counts = { success = 0, danger = 0, secondary = 0 }
    for kind, text in row:gmatch("badge%-(%a+)[\"']>%s*([^<]*)") do
        if counts[kind] ~= nil and text ~= "" then
            local count = tonumber(text:match("^(%d+)%s*$"))
            if count == nil then
                return id, nil
            end
            counts[kind] = count
        end
    end
    if counts.success + counts.danger + counts.secondary == 0 then
        return id, nil
    end
    return id,
        {
            id = id,
            revision = row:match("nixpkgs.-copyToClipboard%('(" .. string.rep("%x", 40) .. ")'"),
            began = began(html),
            succeeded = counts.success,
            failed = counts.danger,
            queued = counts.secondary,
        }
end

local function readBuild(build)
    if type(build) ~= "table" or type(build.id) ~= "number" then
        return nil
    end
    -- Hydra documents `finished` as a boolean and sends a number.
    local finished = build.finished == 1 or build.finished == true
    if finished and type(build.buildstatus) ~= "number" then
        return nil
    end
    local status = if not finished then "waiting" elseif build.buildstatus == 0 then "succeeded" else "failed"
    return { id = build.id, finished = finished, status = status }
end

local function readGate(body)
    local build = noctalia.json.decode(body)
    local gate = readBuild(build)
    if gate ~= nil then
        gate.revision = tostring(build.nixname or ""):match("%.(" .. string.rep("%x", 12) .. ")")
    end
    return gate
end

-- The builds the gate is made of: how many, and which failed or still wait.
local function readParts(body)
    local builds = noctalia.json.decode(body)
    if type(builds) ~= "table" then
        return nil
    end
    local parts = { total = #builds, failed = {}, waiting = {} }
    for _, one in builds do
        local build = readBuild(one)
        if build == nil then
            return nil
        elseif build.status ~= "succeeded" then
            local list = if build.finished then parts.failed else parts.waiting
            table.insert(list, { id = build.id, job = tostring(one.job or "") })
        end
    end
    return parts
end

local function blocked(gate)
    return gate.finished and gate.status ~= "succeeded"
end

-- The share of a bar that is done, and how many builds it stands for: the last
-- `bound` at most. Hydra takes over nearly all of the 160,000 from the
-- evaluation before, so a bar for all of them would hardly move.
local function reached(left, total, bound)
    local scale = math.max(math.min(total, bound), 1)
    return math.max(scale - left, 0) / scale, scale
end

-- Close to the end, or already failed: worth asking about more often. This
-- counts all builds and not only the bar's: the blockers can be done while
-- thousands of others are left.
local function hot(entry, threshold)
    local evaluation = entry.evaluation
    local finished = evaluation.succeeded + evaluation.failed
    return entry.gate ~= nil and blocked(entry.gate)
        or finished * 100 >= (finished + evaluation.queued) * threshold
end

local function candidateRevision(entry)
    return entry.evaluation.revision or entry.gate ~= nil and entry.gate.revision or nil
end

function M.published(entry)
    local revision = entry.evaluation ~= nil and candidateRevision(entry)
    return revision and entry.channelRevision:sub(1, #revision) == revision or false
end

-- Bring an entry up to date with as few requests as its ages allow, one after
-- the other, then call done(entry) or done(saved, errorKey, errorParams).
-- fetch(url, accept, answer) must call answer(body or nil, httpStatus).
-- options: channel, threshold, force (ignore the ages), now, year, month.
function M.check(saved, options, fetch, done)
    local now, force, threshold = options.now, options.force, options.threshold
    if saved ~= nil and saved.configured ~= options.channel then
        saved = nil
    end
    local entry = if saved ~= nil then table.clone(saved) else { tries = {} }
    local project, jobset, job

    local function finish()
        done(entry)
    end
    local function ask(url, accept, answer)
        fetch(url, accept, function(body, status)
            entry.observedAt = now
            answer(body, status)
        end)
    end

    local function parts()
        local gate, tries = entry.gate, entry.tries
        if gate.id == 0 then
            return finish()
        end
        local queued = entry.evaluation.queued - (if gate.finished then 0 else 1)
        if gate.parts ~= nil and not force then
            local waiting = #gate.parts.waiting
            -- The gate fails with its first part, and the others go on.
            local over = gate.finished and waiting == 0
            -- More were waiting than Hydra has left, or just as many beside
            -- others: some have finished since.
            local old = waiting > queued or waiting == queued and gate.parts.othersLeft ~= 0
            local often = hot(entry, threshold) or old
            if over or not due(gate.parts.checkedAt, if often then 15 * MINUTE else 6 * HOUR, now) then
                return finish()
            end
        elseif gate.finished and not force then
            if (tries.parts or 0) >= MAX_TRIES or not due(tries.partsAt, 15 * MINUTE, now) then
                return finish()
            end
        end
        if gate.finished then
            tries.parts, tries.partsAt = (tries.parts or 0) + 1, now
        end
        ask(`{HYDRA}/build/{gate.id}/constituents`, "application/json", function(body)
            local read = if body ~= nil then readParts(body) else nil
            -- A finished gate says enough without its parts, and has some.
            if gate.finished and (read == nil or read.total == 0) then
                return finish()
            elseif read == nil then
                return done(saved, if body == nil then "constituents_failed" else "constituents_invalid", { build = gate.id })
            end
            read.checkedAt, read.othersLeft = now, queued - #read.waiting
            entry.gate = table.clone(gate)
            entry.gate.parts = read
            finish()
        end)
    end

    local function gate()
        local old, tries = entry.gate, entry.tries
        if M.published(entry) then
            return finish()
        elseif old ~= nil and not force then
            if old.finished then
                -- Hydra can restart a finished gate: look again 2, 4 and 8 hours later.
                local spacing = 2 * HOUR * 2 ^ (tries.gate or 0)
                if (tries.gate or 0) >= MAX_TRIES or not due(tries.gateAt or old.checkedAt, spacing, now) then
                    return parts()
                end
                tries.gate = (tries.gate or 0) + 1
            elseif not due(old.checkedAt, if hot(entry, threshold) then 5 * MINUTE else 2 * HOUR, now) then
                return parts()
            end
        end
        if old ~= nil and old.finished then
            tries.gateAt = now
        end
        local id = entry.evaluation.id
        ask(`{HYDRA}/eval/{id}/job/{job}`, "application/json", function(body, status)
            local new = if status == 404
                then { id = 0, finished = false, status = "waiting" }
                elseif body ~= nil then readGate(body)
                else nil
            if new == nil then
                return done(saved, if body == nil then "gate_failed" else "gate_invalid", { gate = job, eval = id })
            end
            new.checkedAt = now
            if old ~= nil and old.id == new.id and old.status == new.status then
                new.parts = old.parts
            else
                entry.tries = {}
            end
            entry.gate = new
            parts()
        end)
    end

    local function evaluation()
        local old = entry.evaluation
        local resting = old ~= nil and (M.published(entry) or entry.gate ~= nil and entry.gate.finished)
        if old ~= nil and not force and not due(old.checkedAt, if resting then 5 * MINUTE else MINUTE, now) then
            return gate()
        end
        -- The list page (30 KB) has the newest evaluation's counts and full
        -- revision. Its own page is 750 KB, the JSON list 31 MB, and
        -- latest-eval names the newest *finished* evaluation instead.
        ask(M.listUrl(entry.channel), "text/html", function(body)
            local id, new = newestEvaluation(body or "")
            if id == nil then
                return done(saved, "candidate_unavailable", { project = project, jobset = jobset })
            elseif new == nil then
                return done(saved, "eval_counts_invalid", { eval = id })
            end
            new.checkedAt = now
            if old == nil or old.id ~= id then
                entry.gate, entry.tries = nil, {}
            end
            entry.evaluation = new
            gate()
        end)
    end

    local names = candidates(options.channel, options.year, options.month)
    -- An older release stands in for a stable alias for a day at a time.
    local settled = entry.channel ~= nil and (entry.channel == names[1] or not due(entry.resolvedAt, DAY, now))
    if settled then
        names = { entry.channel }
    end

    local function revision(index)
        local name = names[index]
        project, jobset, job = source(name)
        if project == nil then
            return done(saved, "unsupported_channel", { channel = name })
        end
        -- This is the answer itself, and 40 bytes from another server than Hydra.
        if settled and not force and not due(entry.channelCheckedAt, MINUTE, now) then
            return evaluation()
        end
        ask(`https://channels.nixos.org/{name}/git-revision`, nil, function(body, status)
            if status == 404 and names[index + 1] ~= nil then
                return revision(index + 1)
            elseif status == 404 and saved == nil and #names == 1 then
                return done(nil, "unsupported_channel", { channel = name })
            end
            local found = (body or ""):match("^(%x+)%s*$")
            if found == nil or #found ~= 40 then
                local missing = status == 404 and #names > 1
                return done(saved, if missing then "stable_channel_unresolved" else "channel_revision_failed", { channel = name })
            end
            if name ~= entry.channel then
                entry = { configured = options.channel, channel = name, observedAt = now, tries = {} }
            end
            if not settled then
                entry.resolvedAt = now
            end
            entry.channelRevision, entry.channelCheckedAt = found, now
            evaluation()
        end)
    end
    revision(1)
end

local PREFIXES = { "nixos.", "nixpkgs.", "tests." }
local SYSTEMS = { ".x86_64-linux", ".aarch64-linux", ".i686-linux", ".x86_64-darwin", ".aarch64-darwin" }

-- "nixos.tests.chromium.aarch64-linux" is "chromium" to people. The same test
-- on two kinds of computers is one name, counted twice.
local function names(builds)
    local list, known = {}, {}
    for _, build in builds do
        local name = build.job
        for _, prefix in PREFIXES do
            name = if name:sub(1, #prefix) == prefix then name:sub(#prefix + 1) else name
        end
        for _, system in SYSTEMS do
            name = if name:sub(-#system) == system then name:sub(1, -#system - 1) else name
        end
        if known[name] == nil then
            known[name] = { name = name, count = 0 }
            table.insert(list, known[name])
        end
        known[name].count += 1
    end
    return list
end

-- The builds the update waits for, and the `share` of the bar that is done,
-- which stands for `scale` of them. The names are of those that failed, or of
-- the last tenth. Without `total` Hydra has not said how many there are, and
-- without `left` not how far they are.
local function blocking(entry, bound)
    local gate = entry.gate or {}
    local parts = gate.parts
    if M.published(entry) or gate.status == "succeeded" then
        local total = if parts ~= nil then parts.total else nil
        local share, scale = reached(0, total or 0, bound)
        return { total = total, scale = scale, done = total, left = 0, failed = 0, share = share, names = {} }
    elseif parts == nil or parts.total == 0 then
        return { failed = 0, names = {} }
    end
    local left, failed = #parts.waiting, #parts.failed
    local share, scale = reached(left + failed, parts.total, bound)
    return {
        total = parts.total,
        scale = scale,
        done = parts.total - left - failed,
        left = left,
        failed = failed,
        share = share,
        names = names(if failed > 0 then parts.failed elseif left * 10 <= parts.total then parts.waiting else {}),
    }
end

-- All other builds, finished or not: whether one failed holds nothing up. The
-- gate job itself belongs to neither side.
local function others(entry, blockers, bound)
    local evaluation, gate = entry.evaluation, entry.gate or {}
    local all = evaluation.succeeded + evaluation.failed + evaluation.queued
    local total = all - (blockers.total or 0) - (if gate.id == 0 then 0 else 1)
    local queued = evaluation.queued - (if gate.finished == false and gate.id ~= 0 then 1 else 0)
    -- The blockers can have been counted hours before the queue, and the gate
    -- minutes before. Unless no others were left at that time, the last of them
    -- stays until all are counted again.
    local none = gate.parts ~= nil and gate.parts.othersLeft == 0
    local least = if none or evaluation.queued == 0 then 0 else 1
    local left = math.clamp(math.max(queued - (blockers.left or 0), least), 0, total)
    -- Without the number of blockers these can't be told apart from them.
    local known = blockers.total ~= nil
    local share, scale = reached(left, total, bound)
    return {
        total = if known then total else nil,
        scale = scale,
        done = if known then total - left else nil,
        left = left,
        share = share,
        failed = 0,
        names = {},
    }
end

-- Whether the channel has moved past the installed version, which names its
-- commit and often the day: "27.05.20261216.23bf328". nil if it names none.
function M.updateReady(entry, version)
    local installed = version:match("%.(" .. string.rep("%x", 7) .. "%x*)$")
    if installed == nil then
        return nil
    elseif entry.channelRevision:sub(1, #installed) == installed then
        return false
    end
    local began = entry.evaluation.began or {}
    local installedAt, oldest = nil, math.huge
    for revision, at in began do
        oldest = math.min(oldest, at)
        if revision:sub(1, #installed) == installed then
            installedAt = at
        end
    end
    local year, month, day = version:match("%.(%d%d%d%d)(%d%d)(%d%d)%.")
    if installedAt == nil and year ~= nil then
        -- Hydra never built it; it can be from any time of that day.
        installedAt = os.time({ year = year, month = month, day = day, hour = 0 }) + DAY
    end
    -- A channel that isn't in the list has been where it is for longer.
    return installedAt == nil or installedAt < (began[entry.channelRevision] or oldest)
end

local function situation(entry, blockers, rest)
    if M.published(entry) then
        return "nothing"
    elseif blockers.failed > 0 then
        return "failed"
    elseif entry.gate ~= nil and blocked(entry.gate) then
        return "blocked"
    elseif blockers.left == 0 then
        return if rest.left > 0 then "passed" else "leaving"
    elseif blockers.left == nil then
        return "building"
    elseif #blockers.names > 0 then
        return "waiting"
    end
    return if blockers.left * 10 >= blockers.total * 9 then "begun" else "building"
end

-- What an entry means to someone with `version` installed. `close` measures as
-- the bars do: at least `threshold` percent of the last `bound` builds are done.
function M.read(entry, threshold, version, bound)
    local blockers = blocking(entry, bound)
    local rest = others(entry, blockers, bound)
    local ready = M.updateReady(entry, version)
    local evaluation = entry.evaluation
    local share = reached(evaluation.queued, evaluation.succeeded + evaluation.failed + evaluation.queued, bound)
    return {
        situation = if ready then "ready" else situation(entry, blockers, rest),
        ready = ready,
        close = share >= threshold / 100 and not M.published(entry),
        blocking = blockers,
        others = rest,
        channel = entry.channel,
    }
end

return M
