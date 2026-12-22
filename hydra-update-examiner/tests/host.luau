-- A stand-in for Noctalia: a clock, settings, state, one file, and an HTTP
-- call that answers from `web`. JSON is written as Luau, so its shape is real
-- and its syntax is not; the VM test runs the plugin on Noctalia's own.

local wall, mono = 1797600000, 5000 -- 18 Dec 2026, 13:20 UTC
local year, month = 2026, 12
local config = { channel_preset = "nixos-unstable", refresh_interval_minutes = 60, close_threshold = 90 }
local files = { ["plugin.toml"] = '\nversion = "9.8.7"\n' }
local state, watchers = {}, {}
local intervals, asked, headers, launched, logged, errors = {}, {}, {}, {}, {}, {}
local held = nil -- set to {} to answer by hand with release()
local os = { clock = function() return mono end }

local function write(value)
    if type(value) ~= "table" then
        return if type(value) == "string" then string.format("%q", value) else tostring(value)
    end
    local parts = {}
    for key, item in value do
        table.insert(parts, `[{write(key)}]={write(item)}`)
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
                table.insert(builds, { id = #builds + 1, job = "job" .. #builds + 1, finished = finished, buildstatus = status })
            end
        end
        add(web.parts.ok, 1, 0)
        add(web.parts.failed, 1, 1)
        add(web.parts.waiting, 0, nil)
        return "parts", write(builds), 200
    end
    error("asked for " .. url)
end

local noctalia
noctalia = {
    getConfig = function(key) return config[key] end,
    formatTime = function(pattern, at)
        return if pattern == "%s" then tostring(wall)
            elseif pattern == "%Y-%m" then string.format("%d-%02d", year, month)
            else "at " .. (at or wall)
    end,
    tr = function(key, params)
        local text = TEXTS[key]
        assert(text ~= nil, "no text for " .. key)
        return (text:gsub("{([%w_]+)}", function(name)
            assert(params ~= nil and params[name] ~= nil, `no {name} for {key}`)
            return tostring(params[name])
        end))
    end,
    log = function(message) table.insert(logged, message) end,
    notifyError = function(_, message) table.insert(errors, message) end,
    setUpdateInterval = function(milliseconds) table.insert(intervals, milliseconds) end,
    commandExists = function() return true end,
    runAsync = function(command) table.insert(launched, command) return true end,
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
        get = function(key) return state[key] end,
        set = function(key, value)
            state[key] = value
            if watchers[key] ~= nil then
                watchers[key](value)
            end
        end,
        watch = function(key, callback) watchers[key] = callback end,
    },
}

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

local function status() return state.hydra_status end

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
