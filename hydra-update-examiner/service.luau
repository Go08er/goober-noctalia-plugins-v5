--!nonstrict
-- The one place HUE asks Hydra from. It decides when to check, keeps the last
-- answer on disk, and publishes what every widget and panel shows.

local hydra = require("./lib/hydra.luau")
local words = require("./lib/words.luau")

local STATUS_KEY = "hue_status"
local COMMAND_KEY = "hydra_command"
-- The newest installed version, which the running system can be older than.
local INSTALLED = "/nix/var/nix/profiles/system/nixos-version"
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
local badChannel = false -- it failed because there is no such channel
local checking = false
local checkingForced = false
local checkingGeneration = 0
local pending = nil -- the check waiting for this one: "check" or "refresh"
local generation = 0 -- counts settings changes
local startedAt = nil
local failures = 0
local check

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

local function publish()
    local version = noctalia.readFile(INSTALLED)
    version = if version ~= nil then noctalia.string.trim(version) else nil
    local status
    if entry ~= nil then
        status = hydra.read(entry, threshold(), version or "")
        status.time = noctalia.formatTime(noctalia.timeFormat(), entry.observedAt)
        local day = noctalia.formatTime("%b %-d", entry.observedAt)
        status.day = if day ~= noctalia.formatTime("%b %-d") then day else nil
    else
        status = table.clone(words.NOTHING_YET)
        status.situation = if badChannel then "no_channel" else "checking"
    end
    status.offline = problem ~= nil and not badChannel
    status.version = version
    status.problem = problem
    status.loading = checking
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
        problem, badChannel = noctalia.tr("errors.no_channel"), true
        return publish()
    end

    checking, checkingForced, checkingGeneration = true, kind == "refresh", generation
    startedAt = os.clock()
    publish()

    local year, month = noctalia.formatTime("%Y-%m"):match("(%d+)-(%d+)")
    hydra.check(
        entry,
        {
            channel = name,
            threshold = threshold(),
            force = kind == "refresh",
            now = now(),
            year = tonumber(year),
            month = tonumber(month),
        },
        fetch,
        function(result, errorKey, errorParams)
            checking = false
            local nextKind = pending
            pending = nil
            if checkingGeneration ~= generation then
                -- The settings changed meanwhile: this answers the old ones.
                return check(nextKind or "check")
            end
            if errorKey == nil then
                entry, problem = result, nil
                countFailures(0)
            else
                problem, badChannel = noctalia.tr("errors." .. errorKey, errorParams), errorKey == "unsupported_channel"
                noctalia.log("hydra-update-examiner: " .. problem)
                startedAt = nil -- "Check again" works at once then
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
        end
    )
end

local function openHydra()
    local function opened(result)
        if result.exitCode ~= 0 then
            noctalia.notifyError(noctalia.tr("title"), noctalia.tr("open_failed"))
        end
    end
    -- The address is ours, built from a channel name lib/hydra.luau accepts.
    if entry == nil or not noctalia.runAsync("xdg-open '" .. hydra.listUrl(entry.channel) .. "'", opened) then
        opened({ exitCode = 1 })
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
    problem, badChannel = nil, false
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

applyInterval()
load()
publish()
noctalia.state.watch(COMMAND_KEY, onIpc)
check("check")
