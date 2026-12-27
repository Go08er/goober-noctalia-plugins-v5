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
-- After a failed check HUE tries again in 2 minutes, then 4, 8 and so on, up to
-- an hour or the chosen interval, whichever is longer. A failed "Check again"
-- doesn't lengthen the wait; any check that succeeds returns to the interval.
local FIRST_RETRY_SECONDS = 120
local LAST_RETRY_SECONDS = 3600

local USER_AGENT = "User-Agent: hydra-update-examiner"
    .. (if words.VERSION ~= nil then "/" .. words.VERSION else "")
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
    return tonumber(noctalia.getConfig("close_threshold")) or 90
end

-- How many builds a bar stands for at most.
local function bound()
    return tonumber(noctalia.getConfig("bar_builds")) or 5000
end

local function publish()
    local version = noctalia.readFile(INSTALLED)
    version = if version ~= nil then noctalia.string.trim(version) else nil
    local status
    if entry ~= nil then
        status = hydra.read(entry, threshold(), version or "", bound())
        status.time = noctalia.formatTime(noctalia.timeFormat(), entry.observedAt)
        local day = noctalia.formatTime("%b %-d", entry.observedAt)
        status.day = if day ~= noctalia.formatTime("%b %-d") then day else nil
    else
        status = table.clone(words.NOTHING_YET)
        status.situation = if badChannel then "no_channel" else "checking"
    end
    status.hue = words.VERSION
    status.offline = problem ~= nil and not badChannel
    status.version = version
    status.problem = problem
    status.loading = checking
    noctalia.state.set(STATUS_KEY, status)
end

local function applyInterval()
    local seconds = math.clamp(tonumber(noctalia.getConfig("refresh_interval_minutes")) or 60, 1, 1440) * 60
    if failures > 0 then
        seconds = math.min(FIRST_RETRY_SECONDS * 2 ^ (failures - 1), math.max(seconds, LAST_RETRY_SECONDS))
    end
    noctalia.setUpdateInterval(seconds * 1000)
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
                countFailures(if kind == "timer" then failures + 1 else math.max(failures, 1))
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
