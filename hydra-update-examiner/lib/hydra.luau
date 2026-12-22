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

local BUILD_STATUS = {
    [0] = "succeeded",
    [1] = "failed",
    [2] = "dependency_failed",
    [3] = "aborted",
    [4] = "canceled",
    [6] = "failed_with_output",
    [7] = "timed_out",
    [9] = "aborted",
    [10] = "log_limit_exceeded",
    [11] = "output_limit_exceeded",
}

local M = {}

-- A time in the future means the clock was set back since: that is due too.
local function due(at, age, now)
    return at == nil or now < at or now - at >= age
end

local function percent(value)
    return tonumber(string.format("%.0f", value))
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

local function listUrl(channel)
    local project, jobset = source(channel)
    return `{HYDRA}/jobset/{project}/{jobset}/evals`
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
            startedAt = tonumber(row:match('data%-timestamp="(%d+)"')),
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
    local status = if finished
        then BUILD_STATUS[build.buildstatus] or "failed"
        elseif (tonumber(build.starttime) or 0) > 0 then "running"
        else "queued"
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

-- Close to the end, or already failed: worth asking about more often.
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
        elseif gate.finished and not force then
            if gate.parts ~= nil or (tries.parts or 0) >= MAX_TRIES or not due(tries.partsAt, 15 * MINUTE, now) then
                return finish()
            end
        elseif gate.parts ~= nil and not force then
            if not due(gate.parts.checkedAt, if hot(entry, threshold) then 15 * MINUTE else 6 * HOUR, now) then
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
            read.checkedAt = now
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
                then { id = 0, finished = false, status = "queued" }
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
        ask(listUrl(entry.channel), "text/html", function(body)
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
        local passed = entry.gate ~= nil and entry.gate.status == "succeeded" and not M.published(entry)
        if settled and not force and not due(entry.channelCheckedAt, if passed then MINUTE else 6 * HOUR, now) then
            return evaluation()
        end
        ask(`https://channels.nixos.org/{name}/git-revision`, nil, function(body, status)
            if status == 404 and names[index + 1] ~= nil then
                return revision(index + 1)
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

-- What an entry means: the state, how ready the next update is, and the facts
-- behind it. `detail` and `gateStatus` are translation keys.
function M.read(entry, threshold)
    local evaluation, gate = entry.evaluation, entry.gate
    local project, jobset, job = source(entry.channel)
    local finished = evaluation.succeeded + evaluation.failed
    local total = finished + evaluation.queued
    local progress = finished / total * 100
    local health = percent(math.max(0, progress - math.min(30, evaluation.failed / total * 400)))
    local parts = gate ~= nil and gate.parts or nil
    local gateScore = nil
    if parts ~= nil and parts.total > 0 then
        local done = (parts.total - #parts.waiting) / parts.total * 100
        gateScore = percent(math.max(0, done - math.min(45, #parts.failed / parts.total * 800)))
    end

    local state, detail, readiness = "running", "gate_unresolved", math.min(70, health)
    if M.published(entry) then
        state, detail, readiness = "launched", "launched", 100
    elseif parts ~= nil and #parts.failed > 0 then
        state, detail, readiness = "stalled", "blocked_constituents", math.min(85, gateScore)
    elseif gate ~= nil and blocked(gate) then
        state, readiness = "stalled", math.min(85, gateScore or health)
        detail = if gateScore ~= nil then "blocked_status_failures" else "blocked_status"
    elseif gate ~= nil and gate.status == "succeeded" then
        if evaluation.queued == 0 then
            detail, readiness = "imminent", 100
        else
            detail, readiness = "close_draining", math.min(99, percent(progress))
        end
    elseif gateScore ~= nil then
        detail, readiness = "waiting_gate", percent(math.min(98, gateScore * 0.7 + percent(progress) * 0.3))
    end
    if state == "running" and readiness >= threshold then
        state = "close"
    end

    local revision = candidateRevision(entry)
    return {
        state = state,
        detail = detail,
        readiness = readiness,
        channel = entry.channel,
        project = project,
        jobset = jobset,
        url = listUrl(entry.channel),
        observedAt = entry.observedAt,
        evalId = evaluation.id,
        evalStartedAt = evaluation.startedAt,
        evalRevision = if revision ~= nil then revision:sub(1, 12) else nil,
        channelRevision = entry.channelRevision:sub(1, 12),
        total = total,
        failed = evaluation.failed,
        pending = evaluation.queued,
        progress = string.format("%.1f", progress),
        gate = job,
        gateStatus = if gate ~= nil then gate.status else "not_used",
        gateBuild = if gate ~= nil and gate.id > 0 then gate.id else nil,
        gateTotal = if parts ~= nil then parts.total else nil,
        gateFailed = if parts ~= nil then parts.failed else nil,
        gateWaiting = if parts ~= nil then parts.waiting else nil,
    }
end

return M
