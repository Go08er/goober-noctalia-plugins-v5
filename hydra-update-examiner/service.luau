--!nonstrict
-- The one place HUE asks Hydra from. It decides when to check, keeps the last
-- answer on disk, and publishes what every widget and panel shows.

local hydra = require("./lib/hydra.luau")

local STATUS_KEY = "hydra_status"
local COMMAND_KEY = "hydra_command"
local READY_KEY = "hydra_service_ready"
local STATUS_PROTOCOL = 3
local SAVED_FORMAT = 1
local REFRESH_COOLDOWN_SECONDS = 30
-- Each failed automatic check in a row doubles the wait, up to an hour and
-- never below the chosen interval. Only checks the host's timer starts count
-- when they fail; any check that succeeds returns to the interval.
local MAX_BACKOFF_SECONDS = 3600
local MAX_COUNTED_FAILURES = 16

local VERSION = (noctalia.readFile("plugin.toml") or ""):match('\nversion = "(%d+%.%d+%.%d+)"\n')
local USER_AGENT = "User-Agent: hydra-update-examiner"
    .. (if VERSION ~= nil then "/" .. VERSION else "")
    .. " (+https://github.com/Go08er/goober-noctalia-plugins-v5)"

local entry = nil -- what lib/hydra.luau knows about the channel
local problem = nil -- why the latest check failed, already translated
local updatedAt = ""
local checking = false
local checkingForced = false
local checkingGeneration = 0
local pending = nil -- the check waiting for this one: "check" or "refresh"
local generation = 0 -- counts settings changes
local startedAt = nil
local failures = 0
local check

-- Widgets drop a status older than theirs, so a restarted service counts on.
local previous = noctalia.state.get(STATUS_KEY)
local sequence = if type(previous) == "table" then tonumber(previous.sequence) or 0 else 0

-- A widget can load before this service: until it is ready, clicks wait.
noctalia.state.set(READY_KEY, false)

local function now()
    return tonumber(noctalia.formatTime("%s")) or 0
end

local function channel()
    local preset = tostring(noctalia.getConfig("channel_preset") or "nixos-unstable")
    if preset ~= "custom" then
        return preset
    end
    return noctalia.string.trim(tostring(noctalia.getConfig("custom_channel") or ""))
end

local function threshold()
    return math.clamp(tonumber(noctalia.getConfig("close_threshold")) or 90, 1, 100)
end

-- Translate a key that is only known at run time. tools/validate.py checks
-- literal keys; a test checks every key lib/hydra.luau can report.
local function trReported(group, key, params)
    return noctalia.tr(group .. "." .. key, params)
end

local function summary(facts, text)
    local unknown = noctalia.tr("tooltip.unknown")
    local function fact(value)
        return tostring(if value == nil then unknown else value)
    end
    local status = trReported("gate_status", facts.gateStatus)
    local failed = fact(if facts.gateFailed ~= nil then #facts.gateFailed else nil)
    return table.concat({
        noctalia.tr("tooltip.headline", { channel = facts.channel, readiness = text }),
        trReported("detail", facts.detail, { gate = facts.gate, status = status, failed = failed }),
        "",
        noctalia.tr("tooltip.eval", { project = facts.project, jobset = facts.jobset, eval = facts.evalId }),
        noctalia.tr("tooltip.gate", { gate = facts.gate, status = status, build = fact(facts.gateBuild) }),
        noctalia.tr("tooltip.blockers", {
            failed = failed,
            pending = fact(if facts.gateWaiting ~= nil then #facts.gateWaiting else nil),
            total = fact(facts.gateTotal),
        }),
        "",
        noctalia.tr("tooltip.progress", { percent = facts.progress }),
        noctalia.tr("tooltip.pending", { pending = facts.pending, total = facts.total }),
        noctalia.tr("tooltip.failed", { failed = facts.failed }),
        "",
        noctalia.tr("tooltip.eval_revision", { revision = fact(facts.evalRevision) }),
        noctalia.tr("tooltip.channel_revision", { revision = facts.channelRevision }),
    }, "\n")
end

local function publish()
    local status
    if entry ~= nil then
        local facts = hydra.read(entry, threshold())
        local text = if facts.state == "launched" then noctalia.tr("status.launched") else facts.readiness .. "%"
        status = { state = facts.state, text = text, tooltip = summary(facts, text), url = facts.url, facts = facts }
        if problem ~= nil then
            status.state = "stale"
            status.tooltip = table.concat({
                status.tooltip,
                "",
                noctalia.tr("widget.last_known_age", { minutes = math.max(0, now() - entry.observedAt) // 60 }),
                noctalia.tr("widget.refresh_failed"),
                problem,
            }, "\n")
        end
    elseif problem ~= nil then
        status = { state = "error", text = "ERR", tooltip = noctalia.tr("widget.unavailable") .. "\n" .. problem }
    else
        status = { state = "idle", text = "HYD", tooltip = noctalia.tr("widget.not_fetched") }
    end
    sequence += 1
    status.protocol = STATUS_PROTOCOL
    status.sequence = sequence
    status.loading = checking
    status.updated_at = if problem == nil then updatedAt else ""
    noctalia.state.set(STATUS_KEY, status)
end

local function applyInterval()
    local seconds = math.clamp(tonumber(noctalia.getConfig("refresh_interval_minutes")) or 60, 1, 1440) * 60
    noctalia.setUpdateInterval(math.max(seconds, math.min(seconds * 2 ^ failures, MAX_BACKOFF_SECONDS)) * 1000)
end

local function countFailures(count)
    if count ~= failures then
        failures = count
        applyInterval()
    end
end

local function savedPath()
    local directory = noctalia.pluginDataDir()
    return if directory ~= nil then directory .. "/state.json" else nil
end

local function load()
    local path = savedPath()
    local saved = noctalia.json.decode(path ~= nil and noctalia.readFile(path) or "")
    if type(saved) == "table" and saved.format == SAVED_FORMAT and saved.entry.configured == channel() then
        entry = saved.entry
        updatedAt = noctalia.formatTime("%H:%M:%S", entry.observedAt)
    end
end

local function save()
    local path = savedPath()
    if path ~= nil then
        noctalia.writeFile(path, noctalia.json.encode({ format = SAVED_FORMAT, entry = entry }))
    end
end

local function fetch(url, accept, answer)
    local headers = { USER_AGENT }
    if accept ~= nil then
        table.insert(headers, "Accept: " .. accept)
    end
    local request = { url = url, headers = headers, follow_redirects = true }
    local started = noctalia.http(request, function(response)
        local good = response.ok and response.status >= 200 and response.status < 300
        answer(if good then response.body else nil, response.status)
    end)
    if not started then
        answer(nil, 0)
    end
end

local function coolingDown()
    return startedAt ~= nil and os.clock() - startedAt < REFRESH_COOLDOWN_SECONDS
end

-- Start a check. `kind` is "timer", "check" (startup, new settings) or
-- "refresh" (asked for: ignores the ages of what is known). `patient` checks
-- keep the click cooldown.
check = function(kind, patient)
    if patient and coolingDown() then
        return
    end
    if checking then
        -- It waits for the running check and then runs once, unless that one
        -- is a refresh with the same settings already.
        if kind ~= "timer" and not (kind == "refresh" and checkingForced and checkingGeneration == generation) then
            pending = if pending == "refresh" then pending else kind
        end
        return
    end

    local name = channel()
    if name == "" then
        problem = noctalia.tr("widget.empty_custom_channel")
        return publish()
    end

    checking, checkingForced, checkingGeneration = true, kind == "refresh", generation
    startedAt = os.clock()
    publish()

    local year, month = noctalia.formatTime("%Y-%m"):match("(%d+)-(%d+)")
    hydra.check(entry, {
        channel = name,
        threshold = threshold(),
        force = kind == "refresh",
        now = now(),
        year = tonumber(year),
        month = tonumber(month),
    }, fetch, function(result, errorKey, errorParams)
        checking = false
        local nextKind = pending
        pending = nil
        if checkingGeneration ~= generation then
            -- The settings changed meanwhile: this answers the old ones.
            return check(nextKind or "check")
        end
        if errorKey == nil then
            entry, problem, updatedAt = result, nil, noctalia.formatTime("%H:%M:%S")
            countFailures(0)
        else
            problem = trReported("errors", errorKey, errorParams)
            noctalia.log("hydra-update-examiner: " .. problem)
            if kind == "timer" then
                countFailures(math.min(failures + 1, MAX_COUNTED_FAILURES))
            end
        end
        if entry ~= nil then
            save()
        end
        publish()
        if nextKind ~= nil then
            check(nextKind)
        end
    end)
end

local function openHydra()
    local function failed()
        noctalia.notifyError(noctalia.tr("widget.title"), noctalia.tr("widget.open_failed"))
    end
    if entry == nil then
        return failed()
    end
    if not noctalia.commandExists("xdg-open") then
        local message = noctalia.tr("widget.missing_dependency", { command = "xdg-open" })
        return noctalia.notifyError(noctalia.tr("widget.title"), message)
    end
    -- The address is ours, built from a channel name lib/hydra.luau accepts.
    local started = noctalia.runAsync("xdg-open '" .. hydra.read(entry, threshold()).url .. "'", function(result)
        if result.exitCode ~= 0 then
            failed()
        end
    end)
    if not started then
        failed()
    end
end

function update()
    check("timer", true)
end

function onConfigChanged()
    generation += 1
    failures = 0
    applyInterval()
    if entry ~= nil and entry.configured ~= channel() then
        entry = nil
    end
    problem = nil
    publish()
    check("check")
end

function onIpc(event, _payload)
    if event == "refresh" then
        check("refresh", true)
    elseif event == "force-refresh" then
        check("refresh")
    elseif event == "open" then
        openHydra()
    elseif event == "status" then
        publish()
    else
        noctalia.log("hydra-update-examiner: unknown command '" .. tostring(event) .. "'")
    end
end

function onExit()
    -- A widget that outlives this service holds its clicks for the next one.
    noctalia.state.set(READY_KEY, false)
end

applyInterval()
load()
publish()
noctalia.state.watch(COMMAND_KEY, function(command)
    local action = if type(command) == "table" then command.action else command
    if type(action) == "string" then
        onIpc(action)
    end
end)
noctalia.state.set(READY_KEY, true)
check("check")
