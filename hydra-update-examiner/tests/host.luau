-- A stand-in for Noctalia: a clock, settings, state, files, processes, what is
-- drawn, and an HTTP call that answers from `web`. JSON is written as Luau, so
-- its shape is real and its syntax is not; the VM test runs the plugin on
-- Noctalia's own. It must never do more for the plugin than Noctalia does: each
-- entry has its own modules, and a panel is ticked only while it is open and has
-- asked for it.

local wall, mono = 1797600000, 5000 -- 18 Dec 2026, 13:20 UTC
local year, month = 2026, 12
local config = {
    channel_preset = "nixos-unstable", refresh_interval_minutes = 60, close_threshold = 90, bar_builds = 5000,
    update_command = "echo 'new'", clean_command = CLEAN, optimize_command = "nix-store --optimise",
    use_my_shell = true, display_mode = "always", running_color = "primary", close_color = "primary", launched_color = "primary",
    stalled_color = "error", running_glyph = "", close_glyph = "", launched_glyph = "download", stalled_glyph = "alert-circle",
}
local INSTALLED = "/nix/var/nix/profiles/system/nixos-version"
local files = { ["plugin.toml"] = '\nversion = "9.8.7"\n', [INSTALLED] = "27.05.20261216.23bf328\n" }
local links = { "system", "system-907-link", "system-908-link", "system-909-link", "default" }
local processes, terminals, hasTerminal = {}, {}, true
local state, watchers = {}, {}
local intervals, asked, headers, launched, logged, notices, errors = {}, {}, {}, {}, {}, {}, {}
local settingsOpened, vertical = 0, false
local panelTree, panelTicks, panelSeconds, panelOpen, barTree, barTooltip = nil, false, false, false, nil, nil
local chunks = {} -- the plugin's modules, not run yet
local held = nil -- set to {} to answer by hand with release()
local date, time = os.date, os.time
local os = { clock = function() return mono end, time = time }

-- As JSON has it: a list, or names with values. Anything else in a table is lost.
local function write(value)
    if type(value) ~= "table" then
        return if type(value) == "string" then string.format("%q", value) else tostring(value)
    end
    local parts = {}
    for _, item in ipairs(value) do
        table.insert(parts, write(item))
    end
    if #parts == 0 then
        for key, item in value do
            if type(key) == "string" then
                table.insert(parts, `[{write(key)}]={write(item)}`)
            end
        end
    end
    return "{" .. table.concat(parts, ",") .. "}"
end

local REVISION = "efeb377579cc96b7d59aa55e433d4e99b1470a3a"
local OLDER = "23bf3288d87fd6d46b0f2ef6e7050b770839f5d6"

-- What the servers say. `web.down` names requests that fail.
local web = {
    revision = { ["nixos-unstable"] = OLDER },
    id = 1833040,
    counts = { 157659, 2833, 247 },
    gate = { id = 357847233, finished = 0, buildstatus = 2, starttime = 1797584430, nixname = "nixos-27.05pre1144882.efeb377579cc" },
    parts = { ok = 204, failed = 0, waiting = 3 },
    jobs = {
        [205] = "nixos.iso_graphical.aarch64-linux", [206] = "nixos.tests.chromium.aarch64-linux",
        [207] = "nixos.tests.firefox-esr-unwrapped.aarch64-linux",
    },
    down = {},
}

local function answer(url)
    local name = url:match("^https://channels%.nixos%.org/(.+)/git%-revision$")
    if name ~= nil then
        return "revision", web.revision[name], if web.revision[name] ~= nil then 200 else 404
    elseif url:match("^https://hydra%.nixos%.org/jobset/[%w-]+/[%w.-]+/evals$") then
        local page = EVALS:gsub("1833040", web.id)
        for index, badge in { "157659", "2833", "247" } do
            page = page:gsub(">" .. badge .. "<", ">" .. web.counts[index] .. "<")
        end
        return "evals", web.page or page, 200
    elseif url == `https://hydra.nixos.org/eval/{web.id}/job/tested` or url == `https://hydra.nixos.org/eval/{web.id}/job/unstable` then
        return "gate", if type(web.gate) == "table" then write(web.gate) else web.gate, if web.gate ~= nil then 200 else 404
    elseif type(web.gate) == "table" and url == `https://hydra.nixos.org/build/{web.gate.id}/constituents` then
        if type(web.parts) ~= "table" then
            return "parts", web.parts, 200
        end
        local builds = {}
        local function add(count, finished, status)
            for _ = 1, count or 0 do
                table.insert(builds, { id = #builds + 1, job = web.jobs[#builds + 1] or "job" .. #builds + 1, finished = finished, buildstatus = status })
            end
        end
        add(web.parts.ok, 1, 0)
        add(web.parts.failed, 1, 1)
        add(web.parts.waiting, 0, nil)
        return "parts", write(builds), 200
    end
    error("asked for " .. url)
end

-- Noctalia hands state out as JSON: nobody shares a table.
local function copy(value)
    return if value == nil then nil else loadstring("return " .. write(value))()
end

local noctalia
noctalia = {
    getConfig = function(key) return config[key] end,
    formatTime = function(pattern, at)
        return if pattern == "%s" then tostring(wall)
            elseif pattern == "%Y-%m" then string.format("%d-%02d", year, month)
            else (date("!" .. pattern:gsub("{:(.-)}", "%1"):gsub("%%%-", "%%"), at or wall):gsub(" 0", " "))
    end,
    timeFormat = function() return "{:%H:%M}" end,
    tr = function(key, params)
        local text = TEXTS[key]
        assert(text ~= nil, "no text for " .. key)
        return (text:gsub("{([%w_]+)}", function(name)
            assert(params ~= nil and params[name] ~= nil, `no {name} for {key}`)
            return tostring(params[name])
        end))
    end,
    trp = function(key, count, params)
        params = if params ~= nil then table.clone(params) else {}
        params.count = count
        return noctalia.tr(key .. (if count == 1 then ".one" else ".other"), params)
    end,
    log = function(message) table.insert(logged, message) end,
    notify = function(_, message) table.insert(notices, message) end,
    notifyError = function(_, message) table.insert(errors, message) end,
    setUpdateInterval = function(milliseconds) table.insert(intervals, milliseconds) end,
    openSettings = function() settingsOpened += 1 end,
    runAsync = function(command) table.insert(launched, command) return true end,
    runInTerminal = function(script) table.insert(terminals, script) return hasTerminal end,
    processMatches = function(callback, needle)
        local found = false
        for _, line in processes do
            found = found or line:find(needle, 1, true) ~= nil
        end
        callback(found)
    end,
    listDir = function(path) return if path == "/nix/var/nix/profiles" then links else nil end,
    readFile = function(path) return files[path] end,
    writeFile = function(path, text) files[path] = text return true end,
    pluginDataDir = function() return "/data" end,
    string = { trim = function(text) return text:match("^%s*(.-)%s*$") end },
    json = {
        encode = write,
        decode = function(text)
            local read = loadstring("return " .. text)
            return if read ~= nil then read() else nil
        end,
    },
    http = function(request, callback)
        assert(request.follow_redirects)
        table.insert(headers, table.concat(request.headers, "\n"))
        local name, body, status = answer(request.url)
        table.insert(asked, name)
        local failed = web.down[name]
        local function reply()
            callback(if failed then { ok = false, status = 0, body = "" } else { ok = true, status = status, body = body or "" })
        end
        if held ~= nil then
            table.insert(held, reply)
        else
            reply()
        end
        return true
    end,
    state = {
        get = function(key) return copy(state[key]) end,
        set = function(key, value)
            state[key] = copy(value)
            for _, watcher in watchers[key] or {} do
                watcher(copy(value))
            end
        end,
        watch = function(key, callback)
            watchers[key] = watchers[key] or {}
            table.insert(watchers[key], callback)
        end,
    },
}

local ui = setmetatable({}, { __index = function(_, kind)
    return function(props, children) return { kind = kind, props = props, children = children or {} } end
end })
local panel = {
    render = function(tree) panelTree = tree end,
    setNeedsFrameTick = function(needs) panelTicks = needs end,
    setWantsSecondTicks = function(wants) panelSeconds = wants end,
    close = function() panelOpen = false end,
}
local barWidget = {
    render = function(tree) barTree = tree end,
    setTooltip = function(text) barTooltip = text end,
    isVertical = function() return vertical end,
}

-- Every node of a drawing, in reading order.
local function nodes(tree, found)
    found = found or {}
    table.insert(found, tree)
    for _, child in tree.children do
        nodes(child, found)
    end
    return found
end

-- What a drawing says: its texts, and its glyphs by name.
local function reads(tree)
    local said = {}
    for _, node in nodes(tree) do
        if node.kind == "label" and node.props.text ~= "" then
            table.insert(said, node.props.text)
        elseif node.kind == "glyph" then
            table.insert(said, `<{node.props.name}>`)
        end
    end
    return table.concat(said, " | ")
end

-- A node by its key, its text or its glyph.
local function find(tree, name)
    for _, node in nodes(tree) do
        if node.props.key == name or node.props.text == name or node.props.glyph == name then
            return node
        end
    end
    error("nothing is called " .. name)
end

local function newModules()
    return setmetatable({}, { __index = function(loaded, path)
        loaded[path] = chunks[path]()
        return loaded[path]
    end })
end

-- Each entry has its own globals, as in Noctalia.
local function entry(run)
    local globals = setmetatable({}, { __index = getfenv(0) })
    setfenv(run, globals)
    run()
    return globals
end

local function release()
    local waiting = held
    held = nil
    for _, reply in waiting do
        reply()
    end
end

local function wait(seconds)
    wall += seconds
    mono += seconds
end

local function status() return state.hue_status end

-- The requests made since the last call, as one string.
local function since()
    local text = table.concat(asked, " ")
    table.clear(asked)
    return text
end

local function equal(got, want)
    if got ~= want then
        error(`got {got}, want {want}`, 2)
    end
end
