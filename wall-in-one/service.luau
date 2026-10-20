--!nonstrict
-- Singleton, bounded control client for the standalone Wall-in-One app.
--
-- The app owns the Unix socket and all wallpaper policy. This entry starts
-- the long-lived Rust service and keeps it up, invokes the short-lived `ctl`
-- client, and publishes compact state for the widget and panel.

local STATE_KEY = "wall_in_one_state"
local MENU_KEY = "wall_in_one_menu"
local COMMAND_KEY = "wall_in_one_command"
local READY_KEY = "wall_in_one_ready"
-- 4: per-display entries are normalized for presentation, and a command may
-- name one display connector.
local PROTOCOL = 4
local STATUS_VERSION = 2
-- wall_in_one.control.client.EXIT_NOT_RUNNING
local EXIT_NOT_RUNNING = 3
-- Runtime actions reply only after all bounded desktop helpers and renderer
-- handovers finish. Three-display operations can legitimately exceed 8s;
-- Noctalia clamps callback timeouts at 60s and the app's ctl client uses 45s.
local CALL_TIMEOUT_MS = 55000
local STARTUP_CALL_TIMEOUT_MS = 6000
local EXIT_STATUS_UNAVAILABLE = 75
local HEALTH_RETRY_SECONDS = 300
local SYSTEMD_QUERY_TIMEOUT_MS = 3000
local STARTUP_PREPARE_TIMEOUT_MS = 55000
local STARTUP_POLL_MS = 250
local STARTUP_TIMEOUT_SECONDS = 60
local QUEUE_LIMIT = 8
-- The finest wake-up: an app launch settling, or an attempt due now.
local TICK_MS = 1000
-- `ctl open` launched the app: further opens wait this long, then the last
-- requested page is shown once, instead of starting a second process.
local APP_SETTLE_SECONDS = 8
local APP_OPEN_TIMEOUT_MS = 15000
-- A command that found the runtime down is replayed after the next start
-- only if that start comes this soon; otherwise it is dropped.
local REPLAY_MAX_AGE_SECONDS = 60
local EX_CONFIG = 78
local VERBS = {
    launch = true,
    ["open-app"] = true,
    status = true,
    ["playlist-use"] = true,
    ["schedule-follow"] = true,
    play = true,
    pause = true,
    stop = true,
    toggle = true,
    shuffle = true,
    cycle = true,
    next = true,
    previous = true,
    random = true,
    ["health-sync"] = true,
}
-- The app's `ctl on <connector> <verb>` allow-list (client.py
-- TARGETED_RUNTIME_ARGUMENTS). Anything else is never sent with a connector.
local TARGETED_VERBS = {
    ["playlist-use"] = true,
    ["schedule-follow"] = true,
    play = true,
    pause = true,
    stop = true,
    toggle = true,
    shuffle = true,
    cycle = true,
    next = true,
    previous = true,
    random = true,
}
local MAX_CONNECTOR_BYTES = 256

local queue = {}
local busy = false
local sequence = 0
local menuSequence = 0
local lastLogged = ""
local launching = false
local startupDeadline = 0
local pendingAfterLaunch = nil
local lastPublished = nil
local healthKey = ""
local healthAttemptAt = 0
local healthWarning = ""
-- Keep-alive. `lifecycle` is what the panel and widget show while the
-- runtime is not answering; see lib/keepalive.luau for the policy.
local lifecycle = "checking"
local lifecycleDetail = ""
local restartAt = 0
local scheduledAction = "start"
local resetFirst = false
local failures = 0
local healthySince = 0
local lastStartAt = 0
local probeWarned = false
local directConfigError = false
local replayQueuedAt = 0
local nextPollAt = 0
-- Which kind of app is installed; see lib/install.luau. Looked up at load, on
-- a settings change and every few minutes, never per poll.
local install = { kind = "unknown", conflict = false, nix = nil, system = nil }
local installCheckedAt = 0
-- Whether the user manager can see wall-in-one.service. A Nix profile on a
-- distribution that does not link it into systemd's search path has none, and
-- the service is then started directly. Re-asked on the slow cadence.
local unitMissing = false
local unitCheckedAt = 0
local unitPath = ""
-- What runs the service now: "unit" (systemd), "direct" (this companion, or
-- some other detached start) or "" while that is not known. A unit is never
-- assumed: it is read once, on a mismatch, and again on the slow cadence while
-- the service runs directly.
local ownedBy = ""
local unitProbing = false
-- When the read-only owner probe last ran (or was tried), so a `show` that
-- keeps timing out is not repeated on every poll.
local probeAttemptAt = 0
-- First time no user manager was seen. Starting directly needs two sightings
-- more than the unit's own RestartSec apart, so a manager that is merely
-- re-executing never makes a second runtime.
local noManagerSince = 0
local transientFailures = 0
-- Startup generation. Every step of a start (the lock probe, the preflight, the
-- config check) remembers the generation it began in and does nothing once it
-- has moved on: an aborted or superseded start never launches anything, and a
-- late callback never fails or re-owns a newer attempt.
local startGen = 0
-- The executable the service is currently set to run (false until first
-- looked at). A change, even between two paths of the same kind, ends any
-- start made with the previous one.
local selectedBinary = false
-- Set when a direct start has just been accepted: the next successful status
-- asks the unit once whether it, not this start, is what answered.
local verifyOwner = false
local appOpen = { inFlight = false, settleUntil = 0, pending = nil, last = nil }
local invoke, pump, applyInterval, launchDirect, enqueue, inspect, openApp, useUnit, installMode, probeUnit, systemdManaged, unitStale

-- A widget can load before this service does. Clear the handshake so early
-- clicks queue instead of vanishing.
noctalia.state.set(READY_KEY, false)

local function cfg(key)
    return noctalia.getConfig(key)
end

local function shellQuote(value)
    return "'" .. tostring(value):gsub("'", "'\"'\"'") .. "'"
end

local function configuredOverride()
    return noctalia.string.trim(tostring(cfg("binary_path") or ""))
end

local function binary()
    local override = configuredOverride()
    if override ~= "" then
        local expanded = tostring(noctalia.expandPath(override) or override)
        return if noctalia.fileExists(expanded) then expanded else nil
    end
    -- With exactly one install found, its own binary is what runs, whether or
    -- not its directory is on this process's PATH.
    if not install.conflict and (install.nix or install.system) ~= nil then
        return install.nix or install.system
    end
    return if noctalia.commandExists("wall-in-one") then "wall-in-one" else nil
end

local function publish(state)
    local reported = tostring(state.installKindReported or "")
    sequence += 1
    local published = {
        protocol = PROTOCOL,
        sequence = sequence,
        running = state.running == true,
        launching = state.launching == true,
        stale = state.stale == true,
        showing = tostring(state.showing or ""),
        playlist = tostring(state.playlist or ""),
        source = tostring(state.source or ""),
        entryId = tostring(state.entryId or ""),
        kind = tostring(state.kind or ""),
        still = tostring(state.still or ""),
        playbackState = tostring(state.playbackState or ""),
        paused = state.paused == true,
        stopped = state.stopped == true,
        shuffle = state.shuffle == true,
        cycleEnabled = state.cycleEnabled == true,
        cycleDefault = state.cycleDefault == true,
        cycleSource = tostring(state.cycleSource or ""),
        motionActive = state.motionActive == true,
        powerSource = tostring(state.powerSource or "unknown"),
        powerAvailable = state.powerAvailable == true,
        stopAnimationsOnBattery = state.stopAnimationsOnBattery == true,
        animationsInhibited = state.animationsInhibited == true,
        animationInhibitionReason = tostring(state.animationInhibitionReason or ""),
        shuffleSource = tostring(state.shuffleSource or ""),
        -- "mirrored" or "independent"; empty while nothing is known.
        displayMode = tostring(state.displayMode or ""),
        -- The display whose wallpaper drives the desktop colors. Only used to
        -- order the panel's cards; no color data is published.
        colorsDisplay = tostring(state.colorsDisplay or ""),
        -- Wallpapers the runtime skips after a playback problem (taboo).
        skippedCount = math.max(0, math.floor(tonumber(state.skippedCount) or 0)),
        outputError = tostring(state.outputError or ""),
        -- `ctl open` pages a newer app advertises beyond the ones every
        -- supported app accepts (Release 2 contract; empty today).
        openPages = if type(state.openPages) == "table" then state.openPages else {},
        -- Keep-alive state: "running", "checking", "starting", "restarting",
        -- "updating", "config-error", "start-limit", "not-installed",
        -- "disabled" or "unit-unavailable". `restartAt` (epoch seconds) is
        -- the next start attempt, 0 when none is scheduled.
        lifecycle = lifecycle,
        -- "nix", "system" or "unknown"; with both installed, "unknown" and
        -- `installConflict` set, and nothing is started.
        -- A kind the running service reports about itself wins for display;
        -- otherwise the one found by path. `installKindReported` is the
        -- reported kind or empty. `installMismatch` is set when the service
        -- is from the other install than the one found on disk ("source"
        -- never counts); it never blocks anything.
        installKind = if reported ~= "" then reported else install.kind,
        installKindReported = reported,
        installMismatch = (reported == "nix" or reported == "system")
            and (install.kind == "nix" or install.kind == "system") and reported ~= install.kind,
        -- "unit" when a systemd user unit owns the service, "direct" when this
        -- companion starts it; `installUnitPath` is that unit's file, if known.
        installMode = if installMode ~= nil then installMode() else "unknown",
        installUnitPath = unitPath,
        installConflict = install.conflict,
        installNix = install.nix or "",
        installSystem = install.system or "",
        lifecycleDetail = lifecycleDetail,
        restartAt = if scheduledAction == "start" then restartAt else 0,
        runtimeError = tostring(state.runtimeError or ""),
        error = tostring(state.error or ""),
    }
    lastPublished = published
    noctalia.state.set(STATE_KEY, published)
end

local status = require("./lib/status.luau")
local keepalive = require("./lib/keepalive.luau")
local installs = require("./lib/install.luau")
local asString = status.asString

local function publishMenu(snapshot, errorMessage, displays)
    menuSequence += 1
    local source = if type(snapshot) == "table" then snapshot else {}
    noctalia.state.set(MENU_KEY, {
        protocol = PROTOCOL,
        sequence = menuSequence,
        -- When the snapshot was read, so a countdown can age between polls.
        observedAt = os.time(),
        playlists = status.normalizePlaylists(source),
        displays = displays or {},
        error = tostring(errorMessage or ""),
    })
end

-- Not-running is the expected resting state, not a fault, so it is published
-- with an empty error and never logged.
local function publishStopped(message)
    local detail = tostring(message or "")
    if detail ~= "" and detail ~= lastLogged then
        lastLogged = detail
        noctalia.log("wall-in-one: " .. detail)
    elseif detail == "" then
        lastLogged = ""
    end
    publish({ error = detail })
    -- Clear inventory for actual absence and errors. Read-only status timeouts
    -- instead use publishUnavailable to retain an explicitly stale snapshot.
    publishMenu(nil, detail)
end

local function publishUnavailable()
    local state = table.clone(lastPublished or {})
    state.stale = true
    state.error = ""
    publish(state)
    -- Keep the last good inventory, but identify it as stale in both views.
end

local function syncHealthIfNeeded(snapshot)
    local reports = {}
    if type(snapshot.taboo_entries) == "table" then
        for _, report in ipairs(snapshot.taboo_entries) do
            if type(report) == "table" and report.durable ~= true then
                local fields = {}
                for _, value in ipairs({ report.playlist_id or "", report.entry_id or "", report.observed_config_epoch or "" }) do
                    local text = tostring(value)
                    table.insert(fields, tostring(#text) .. ":" .. text)
                end
                table.insert(reports, table.concat(fields))
            end
        end
    end
    table.sort(reports)
    local key = if #reports == 0 then "" else tostring(snapshot.runtime_instance or "")
        .. ":" .. tostring(snapshot.config_generation or "") .. ":" .. table.concat(reports, "|")
    if key ~= healthKey then
        healthKey, healthAttemptAt, healthWarning = key, 0, ""
    end
    if key ~= "" and (healthAttemptAt == 0 or os.time() - healthAttemptAt >= HEALTH_RETRY_SECONDS) then
        healthAttemptAt = os.time()
        enqueue("health-sync", nil, false)
    end
end

local function healthFailure(result)
    local detail = if result.timedOut then noctalia.tr("state.timed_out")
        else noctalia.string.trim(tostring(result.stderr or ""))
    if detail == "" then detail = noctalia.tr("state.failed") end
    if detail ~= healthWarning then
        healthWarning = detail
        noctalia.log("wall-in-one: health persistence: " .. detail)
    end
end

-- Rust returns one fully self-consistent JSON snapshot. Publishing its
-- inventory as part of this same operation means the panel never combines a
-- playlist list, schedule, and display state observed at different instants.
local function publishStatus(line)
    local snapshot, decodeError = noctalia.json.decode(line)
    if type(snapshot) ~= "table" then
        local detail = noctalia.tr("state.invalid_status", {
            error = tostring(decodeError or "unknown JSON error"),
        })
        publishStopped(detail)
        return false
    end
    if snapshot.status_version ~= STATUS_VERSION then
        local detail = noctalia.tr("state.invalid_status", {
            error = "unsupported status version " .. tostring(snapshot.status_version),
        })
        publishStopped(detail)
        return false
    end

    local playlist = tostring(snapshot.playlist or "")
    local displays = status.normalizeDisplays(snapshot)
    local skipped = (if type(snapshot.taboo_entries) == "table" then #snapshot.taboo_entries else 0)
        + math.max(0, math.floor(tonumber(snapshot.taboo_entries_omitted) or 0))
    lastLogged = ""
    publish({
        running = true,
        launching = false,
        -- The bar's text: what is on screen, not which playlist it came from.
        showing = status.showingText(displays, playlist),
        playlist = playlist,
        source = tostring(snapshot.source or ""),
        entryId = tostring(snapshot.entry_id or ""),
        kind = tostring(snapshot.kind or ""),
        still = tostring(snapshot.still or ""),
        playbackState = tostring(snapshot.playback_state or ""),
        paused = snapshot.paused == true,
        stopped = snapshot.stopped == true,
        shuffle = snapshot.shuffle == true,
        cycleEnabled = snapshot.cycle_enabled == true,
        cycleDefault = snapshot.cycle_default == true,
        cycleSource = tostring(snapshot.cycle_source or ""),
        motionActive = snapshot.motion_active == true,
        powerSource = tostring(snapshot.power_source or "unknown"),
        powerAvailable = snapshot.power_available == true,
        stopAnimationsOnBattery = snapshot.stop_animations_on_battery == true,
        animationsInhibited = snapshot.animations_inhibited == true,
        animationInhibitionReason = tostring(snapshot.animation_inhibition_reason or ""),
        shuffleSource = tostring(snapshot.shuffle_source or ""),
        displayMode = tostring(snapshot.display_mode or ""),
        colorsDisplay = status.colorsConnector(snapshot),
        skippedCount = skipped,
        outputError = asString(snapshot.output_discovery_error),
        openPages = status.stringList(snapshot.open_pages),
        runtimeError = tostring(snapshot.last_error or ""),
        installKindReported = status.installKind(snapshot),
        error = "",
    })
    publishMenu(snapshot, "", displays)
    if systemdManaged() then
        local mismatch = lastPublished ~= nil and lastPublished.installMismatch == true
        local due = probeAttemptAt == 0 or os.time() - probeAttemptAt >= keepalive.SLOW_SECONDS
        if verifyOwner or (due and ((ownedBy == "" and mismatch) or ownedBy == "direct")) then
            verifyOwner = false
            probeUnit()
        end
    end

    -- The packaged systemd timer owns this hand-off normally. Direct runtime
    -- fallback installations have no timer, so consume only visible
    -- session-only findings here. Durable entries must not trigger a loop.
    syncHealthIfNeeded(snapshot)
    return true
end

enqueue = function(verb, argument, allowLaunch, connector)
    if VERBS[verb] ~= true then
        noctalia.log("wall-in-one: unknown control verb '" .. tostring(verb) .. "'")
        return
    end
    -- A connector turns the verb into `ctl on <connector> <verb>`, which the
    -- app accepts only for its runtime playback verbs.
    local target = if type(connector) == "string" then connector else ""
    if target ~= "" and (TARGETED_VERBS[verb] ~= true or #target > MAX_CONNECTOR_BYTES) then
        noctalia.log("wall-in-one: control verb '" .. verb .. "' cannot target one display")
        return
    end
    -- Opening the configuration window must work even while startup is
    -- awaiting migration/root selection or a slow user-unit preflight.
    if verb == "open-app" then
        openApp(argument)
        return
    end
    if verb == "status" or verb == "health-sync" then
        for _, job in ipairs(queue) do
            if job.verb == verb then
                return
            end
        end
    end
    if #queue >= QUEUE_LIMIT then
        return
    end
    table.insert(queue, {
        verb = verb,
        argument = argument,
        connector = target,
        allowLaunch = if allowLaunch == nil
            then verb ~= "status" and verb ~= "open-app" and verb ~= "launch"
            else allowLaunch == true,
    })
    pump()
end

local function configuredIntervalMs()
    local seconds = math.max(5, math.min(300, tonumber(cfg("refresh_interval_seconds")) or 15))
    return seconds * 1000
end

-- Wake when the next keep-alive attempt is due (never later than the poll
-- interval), every second while an app launch settles, and at the startup
-- rate while starting. The panel counts down by itself.
applyInterval = function()
    local interval = configuredIntervalMs()
    if launching then
        interval = STARTUP_POLL_MS
    else
        if restartAt > 0 then
            interval = math.min(interval, math.max(TICK_MS, (restartAt - os.time()) * 1000))
        end
        if appOpen.pending ~= nil or appOpen.settleUntil > os.time() then
            interval = TICK_MS
        end
    end
    noctalia.setUpdateInterval(interval)
end

-- Republishes the last state with a new keep-alive state.
local function setLifecycle(name, detail)
    lifecycle = name
    lifecycleDetail = tostring(detail or "")
    local state = table.clone(lastPublished or {})
    state.launching = launching
    publish(state)
end

local function schedule(action, at, reset)
    scheduledAction = action
    restartAt = at
    resetFirst = reset == true
    applyInterval()
end

local function cancelSchedule()
    restartAt = 0
    resetFirst = false
    applyInterval()
end

-- A failed control action leaves the runtime's state alone: report it, and
-- let the next status poll replace it.
local function publishActionError(detail)
    if detail ~= lastLogged then
        lastLogged = detail
        noctalia.log("wall-in-one: " .. detail)
    end
    local state = table.clone(lastPublished or {})
    state.error = detail
    publish(state)
end

local function clearLaunch()
    launching = false
    startupDeadline = 0
    applyInterval()
end

local function conflictDetail()
    return noctalia.tr("state.install_conflict", { nix = install.nix or "", system = install.system or "" })
end

-- A conflict found while a start is under way ends that start: the chained
-- steps never run, "Starting..." and the fast poll stop, and the conflict shows.
local function abortForConflict()
    startGen += 1
    pendingAfterLaunch = nil
    clearLaunch()
    cancelSchedule()
    setLifecycle("conflict", conflictDetail())
end

-- Looks for installs again when due (or `force`d), and reacts if the answer
-- changed. A conflict stops all scheduled starts; its end resumes them.
local function refreshInstall(force)
    local now = os.time()
    local wait = if install.conflict then installs.CONFLICT_RECHECK_SECONDS else installs.RECHECK_SECONDS
    if not force and installCheckedAt > 0 and now - installCheckedAt < wait then
        return
    end
    installCheckedAt = now
    local found
    local override = configuredOverride()
    if override ~= "" then
        -- The user chose the executable: no conflict check.
        found = { kind = installs.classifyPath(noctalia.expandPath(override) or override), conflict = false }
    else
        found = installs.detect(noctalia.getenv, noctalia.fileExists)
    end
    local changed = found.kind ~= install.kind or found.conflict ~= install.conflict
        or found.nix ~= install.nix or found.system ~= install.system
    local wasConflict = install.conflict
    install = found
    -- A different executable is now selected (by the setting or by what was
    -- found): a start under way with the old one is dropped, its callbacks go
    -- stale, and the service is looked at afresh. This is checked before the
    -- early return: two override paths of the same kind are not "changed".
    local current = binary()
    local switched = selectedBinary ~= false and current ~= selectedBinary
    selectedBinary = current
    if switched then
        startGen += 1
        if launching and not install.conflict then
            clearLaunch()
            cancelSchedule()
            setLifecycle("checking", "")
            enqueue("status", nil, true)
        end
    end
    if not changed then
        return
    end
    if install.conflict then
        if lifecycle ~= "running" then
            abortForConflict()
        else
            publish(table.clone(lastPublished or {}))
        end
        noctalia.log("wall-in-one: " .. conflictDetail())
    elseif wasConflict and lifecycle == "conflict" then
        cancelSchedule()
        enqueue("status", nil, true)
    else
        publish(table.clone(lastPublished or {}))
    end
end

systemdManaged = function()
    return configuredOverride() == "" and noctalia.commandExists("systemctl")
end

-- A user unit owns the service only when systemd is usable, no executable is
-- set, and the unit exists. Otherwise this companion starts it directly.
useUnit = function()
    return systemdManaged() and not unitMissing
end

-- The unit was never read, or was last read a slow interval ago.
unitStale = function()
    return unitCheckedAt == 0 or os.time() - unitCheckedAt >= keepalive.SLOW_SECONDS
end

-- "unit", "direct" or "unknown": what the restart advice may name.
installMode = function()
    if not systemdManaged() then
        return "direct"
    end
    return if ownedBy ~= "" then ownedBy else "unknown"
end

-- The standalone Rust runtime is what should be started when there is no user
-- unit to own the lifetime. The Python compatibility service cannot provide
-- the atomic inventory this panel requires, so this plugin does not start it.
local function runtimeBinary(command)
    -- An override names the application; the runtime sits beside it in the
    -- same bin directory, so derive rather than search a PATH the override
    -- was chosen precisely to bypass.
    local sibling = string.gsub(command, "wall%-in%-one$", "wall-in-one-service")
    if sibling ~= command and noctalia.fileExists(sibling) then
        return sibling
    end
    if noctalia.commandExists("wall-in-one-service") then
        return "wall-in-one-service"
    end
    return nil
end

-- Plans the next start for a stopped runtime, keeping an attempt that is
-- already planned for the same reason rather than pushing it back.
local function planRestart(name, detail, seconds, reset)
    if restartAt > 0 and scheduledAction == "start" and lifecycle == name then
        lifecycleDetail = tostring(detail or lifecycleDetail)
        return
    end
    schedule("start", os.time() + seconds, reset)
    setLifecycle(name, detail)
end

-- A start that did not produce a running runtime. systemd knows why; a
-- direct runtime's preflight exit status says so itself.
local function launchFailed(detail, exitCode)
    if install.conflict then
        abortForConflict()
        return
    end
    table.clear(queue)
    clearLaunch()
    publishStopped("")
    if useUnit() then
        lifecycleDetail = tostring(detail or "")
        inspect(false)
    elseif systemdManaged() and unitStale() then
        -- Direct starts keep failing: a unit may have appeared meanwhile.
        if exitCode == EX_CONFIG then
            directConfigError = true
        end
        lifecycleDetail = tostring(detail or "")
        inspect(false)
    elseif exitCode == EX_CONFIG then
        directConfigError = true
        planRestart("config-error", detail, keepalive.SLOW_SECONDS)
    else
        planRestart("restarting", detail, keepalive.delay(failures))
    end
end

local function startupStep(command, timeout, nextStep, timeoutKey)
    busy = true
    local gen = startGen
    local accepted = noctalia.runAsync(command, function(result)
        busy = false
        if gen ~= startGen then
            -- An obsolete step settles here; the queue stays serialised.
            pump()
            return
        end
        if result.timedOut then
            launchFailed(noctalia.tr(timeoutKey or "state.startup_timed_out"), nil)
        elseif result.exitCode ~= 0 then
            local detail = noctalia.string.trim(tostring(result.stderr or ""))
            launchFailed(if detail ~= "" then detail else noctalia.tr("state.launch_failed"), result.exitCode)
        elseif install.conflict then
            abortForConflict()
        else
            nextStep(result)
        end
        pump()
    end, timeout)
    if not accepted then
        busy = false
        launchFailed(noctalia.tr("state.failed"), nil)
    end
end

launchDirect = function(command)
    if install.conflict then
        abortForConflict()
        return
    end
    local runtime = runtimeBinary(command)
    if runtime == nil then
        clearLaunch()
        cancelSchedule()
        publishStopped("")
        setLifecycle("not-installed", noctalia.tr("state.missing_runtime"))
        return
    end
    -- Match the packaged unit's migration and validation boundary before
    -- launching a detached runtime. --wait-for-config alone cannot migrate an
    -- existing runtime document and must never bypass a rejected preflight.
    startupStep(shellQuote(command) .. " --service-startup-prepare", STARTUP_PREPARE_TIMEOUT_MS, function()
        startupStep(shellQuote(runtime) .. " --check-config", SYSTEMD_QUERY_TIMEOUT_MS, function()
            if not noctalia.runAsync(shellQuote(runtime) .. " --wait-for-config") then
                launchFailed(noctalia.tr("state.failed"), nil)
                return
            end
            startupDeadline = os.time() + STARTUP_TIMEOUT_SECONDS
            ownedBy, verifyOwner = "direct", true
            enqueue("status", nil, false)
        end)
    end)
end

local function startNow()
    if install.conflict then
        cancelSchedule()
        setLifecycle("conflict", conflictDetail())
        return
    end
    local command = binary()
    if command == nil then
        cancelSchedule()
        setLifecycle("not-installed", noctalia.tr("state.missing_binary"))
        return
    end
    failures += 1
    lastStartAt = os.time()
    launching = true
    startupDeadline = os.time() + STARTUP_TIMEOUT_SECONDS
    applyInterval()
    lifecycle, lifecycleDetail = "starting", ""
    publish({ launching = true })
    if not useUnit() then
        launchDirect(command)
        return
    end
    local function start()
        startupStep(keepalive.START, STARTUP_PREPARE_TIMEOUT_MS, function()
            ownedBy = "unit"
            startupDeadline = os.time() + STARTUP_TIMEOUT_SECONDS
            enqueue("status", nil, false)
        end, "state.unit_start_timed_out")
    end
    if resetFirst then
        -- start-limit-hit: clear it only on the slow cadence, never in a burst.
        resetFirst = false
        startupStep(keepalive.RESET_FAILED, SYSTEMD_QUERY_TIMEOUT_MS, start, "state.unit_query_timed_out")
    else
        start()
    end
end

-- Never start the runtime while the app holds one of its upgrade or
-- migration locks; look again shortly instead, without counting a failure.
local function probeAndStart()
    if install.conflict then
        cancelSchedule()
        setLifecycle("conflict", conflictDetail())
        return
    end
    local paths = keepalive.lockPaths(noctalia.getenv)
    local function decide(output)
        local held = keepalive.heldLock(output, paths)
        if held then
            schedule("start", os.time() + keepalive.LOCK_RECHECK_SECONDS, resetFirst)
            setLifecycle("updating", paths[held])
            return
        end
        if held == nil then
            -- Unknown is not "free": start at most once per slow interval.
            if not probeWarned then
                probeWarned = true
                noctalia.log("wall-in-one: cannot tell whether an upgrade holds the app's locks")
            end
            if lastStartAt > 0 and os.time() - lastStartAt < keepalive.SLOW_SECONDS then
                schedule("start", lastStartAt + keepalive.SLOW_SECONDS, resetFirst)
                setLifecycle(lifecycle, noctalia.tr("state.lock_unknown"))
                return
            end
        end
        startNow()
    end
    busy = true
    local gen = startGen
    local accepted = noctalia.runAsync(keepalive.probeCommand(paths, shellQuote), function(result)
        busy = false
        if gen ~= startGen then
            pump()
            return
        end
        decide(if result.timedOut then "X" else tostring(result.stdout or ""))
        pump()
    end, SYSTEMD_QUERY_TIMEOUT_MS)
    if not accepted then
        busy = false
        decide("X")
    end
end

local function runScheduled()
    local action = scheduledAction
    restartAt = 0
    applyInterval()
    if action == "inspect" then
        inspect(false)
    else
        probeAndStart()
    end
end

local TERMINAL = { ["not-installed"] = true, disabled = true, ["unit-unavailable"] = true }

-- Plans a direct start of a service no unit owns, and runs it if already due.
local function planNoUnit(immediate)
    if directConfigError then
        planRestart("config-error", lifecycleDetail, keepalive.SLOW_SECONDS)
    else
        planRestart("restarting", lifecycleDetail, if immediate then 0 else keepalive.delay(failures))
    end
    if restartAt > 0 and restartAt <= os.time() and scheduledAction == "start" and not busy then
        runScheduled()
    end
end

-- `systemctl show` failed. That alone is not evidence there is no unit (the
-- user manager may be re-executing), so ask whether it exists at all: only a
-- missing socket, seen twice, lets the service start directly.
local function userManagerMissing(immediate, detail)
    local function decide(socketPresent)
        if socketPresent then
            noManagerSince = 0
            transientFailures += 1
            setLifecycle("unit-unavailable", detail)
            schedule("inspect", os.time() + (if transientFailures <= keepalive.TRANSIENT_FAST_ATTEMPTS
                then keepalive.BUSY_RECHECK_SECONDS
                else keepalive.SLOW_SECONDS))
            return
        end
        local now = os.time()
        if noManagerSince == 0 or now - noManagerSince > keepalive.NO_MANAGER_WINDOW_SECONDS then
            noManagerSince = now
        end
        if now - noManagerSince > keepalive.NO_MANAGER_GAP_SECONDS then
            unitMissing, unitCheckedAt, unitPath, ownedBy = true, now, "", "direct"
            planNoUnit(immediate)
        else
            setLifecycle("checking", "")
            schedule("inspect", noManagerSince + keepalive.NO_MANAGER_RECHECK_SECONDS)
        end
    end
    local runtimeDir = tostring(noctalia.getenv("XDG_RUNTIME_DIR") or "")
    if runtimeDir == "" then
        decide(false)
        return
    end
    busy = true
    local accepted = noctalia.runAsync("test -S " .. shellQuote(runtimeDir .. "/systemd/private"), function(result)
        busy = false
        -- A timeout proves nothing about the socket: treat it as present.
        decide(result.timedOut or result.exitCode == 0)
        pump()
    end, SYSTEMD_QUERY_TIMEOUT_MS)
    if not accepted then
        busy = false
        decide(true)
    end
end

-- A runtime with no unit to own it has no supervisor but this plugin.
local function planDirect(immediate)
    if directConfigError then
        planRestart("config-error", lifecycleDetail, keepalive.SLOW_SECONDS)
    else
        planRestart("restarting", lifecycleDetail, if immediate then 0 else keepalive.delay(failures))
    end
    if immediate and restartAt > 0 and restartAt <= os.time() and not busy then
        runScheduled()
    end
end

-- Decides what a runtime that is not answering needs. `immediate` starts a
-- stopped runtime now (plugin load, an explicit launch) instead of after the
-- backoff delay.
inspect = function(immediate)
    if install.conflict then
        -- Never start or restart with two installs: the user must keep one.
        cancelSchedule()
        setLifecycle("conflict", conflictDetail())
        return
    end
    if binary() == nil then
        cancelSchedule()
        setLifecycle("not-installed", noctalia.tr("state.missing_binary"))
        return
    end
    if not systemdManaged() or (unitMissing and not unitStale()) then
        planDirect(immediate)
        return
    end
    busy = true
    local accepted = noctalia.runAsync(keepalive.SHOW, function(result)
        busy = false
        if result.timedOut then
            setLifecycle("unit-unavailable", noctalia.tr("state.unit_query_timed_out"))
            schedule("inspect", os.time() + keepalive.SLOW_SECONDS)
        elseif result.exitCode ~= 0 then
            local detail = noctalia.string.trim(tostring(result.stderr or ""))
            userManagerMissing(immediate, if detail ~= "" then detail else noctalia.tr("state.failed"))
        else
            noManagerSince, transientFailures = 0, 0
            local unit = keepalive.parseUnit(result.stdout)
            local class = keepalive.classify(unit)
            unitCheckedAt = os.time()
            unitPath = unit.path
            -- No user unit at all: start the service directly, and ask again
            -- on the slow cadence in case one appears.
            unitMissing = class == "not-installed"
            if unitMissing then
                ownedBy = "direct"
                if directConfigError then
                    planRestart("config-error", lifecycleDetail, keepalive.SLOW_SECONDS)
                else
                    planRestart("restarting", lifecycleDetail, if immediate then 0 else keepalive.delay(failures))
                end
            elseif TERMINAL[class] then
                -- Not installed or disabled by the user: say so, never start.
                -- Look again now and then in case that changes.
                setLifecycle(class, if class == "unit-unavailable"
                    then noctalia.tr("state.unit_unavailable", { state = unit.load })
                    else "")
                schedule("inspect", os.time() + keepalive.SLOW_SECONDS)
            elseif class == "busy" then
                -- systemd is starting it, stopping it, or restarting it itself.
                ownedBy = "unit"
                setLifecycle("starting", "")
                schedule("inspect", os.time() + keepalive.BUSY_RECHECK_SECONDS)
            elseif class == "start-limit" then
                planRestart("start-limit", "", keepalive.SLOW_SECONDS, true)
            elseif class == "config-error" then
                -- RestartPreventExitStatus stops here on purpose. Only the
                -- unit's preflight, which recompiles the configuration, can
                -- fix it, so retry it on the slow cadence alone.
                planRestart("config-error", noctalia.tr("state.config_error"), keepalive.SLOW_SECONDS)
            else
                planRestart("restarting", lifecycleDetail, if immediate then 0 else keepalive.delay(failures))
            end
            if restartAt > 0 and restartAt <= os.time() and scheduledAction == "start" and not busy then
                runScheduled()
            end
        end
        pump()
    end, SYSTEMD_QUERY_TIMEOUT_MS)
    if not accepted then
        busy = false
        setLifecycle("unit-unavailable", noctalia.tr("state.failed"))
        schedule("inspect", os.time() + keepalive.SLOW_SECONDS)
    end
end

-- One read-only look at the unit while the service answers, so the restart
-- advice names how it is really run. Never starts or stops anything.
probeUnit = function()
    if unitProbing or not systemdManaged() then
        return
    end
    unitProbing = true
    probeAttemptAt = os.time()
    local accepted = noctalia.runAsync(keepalive.SHOW, function(result)
        unitProbing = false
        -- Strictly read-only: a timeout or a failed `show` says nothing about
        -- whether a unit exists, and only `inspect` may decide that.
        if result.timedOut or result.exitCode ~= 0 then
            return
        end
        local unit = keepalive.parseUnit(result.stdout)
        unitPath = unit.path
        -- Only a unit that is `active` owns a runtime that answers; one that
        -- is `activating` (its preflight, or waiting to retry after losing the
        -- singleton lock) does not. The status carries no pid to compare.
        ownedBy = if keepalive.classify(unit) ~= "not-installed" and unit.active == "active" then "unit" else "direct"
        publish(table.clone(lastPublished or {}))
    end, SYSTEMD_QUERY_TIMEOUT_MS)
    if not accepted then
        unitProbing = false
    end
end

local function running()
    healthySince = if healthySince == 0 then os.time() else healthySince
    if os.time() - healthySince >= keepalive.HEALTHY_RESET_SECONDS then
        failures = 0
    end
    noManagerSince, transientFailures = 0, 0
    if lifecycle ~= "running" then
        cancelSchedule()
        lifecycle, lifecycleDetail = "running", ""
        directConfigError = false
    end
end

local function finish(job, result)
    -- Exit 75 also represents migration retry. Only a status request may
    -- interpret it as unavailability; startupStep must continue to fail closed.
    if job.verb == "health-sync" then
        if result.timedOut or result.exitCode ~= 0 then
            healthFailure(result)
        else
            healthWarning = ""
            enqueue("status", nil, false)
        end
        return
    end
    -- Compatibility with app 0.1.3: its status deadline used generic exit 1.
    -- Remove only when the minimum supported app has typed status exit 75.
    local legacyStatusTimeout = result.exitCode == 1
        and string.sub(tostring(result.stderr or ""), 1, #"error: timed out after ") == "error: timed out after "
    local isStatus = job.verb == "status"
    if isStatus and (result.timedOut or result.exitCode == EXIT_STATUS_UNAVAILABLE or legacyStatusTimeout) then
        if launching then
            if os.time() >= startupDeadline then
                launchFailed(noctalia.tr("state.launch_failed"), nil)
            else
                publish({ launching = true })
            end
        else
            publishUnavailable()
        end
    elseif result.exitCode == EXIT_NOT_RUNNING and not result.timedOut then
        if isStatus and launching then
            if os.time() >= startupDeadline then
                launchFailed(noctalia.tr("state.launch_failed"), nil)
            else
                publish({ launching = true })
            end
            return
        end
        healthySince = 0
        if not isStatus and job.allowLaunch and pendingAfterLaunch == nil then
            pendingAfterLaunch = { verb = job.verb, argument = job.argument, connector = job.connector }
            replayQueuedAt = os.time()
        end
        if lifecycle == "running" or lifecycle == "checking" then
            -- Under a conflict nothing restarts, so never say it will.
            if install.conflict then
                lifecycle, lifecycleDetail = "conflict", conflictDetail()
            else
                lifecycle = "restarting"
            end
        end
        publishStopped("")
        -- An attempt already planned stands; only a fresh outage is inspected.
        if restartAt == 0 or (isStatus and job.allowLaunch) then
            inspect(isStatus and job.allowLaunch == true)
        end
    elseif result.timedOut then
        if launching then
            launchFailed(noctalia.tr("state.launch_failed"), nil)
        elseif isStatus then
            publishStopped(noctalia.tr("state.timed_out"))
        else
            publishActionError(noctalia.tr("state.timed_out"))
        end
    elseif result.exitCode ~= 0 then
        local stderr = noctalia.string.trim(tostring(result.stderr or ""))
        local detail = if stderr ~= "" then stderr else noctalia.tr("state.failed")
        if launching then
            launchFailed(detail, result.exitCode)
        elseif isStatus then
            publishStopped(detail)
        else
            publishActionError(detail)
        end
    elseif isStatus then
        local replay = pendingAfterLaunch
        local replayFresh = replay ~= nil and os.time() - replayQueuedAt <= REPLAY_MAX_AGE_SECONDS
        pendingAfterLaunch = nil
        clearLaunch()
        running()
        local accepted = publishStatus(noctalia.string.trim(tostring(result.stdout or "")))
        if accepted and replayFresh then
            enqueue(replay.verb, replay.argument, false, replay.connector)
        end
    else
        enqueue("status", nil, false)
    end
end

-- `ctl open <page>` raises a running app on that page, or launches it with
-- --open-page when it is not running: one path, never a second process.
-- While a launch settles, further requests are held and the last page is
-- shown once.
openApp = function(page)
    local target = if type(page) == "string" and page ~= "" then page else "browse"
    if install.conflict then
        publishActionError(conflictDetail())
        return
    end
    if appOpen.inFlight or os.time() < appOpen.settleUntil then
        appOpen.pending = target
        applyInterval()
        return
    end
    local command = binary()
    if command == nil then
        publishActionError(noctalia.tr("state.missing_binary"))
        return
    end
    appOpen.inFlight = true
    appOpen.last = target
    local accepted = noctalia.runAsync(shellQuote(command) .. " ctl open " .. shellQuote(target), function(result)
        appOpen.inFlight = false
        if string.find(tostring(result.stdout or ""), "launch requested", 1, true) ~= nil then
            appOpen.settleUntil = os.time() + APP_SETTLE_SECONDS
        elseif result.timedOut or result.exitCode ~= 0 then
            local detail = noctalia.string.trim(tostring(result.stderr or ""))
            publishActionError(if detail ~= "" then detail else noctalia.tr("state.failed"))
        end
        applyInterval()
    end, APP_OPEN_TIMEOUT_MS)
    if not accepted then
        appOpen.inFlight = false
        publishActionError(noctalia.tr("state.failed"))
    end
end

local function flushAppOpen()
    if appOpen.pending == nil or appOpen.inFlight or os.time() < appOpen.settleUntil then
        return
    end
    local page = appOpen.pending
    appOpen.pending = nil
    openApp(page)
end

invoke = function(job)
    -- With two installs, only reading the status is allowed: any other verb
    -- could start, restart or reconfigure the wrong one.
    if install.conflict and job.verb ~= "status" then
        if job.verb ~= "health-sync" then
            publishActionError(conflictDetail())
        end
        return
    end
    if job.verb == "launch" then
        -- An explicit request: look now, and start now if it is simply down.
        if not launching then
            cancelSchedule()
            inspect(true)
        end
        return
    end

    local command = binary()
    if command == nil then
        table.clear(queue)
        publishStopped("")
        setLifecycle("not-installed", noctalia.tr("state.missing_binary"))
        return
    end

    local parts = { shellQuote(command) }
    if job.verb == "health-sync" then
        table.insert(parts, "--sync-runtime-health")
    else
        table.insert(parts, "ctl")
        if job.connector ~= nil and job.connector ~= "" then
            table.insert(parts, "on")
            table.insert(parts, shellQuote(job.connector))
        end
        table.insert(parts, job.verb)
        if job.argument ~= nil and job.argument ~= "" then
            table.insert(parts, shellQuote(job.argument))
        end
    end

    busy = true
    local started = noctalia.runAsync(table.concat(parts, " "), function(result)
        busy = false
        finish(job, result)
        pump()
    end, if launching and job.verb == "status" then STARTUP_CALL_TIMEOUT_MS else CALL_TIMEOUT_MS)
    if not started then
        busy = false
        if job.verb == "health-sync" then
            healthFailure({ stderr = noctalia.tr("state.failed") })
        elseif job.verb == "status" then
            publishStopped(noctalia.tr("state.failed"))
        else
            publishActionError(noctalia.tr("state.failed"))
        end
    end
end

pump = function()
    -- A job that is refused synchronously leaves the service not busy, so the
    -- next one runs at once: a queued status is never stranded behind it.
    while not busy and #queue > 0 do
        invoke(table.remove(queue, 1))
    end
end

function update()
    refreshInstall(false)
    -- A settings change zeroes the unit check: direct starts that are waiting
    -- (not mid-start) ask again at the next quiet moment.
    if unitMissing and unitCheckedAt == 0 and systemdManaged() and not busy and not launching
        and restartAt > 0 and scheduledAction == "start" and lifecycle ~= "conflict" then
        inspect(false)
    end
    applyInterval()
    flushAppOpen()
    if restartAt > 0 and not launching then
        local now = os.time()
        if now >= restartAt and not busy and #queue == 0 then
            runScheduled()
        end
        -- Keep polling at the configured rate meanwhile: systemd may bring
        -- the runtime back by itself.
        if now < nextPollAt then
            return
        end
        nextPollAt = now + configuredIntervalMs() // 1000
    end
    enqueue("status", nil, false)
end

function onConfigChanged()
    refreshInstall(true)
    unitCheckedAt = 0

    applyInterval()
    -- A new executable path may install or remove the runtime: look again.
    if TERMINAL[lifecycle] or lifecycle == "config-error" then
        cancelSchedule()
        directConfigError = false
        enqueue("status", nil, true)
    else
        enqueue("status", nil, false)
    end
end

-- Pressing Refresh while the installs conflict looks at them again at once;
-- the panel sends a status each time it opens, so not on every status.
local function recheckIfConflicted(verb)
    if verb == "status" and install.conflict then
        refreshInstall(true)
    end
end

function onIpc(event, payload)
    local verb = if event == "refresh" then "status" else tostring(event)
    recheckIfConflicted(verb)
    local argument = if type(payload) == "table" then payload.argument else payload
    enqueue(verb, if argument ~= nil then tostring(argument) else nil)
end

function onExit(_signal)
    noctalia.state.set(READY_KEY, false)
end

noctalia.state.watch(COMMAND_KEY, function(command)
    if type(command) == "table" and type(command.verb) == "string" then
        recheckIfConflicted(command.verb)
        enqueue(
            command.verb,
            if command.argument ~= nil then tostring(command.argument) else nil,
            nil,
            if type(command.connector) == "string" then command.connector else nil
        )
    end
end)

refreshInstall(true)
applyInterval()
publishStopped("")
noctalia.state.set(READY_KEY, true)
-- First ask the existing socket. A runtime that is not answering is started
-- at once (through the packaged user unit, or directly when an executable
-- override is set or there is no systemd), then kept up with backoff.
enqueue("status", nil, true)
