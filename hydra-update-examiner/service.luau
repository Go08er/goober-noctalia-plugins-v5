--!nonstrict
-- Singleton Hydra polling service for Noctalia v5.
--
-- The request-budgeted shell helper remains the network backend. This service
-- owns process lifecycle, settings, cooldowns, stale-result handling, and the
-- state channel consumed by every widget placement.

local STATUS_KEY = "hydra_status"
local COMMAND_KEY = "hydra_command"
local READY_KEY = "hydra_service_ready"
local STATUS_PROTOCOL = 2
local MINIMUM_REFRESH_SECONDS = 30
-- Noctalia cannot cancel runAsync work when the plugin unloads; it only kills
-- the command's process group when the 60-second callback timeout expires.
-- The helper therefore stops itself after 50 seconds. It also stops when
-- Noctalia itself exits or dies: it is told our PID, because its own parent
-- is the timeout wrapper, which outlives us. Disabling, reloading or
-- unloading the plugin leaves a running helper to its 50-second deadline.
-- Every request stays in this process group, and GNU timeout signals the
-- whole group with TERM at 55 seconds and KILL 3 seconds later.
local HELPER_DEADLINE_SECONDS = 50
-- Backoff for the automatic poll: each consecutive failed poll doubles the
-- wait, up to one hour, and never below the configured interval (an interval
-- already longer than an hour is left alone). A success returns to the
-- configured interval. Only polls the host's timer starts (update()) count.
-- The startup poll, the poll a settings change starts (and the re-run of one
-- it interrupted), a queued poll and anything started by Refresh or
-- force-refresh are forced polls: their failures change nothing, though a
-- success of any poll resets. Refresh and settings changes are not delayed.
local MAX_BACKOFF_SECONDS = 3600
local MAX_COUNTED_FAILURES = 16
local REQUIRED_COMMANDS = {
    "bash",
    "curl",
    "jq",
    "perl",
    "grep",
    "awk",
    "sed",
    "head",
    "date",
    "cat",
    "flock",
    "mkdir",
    "mv",
    "rm",
    "timeout",
}
local SUCCESS_STATES = { running = true, close = true, stalled = true, launched = true }

local inFlight = false
local activeForceNetwork = false
-- The configGeneration the running poll was started with.
local activeGeneration = 0
local pendingRefresh = false
local pendingForceNetwork = false
local configGeneration = 0
local lastStartedMonotonic = nil
local lastStartedWall = 0
local sequence = 0
local lastStatus = nil
local lastGoodStatus = nil
local activeConfigKey = ""
local consecutiveFailures = 0
local refresh

-- A widget can load concurrently with this service. Clear the process-lifetime
-- ready flag immediately so clicks are queued until the command watch exists.
noctalia.state.set(READY_KEY, false)

local function cfg(key)
    return noctalia.getConfig(key)
end

local function nowSeconds()
    return tonumber(noctalia.formatTime("%s")) or 0
end

-- Cooldowns measure elapsed time, so they use Luau's os.clock(), which is
-- monotonic (CLOCK_MONOTONIC on Linux). Wall time can be stepped back by a
-- clock correction and would then suppress polls until it caught up again.
local function monotonicSeconds()
    if type(os) == "table" and type(os.clock) == "function" then
        return tonumber(os.clock())
    end
    return nil
end

local function cooldownActive()
    local monotonic = monotonicSeconds()
    if monotonic ~= nil and lastStartedMonotonic ~= nil then
        return monotonic - lastStartedMonotonic < MINIMUM_REFRESH_SECONDS
    end
    -- Without a monotonic clock, a backward wall-clock step ends the cooldown.
    local now = nowSeconds()
    if lastStartedWall <= 0 or now <= 0 or now < lastStartedWall then
        return false
    end
    return now - lastStartedWall < MINIMUM_REFRESH_SECONDS
end

local function shellQuote(value)
    return "'" .. tostring(value):gsub("'", "'\"'\"'") .. "'"
end

local function copyStatus(source)
    if type(source) ~= "table" then
        return nil
    end

    return {
        protocol = source.protocol,
        config_key = source.config_key,
        sequence = source.sequence,
        state = source.state,
        text = source.text,
        tooltip = source.tooltip,
        url = source.url,
        channel = source.channel,
        loading = source.loading,
        stale = source.stale,
        error = source.error,
        updated_at = source.updated_at,
        poll_state = source.poll_state,
        observed_at = source.observed_at,
        stale_age_seconds = source.stale_age_seconds,
        last_good_state = source.last_good_state,
        last_good_tooltip = source.last_good_tooltip,
    }
end

local function publishStatus(status)
    sequence = sequence + 1
    status.protocol = STATUS_PROTOCOL
    status.config_key = activeConfigKey
    status.sequence = sequence
    lastStatus = status
    noctalia.state.set(STATUS_KEY, status)
end

local function initialStatus()
    return {
        protocol = STATUS_PROTOCOL,
        config_key = activeConfigKey,
        state = "idle",
        text = "HYD",
        tooltip = noctalia.tr("widget.not_fetched"),
        url = "",
        channel = "",
        loading = false,
        stale = false,
        error = "",
        updated_at = "",
        poll_state = "idle",
        observed_at = 0,
        stale_age_seconds = 0,
        last_good_state = "",
        last_good_tooltip = "",
    }
end

local function publishLoading()
    local status = copyStatus(lastStatus) or initialStatus()
    status.loading = true
    status.error = ""
    publishStatus(status)
end

local function staleTooltip(lastGoodTooltip, ageSeconds, detail)
    local ageMinutes = math.floor((tonumber(ageSeconds) or 0) / 60)
    return tostring(lastGoodTooltip)
        .. "\n\n"
        .. noctalia.tr("widget.last_known_age", { minutes = ageMinutes })
        .. "\n"
        .. noctalia.tr("widget.refresh_failed")
        .. "\n"
        .. tostring(detail)
end

local function publishError(message)
    local detail = tostring(message or noctalia.tr("widget.unavailable"))
    noctalia.log("hydra-update-examiner: " .. detail)

    if lastGoodStatus ~= nil then
        local status = copyStatus(lastGoodStatus)
        status.state = "stale"
        status.loading = false
        status.stale = true
        status.error = detail
        status.poll_state = "stale"
        local observedAt = tonumber(status.observed_at) or 0
        local now = nowSeconds()
        if observedAt > 0 and now >= observedAt then
            status.stale_age_seconds = now - observedAt
        end
        status.last_good_state = tostring(lastGoodStatus.state or "")
        status.last_good_tooltip = tostring(lastGoodStatus.tooltip or "")
        status.tooltip = staleTooltip(
            lastGoodStatus.tooltip or noctalia.tr("widget.unavailable"),
            status.stale_age_seconds,
            detail
        )
        publishStatus(status)
        return
    end

    publishStatus({
        state = "error",
        text = "ERR",
        tooltip = detail,
        url = "",
        channel = "",
        loading = false,
        stale = false,
        error = detail,
        updated_at = "",
        poll_state = "error",
        observed_at = 0,
        stale_age_seconds = 0,
        last_good_state = "",
        last_good_tooltip = "",
    })
end

local function applyRefreshInterval()
    local minutes = tonumber(cfg("refresh_interval_minutes")) or 60
    minutes = math.max(1, math.min(1440, minutes))
    local seconds = minutes * 60
    local backedOff = math.min(seconds * 2 ^ consecutiveFailures, MAX_BACKOFF_SECONDS)
    noctalia.setUpdateInterval(math.max(seconds, backedOff) * 1000)
end

-- Record how a poll ended. Only a change in the failure count touches the
-- host's timer.
--
-- Only automatic polls count toward the backoff when they fail: those the
-- host's timer starts. Every forced poll (startup, settings change, queued,
-- Refresh, IPC) that fails changes nothing, but one that succeeds still
-- returns to the configured interval.
local function recordPollOutcome(succeeded, automatic)
    if not succeeded and not automatic then
        return
    end
    local failures = if succeeded then 0 else math.min(consecutiveFailures + 1, MAX_COUNTED_FAILURES)
    if failures ~= consecutiveFailures then
        consecutiveFailures = failures
        applyRefreshInterval()
    end
end

local function selectedChannel()
    local preset = tostring(cfg("channel_preset") or "nixos-unstable")
    if preset ~= "custom" then
        return preset
    end

    local custom = noctalia.string.trim(tostring(cfg("custom_channel") or ""))
    if custom == "" then
        return nil
    end
    return custom
end

local function closeThreshold()
    local threshold = tonumber(cfg("close_threshold")) or 90
    return math.max(1, math.min(100, threshold))
end

local function resultConfigKey()
    return tostring(selectedChannel() or "<unset>") .. "|" .. tostring(closeThreshold())
end

local function missingCommand()
    for _, command in ipairs(REQUIRED_COMMANDS) do
        if not noctalia.commandExists(command) then
            return command
        end
    end
    return nil
end

local function inferState(data)
    -- The helper exposes polling lifecycle separately from presentation. A
    -- paused result still renders with the same v4-compatible visual state.
    local presentation = tostring(data.presentationState or data.presentation_state or "")
    if SUCCESS_STATES[presentation] or presentation == "error" then
        return presentation
    end

    local declared = tostring(data.state or "")
    if
        declared == "running"
        or declared == "close"
        or declared == "stalled"
        or declared == "launched"
        or declared == "error"
    then
        return declared
    end
    if declared == "published-paused" then
        return "launched"
    end
    if declared == "stale" then
        return "stale"
    end

    local text = tostring(data.text or "")
    if text == "Launched" then
        return "launched"
    end
    if text == "ERR" or text == "HYD" then
        return "error"
    end

    local readiness = tonumber(text:match("^(%d+)%%$"))
    local threshold = closeThreshold()
    if readiness ~= nil and readiness >= threshold then
        return "close"
    end
    return "running"
end

-- The helper reports stable keys and facts without wording. Everything a user
-- reads is translated here: errors.<key>, detail.<key>, gate_status.<key> and
-- the tooltip lines. `Launched` is the helper's protocol label for that state.
-- Translate a key the helper reported, e.g. gate_status.<key>. tools/validate.py
-- checks literal keys only; a test checks every key the helper can report.
local function trReported(group, key, params)
    return noctalia.tr(group .. "." .. tostring(key), params)
end

local function displayText(data)
    local text = tostring(data.text or "HYD")
    if text == "Launched" then
        return noctalia.tr("status.launched")
    end
    return text
end

local function errorText(data)
    local key = tostring(data.error or "")
    if key == "" then
        return ""
    end
    if key:match("^[%l_]+$") == nil then
        return key
    end
    local params = {}
    if type(data.errorParams) == "table" then
        for name, value in pairs(data.errorParams) do
            if type(name) == "string" then
                params[name] = tostring(value)
            end
        end
    end
    return trReported("errors", key, params)
end

local function factsTooltip(data, text)
    local facts = data.facts
    if type(facts) ~= "table" then
        return nil
    end
    local unknown = noctalia.tr("tooltip.unknown")
    local function fact(value)
        if value == nil or value == "" then
            return unknown
        end
        return tostring(value)
    end
    local gate = fact(facts.gateLabel)
    local status = trReported("gate_status", facts.gateStatus or "unknown")
    local channelRevision = if facts.channelRevision ~= nil and facts.channelRevision ~= ""
        then noctalia.tr("tooltip.channel_revision", { revision = tostring(facts.channelRevision) })
        else noctalia.tr("tooltip.channel_revision_unavailable", { revision = unknown })
    return table.concat({
        noctalia.tr("tooltip.headline", { channel = fact(data.channel), readiness = text }),
        trReported(
            "detail",
            facts.detail or "waiting_eval",
            { gate = gate, status = status, failed = fact(facts.gateFailed) }
        ),
        "",
        noctalia.tr(
            "tooltip.eval",
            { project = fact(facts.project), jobset = fact(facts.jobset), eval = fact(facts.evalId) }
        ),
        noctalia.tr("tooltip.gate", { gate = gate, status = status, build = fact(facts.gateBuild) }),
        noctalia.tr("tooltip.blockers", {
            failed = fact(facts.gateFailed),
            pending = fact(facts.gatePending),
            total = fact(facts.gateTotal),
        }),
        "",
        noctalia.tr("tooltip.progress", { percent = fact(facts.progressPercent) }),
        noctalia.tr("tooltip.pending", { pending = fact(facts.pending), total = fact(facts.total) }),
        noctalia.tr("tooltip.failed", { failed = fact(facts.failed) }),
        "",
        noctalia.tr("tooltip.eval_revision", { revision = fact(facts.evalRevision) }),
        channelRevision,
    }, "\n")
end

local function normalizeResult(data)
    local text = displayText(data)
    local rawState = tostring(data.pollState or data.poll_state or data.state or "")
    local state = inferState(data)
    local stale = data.stale == true or tostring(data.state or "") == "stale"
    if stale then
        state = "stale"
    end
    local detail = errorText(data)
    local summary = factsTooltip(data, text)
    local tooltip = summary
    if tooltip == nil then
        tooltip = noctalia.tr("widget.unavailable")
        if detail ~= "" then
            tooltip = tooltip .. "\n" .. detail
        end
    end
    local staleAge = math.max(0, tonumber(data.staleAgeSeconds or data.stale_age_seconds) or 0)
    if stale then
        tooltip = staleTooltip(tooltip, staleAge, detail)
    end
    local presentationState = tostring(
        data.presentationState
            or data.presentation_state
            or data.lastGoodState
            or data.last_good_state
            or ""
    )
    if not SUCCESS_STATES[presentationState] then
        presentationState = if SUCCESS_STATES[state] then state else ""
    end
    return {
        state = state,
        text = text,
        tooltip = tooltip,
        url = tostring(data.url or ""),
        channel = tostring(data.channel or selectedChannel() or ""),
        loading = false,
        stale = stale,
        error = detail,
        -- A stale helper payload already carries a precise age in its tooltip.
        -- Do not label the failed refresh itself as the update time.
        updated_at = if stale then "" else noctalia.formatTime("%H:%M:%S"),
        poll_state = rawState,
        observed_at = tonumber(data.observedAt or data.observed_at) or 0,
        stale_age_seconds = staleAge,
        last_good_state = if stale then presentationState else "",
        last_good_tooltip = if stale then tostring(summary or "") else "",
    }
end

local function runPendingRefresh()
    if not pendingRefresh then
        return
    end
    local forceNetwork = pendingForceNetwork
    pendingRefresh = false
    pendingForceNetwork = false
    refresh(true, forceNetwork)
end

refresh = function(force, forceNetwork)
    if inFlight then
        if force or forceNetwork then
            -- A Refresh (forceNetwork) or forced poll that arrives while a
            -- poll runs waits for it and then runs once, like the poll a
            -- settings change queues; it is not dropped. Duplicate widget
            -- placements can emit the same IPC command in a burst. One
            -- already-forced fetch satisfies all of them, but only for the
            -- settings it was started with: after a channel change the
            -- running fetch is for the old channel, so the Refresh is queued
            -- and the rerun for the new settings bypasses the cache too.
            if forceNetwork and activeForceNetwork and activeGeneration == configGeneration then
                return
            end
            -- A Refresh click keeps the click cooldown, measured from the
            -- running poll's start like any other click: inside it the click
            -- is refused, not queued. (force-refresh and a settings change
            -- are force = true and bypass it, as they do when idle.)
            if not force and cooldownActive() then
                return
            end
            pendingRefresh = true
            if forceNetwork then
                pendingForceNetwork = true
            end
        end
        return
    end

    if not force and cooldownActive() then
        return
    end

    local channel = selectedChannel()
    if channel == nil then
        publishError(noctalia.tr("widget.empty_custom_channel"))
        return
    end

    local command = missingCommand()
    if command ~= nil then
        publishError(noctalia.tr("widget.missing_dependency", { command = command }))
        return
    end

    local pluginDirectory = noctalia.pluginDir()
    if pluginDirectory == nil or pluginDirectory == "" then
        publishError(noctalia.tr("widget.missing_backend"))
        return
    end

    local helper = pluginDirectory .. "/scripts/hydra-channel-progress"
    if not noctalia.fileExists(helper) then
        publishError(noctalia.tr("widget.missing_backend"))
        return
    end

    local threshold = closeThreshold()
    local commandParts = {
        "timeout",
        "-k",
        "3s",
        "55s",
        "bash",
        shellQuote(helper),
        "--deadline-seconds",
        tostring(HELPER_DEADLINE_SECONDS),
        "--channel",
        shellQuote(channel),
        "--close-threshold",
        shellQuote(tostring(threshold)),
        -- The shell expands this to the process that ran it: the host.
        "--parent-pid",
        '"$PPID"',
    }
    if forceNetwork then
        table.insert(commandParts, "--force-refresh")
    end
    local shellCommand = table.concat(commandParts, " ")

    inFlight = true
    activeForceNetwork = forceNetwork == true
    lastStartedMonotonic = monotonicSeconds()
    lastStartedWall = nowSeconds()
    local generation = configGeneration
    activeGeneration = generation
    local automatic = not force and not forceNetwork
    publishLoading()

    -- The host accepts a third callback timeout (clamped to 60s). The helper's
    -- own deadline and the GNU timeout above both end the work before it.
    local launched = noctalia.runAsync(shellCommand, function(result)
        inFlight = false
        activeForceNetwork = false

        if generation ~= configGeneration then
            -- The settings changed under this poll: run again with the new
            -- ones, keeping a Refresh that was waiting for it.
            local waitingForceNetwork = pendingForceNetwork
            pendingRefresh = false
            pendingForceNetwork = false
            refresh(true, waitingForceNetwork)
            return
        end

        if result.timedOut or result.exitCode == 124 then
            recordPollOutcome(false, automatic)
            publishError(noctalia.tr("widget.command_timed_out"))
            runPendingRefresh()
            return
        end

        if result.stdoutTruncated or result.stderrTruncated then
            recordPollOutcome(false, automatic)
            publishError(noctalia.tr("widget.output_truncated"))
            runPendingRefresh()
            return
        end

        if result.exitCode ~= 0 then
            recordPollOutcome(false, automatic)
            local stderr = noctalia.string.trim(tostring(result.stderr or ""))
            if #stderr > 1000 then
                stderr = stderr:sub(1, 1000) .. "..."
            end
            publishError(if stderr ~= "" then stderr else noctalia.tr("widget.command_failed"))
            runPendingRefresh()
            return
        end

        local raw = noctalia.string.trim(tostring(result.stdout or ""))
        local data, decodeError = noctalia.json.decode(raw)
        if type(data) ~= "table" then
            recordPollOutcome(false, automatic)
            local detail = noctalia.tr("widget.invalid_json")
            if decodeError ~= nil and tostring(decodeError) ~= "" then
                detail = detail .. " " .. tostring(decodeError)
            end
            publishError(detail)
            runPendingRefresh()
            return
        end

        local status = normalizeResult(data)
        -- A stale or error result means Hydra could not be reached, except
        -- refresh_in_progress: another session holds the cache lock and is
        -- fetching, which says nothing about Hydra, so it counts for nothing.
        -- With the lock held but a cache under a minute old, the helper
        -- instead returns an ordinary fresh result. That is a success here,
        -- on purpose: the other session has just fetched successfully.
        if SUCCESS_STATES[status.state] then
            recordPollOutcome(true, automatic)
        elseif
            (status.state == "stale" or status.state == "error")
            and tostring(data.error or "") ~= "refresh_in_progress"
        then
            recordPollOutcome(false, automatic)
        end
        if status.state == "error" and lastGoodStatus ~= nil then
            publishError(status.tooltip)
        else
            publishStatus(status)
            if SUCCESS_STATES[status.state] then
                lastGoodStatus = copyStatus(status)
            elseif
                status.state == "stale"
                and lastGoodStatus == nil
                and SUCCESS_STATES[status.last_good_state]
            then
                -- A fresh service process can receive a stale disk-cache
                -- result before it has an in-memory success. Reconstruct the
                -- underlying good status so a later service-level error does
                -- not blank the widget.
                lastGoodStatus = copyStatus(status)
                lastGoodStatus.state = status.last_good_state
                lastGoodStatus.tooltip = status.last_good_tooltip or status.tooltip
                lastGoodStatus.stale = false
                lastGoodStatus.error = ""
                lastGoodStatus.poll_state = "restored"
                lastGoodStatus.stale_age_seconds = 0
            end
        end
        runPendingRefresh()
    end, 60000)

    if not launched then
        inFlight = false
        activeForceNetwork = false
        recordPollOutcome(false, automatic)
        publishError(noctalia.tr("widget.command_failed"))
    end
end

local function openHydra()
    local url = if type(lastStatus) == "table" then tostring(lastStatus.url or "") else ""
    if url == "" or url:match("^https://hydra%.nixos%.org/") == nil then
        noctalia.notifyError(noctalia.tr("widget.title"), noctalia.tr("widget.open_failed"))
        return
    end
    if not noctalia.commandExists("xdg-open") then
        noctalia.notifyError(
            noctalia.tr("widget.title"),
            noctalia.tr("widget.missing_dependency", { command = "xdg-open" })
        )
        return
    end

    local launched = noctalia.runAsync("xdg-open " .. shellQuote(url), function(result)
        if result.exitCode ~= 0 then
            noctalia.notifyError(noctalia.tr("widget.title"), noctalia.tr("widget.open_failed"))
        end
    end)
    if not launched then
        noctalia.notifyError(noctalia.tr("widget.title"), noctalia.tr("widget.open_failed"))
    end
end

function update()
    refresh(false, false)
end

function onConfigChanged()
    configGeneration = configGeneration + 1
    consecutiveFailures = 0
    applyRefreshInterval()
    local nextConfigKey = resultConfigKey()
    if nextConfigKey ~= activeConfigKey then
        activeConfigKey = nextConfigKey
        lastStatus = nil
        lastGoodStatus = nil
        publishStatus(initialStatus())
    end
    if inFlight then
        pendingRefresh = true
    else
        refresh(true, false)
    end
end

function onIpc(event, _payload)
    if event == "refresh" then
        -- A user refresh keeps the click cooldown but bypasses helper TTLs.
        refresh(false, true)
    elseif event == "force-refresh" then
        refresh(true, true)
    elseif event == "open" then
        openHydra()
    elseif event == "status" and lastStatus ~= nil then
        publishStatus(copyStatus(lastStatus))
    else
        noctalia.log("hydra-update-examiner: unknown command '" .. tostring(event) .. "'")
    end
end

function onExit(_signal)
    -- Noctalia calls onExit before unloading an entry. Clear the handshake so
    -- a surviving widget queues clicks until the replacement service is ready.
    noctalia.state.set(READY_KEY, false)
end

applyRefreshInterval()
activeConfigKey = resultConfigKey()

local existing = noctalia.state.get(STATUS_KEY)
if type(existing) == "table" and existing.protocol == STATUS_PROTOCOL and existing.config_key == activeConfigKey then
    sequence = tonumber(existing.sequence) or 0
    lastStatus = copyStatus(existing)
    if SUCCESS_STATES[existing.state] and tostring(existing.updated_at or "") ~= "" then
        lastGoodStatus = copyStatus(existing)
    elseif
        existing.state == "stale"
        and SUCCESS_STATES[existing.last_good_state]
        and (
            tostring(existing.updated_at or "") ~= ""
            or (tonumber(existing.observed_at) or 0) > 0
        )
    then
        lastGoodStatus = copyStatus(existing)
        lastGoodStatus.state = existing.last_good_state
        lastGoodStatus.tooltip = existing.last_good_tooltip or existing.tooltip
        lastGoodStatus.stale = false
        lastGoodStatus.error = ""
        lastGoodStatus.poll_state = "restored"
        lastGoodStatus.stale_age_seconds = 0
    end
else
    publishStatus(initialStatus())
end

noctalia.state.watch(COMMAND_KEY, function(command)
    local action = if type(command) == "table" then command.action else command
    if type(action) == "string" then
        onIpc(action, command)
    end
end)
noctalia.state.set(READY_KEY, true)

refresh(true, false)
