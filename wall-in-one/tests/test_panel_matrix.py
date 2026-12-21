"""Fixture matrix: the real service, panel and widget in one mock host chain.

For every fixture in `companion_fixtures.py`, `service.luau` decodes the
runtime status and publishes shared state exactly as it would in Noctalia.
That published state is then fed to `panel.luau` and `widget.luau`, whose
rendered trees are checked for the owner's wording and whose buttons are
pressed to check the commands they send. Nothing runs outside the Luau
process; there are no sockets, services or desktop sessions.

Set WIO_PANEL_DUMP=<dir> to also write each rendered panel as an indented
text tree (structure and copy, no pixels).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any

import companion_fixtures
from luau_modules import module_shim

ROOT = Path(__file__).resolve().parents[1]
MEDIA = "/fixture-media"
# Pictures the mock host reports as present: two card thumbnails and one
# playlist cover. Every other path takes the glyph fallback.
EXISTING = [
    f"{MEDIA}/thumbs/lily-pond.png",
    f"{MEDIA}/thumbs/rainy-window.png",
    f"{MEDIA}/lily-pond-still.png",
]


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def to_luau(value: Any) -> str:
    """A JSON value as a Luau constructor. JSON null becomes an absent key."""
    if value is None:
        return "nil"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "{" + ", ".join(to_luau(item) for item in value) + "}"
    if isinstance(value, dict):
        fields = [f"[{json.dumps(key)}] = {to_luau(item)}" for key, item in value.items() if item is not None]
        return "{" + ", ".join(fields) + "}"
    raise TypeError(type(value))


def flatten(value: dict[str, Any], prefix: str = "") -> dict[str, str]:
    flat: dict[str, str] = {}
    for key, child in value.items():
        dotted = f"{prefix}.{key}" if prefix else key
        if isinstance(child, dict):
            flat.update(flatten(child, dotted))
        else:
            flat[dotted] = child
    return flat


SERIALIZE = r"""
local function serialize(value)
    local kind = type(value)
    if kind == "table" then
        local parts, count = {}, #value
        for index = 1, count do
            table.insert(parts, serialize(value[index]))
        end
        local keys = {}
        for key in pairs(value) do
            if not (type(key) == "number" and key >= 1 and key <= count and key % 1 == 0) then
                table.insert(keys, key)
            end
        end
        table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)
        for _, key in ipairs(keys) do
            table.insert(parts, "[" .. serialize(key) .. "] = " .. serialize(value[key]))
        end
        return "{" .. table.concat(parts, ", ") .. "}"
    elseif kind == "string" then
        return string.format("%q", value)
    elseif kind == "number" or kind == "boolean" then
        return tostring(value)
    end
    return "nil"
end
"""

# Translates with the real English strings and fails on a missing key or an
# unfilled placeholder, so the assertions below read like the panel does.
TRANSLATE = r"""
local function translate(key, subst)
    local text = TRANSLATIONS[key]
    assert(text ~= nil, "missing translation " .. tostring(key))
    for name, value in pairs(subst or {}) do
        text = string.gsub(text, "{" .. name .. "}", function() return tostring(value) end)
    end
    assert(string.find(text, "{[%a_]+}") == nil, "unfilled placeholder in " .. key .. ": " .. text)
    return text
end
"""

SERVICE_HOST = r"""
local calls, intervals, logs, watchers = {}, {}, {}, {}
local states = {}
local now = 100
-- The packaged installation: no executable override, a user unit.
local configuredBinary = ""
local systemctlAvailable = true
local env = { HOME = "/home/tester", XDG_RUNTIME_DIR = "/run/user/1000" }
local fixtureStatus = nil
local os = { time = function() return now end }
local noctalia = {
    getConfig = function(key)
        if key == "binary_path" then return configuredBinary end
        if key == "refresh_interval_seconds" then return 15 end
        return nil
    end,
    string = { trim = function(value) return string.match(tostring(value), "^%s*(.-)%s*$") end },
    expandPath = function(path) return path end,
    getenv = function(name) return env[name] end,
    fileExists = function(_path) return false end,
    commandExists = function(name)
        if name == "systemctl" then return systemctlAvailable end
        return name == "wall-in-one" or name == "wall-in-one-service"
    end,
    json = {
        decode = function(raw)
            if raw == "RUNTIME_STATUS" then return fixtureStatus end
            return nil, "fixture rejected malformed JSON"
        end,
    },
    setUpdateInterval = function(value) table.insert(intervals, value) end,
    runAsync = function(command, callback, timeout)
        table.insert(calls, { command = command, callback = callback, timeout = timeout })
        return true
    end,
    tr = translate,
    log = function(message) table.insert(logs, message) end,
    state = {
        get = function(key) return states[key] end,
        set = function(key, value)
            states[key] = value
            if watchers[key] ~= nil then watchers[key](value) end
        end,
        watch = function(key, callback) watchers[key] = callback end,
    },
}
"""

SERVICE_RUN = r"""
local healthy = { timedOut = false, exitCode = 0, stdout = "RUNTIME_STATUS", stderr = "" }
local LOCK_INDEX = ({ ["runtime-guard"] = 1, ["deployed-upgrade"] = 2, ["profile"] = 3 })[LOCK or ""]
local starts = 0
-- The runtime answers until the fixture takes over.
local statusExit = 0
-- Answers a call as the fixture's fake app, fake systemctl and real locks.
local function respond(command)
    if string.find(command, "ctl status", 1, true) then
        if statusExit == 0 then return healthy end
        return { timedOut = false, exitCode = statusExit, stdout = "", stderr = STDERR }
    elseif string.find(command, "systemctl --user show", 1, true) then
        return { timedOut = false, exitCode = 0, stdout = UNIT_TEXT, stderr = "" }
    elseif string.find(command, "wall-in-one-lock-probe", 1, true) then
        local lines = {}
        for index = 1, 3 do
            table.insert(lines, if index == LOCK_INDEX then "F " .. (4000 + index) .. " /home" else "F -")
        end
        table.insert(lines, "M 0:40 /home")
        if LOCK_INDEX ~= nil then
            table.insert(lines, "L 00:28:" .. (4000 + LOCK_INDEX) .. " 4242")
        end
        return { timedOut = false, exitCode = 0, stdout = table.concat(lines, "\n") .. "\n", stderr = "" }
    elseif string.find(command, "systemctl --user start", 1, true) then
        starts += 1
        return START_RESULT
    end
    return { timedOut = false, exitCode = 0, stdout = "", stderr = "" }
end
local answered = {}
local function pending()
    for index = #calls, 1, -1 do
        if calls[index].callback ~= nil and not answered[index] then return index end
    end
    return nil
end
local function drain()
    local index = pending()
    while index ~= nil do
        answered[index] = true
        calls[index].callback(respond(calls[index].command))
        index = pending()
    end
end
-- Loading the plugin probes a healthy runtime, so nothing is started.
fixtureStatus = BEFORE_STATUS
drain()
assert(states[STATE_KEY].running == true and starts == 0)
fixtureStatus = FIXTURE_STATUS or BEFORE_STATUS
statusExit = EXIT
if SETTLE == nil then
    update()
    drain()
else
    -- A stopped runtime: the next poll notices, then look now, as the VM
    -- does, and let the keep-alive run until it reaches the state to capture.
    update()
    drain()
    onIpc("launch", nil)
    drain()
    for _ = 1, 120 do
        if states[STATE_KEY].lifecycle == SETTLE and starts >= STARTS
            and (SETTLE ~= "restarting" or states[STATE_KEY].restartAt > now) then
            break
        end
        now += 1
        update()
        drain()
    end
    assert(states[STATE_KEY].lifecycle == SETTLE, "settled in " .. tostring(states[STATE_KEY].lifecycle))
    assert(starts == STARTS, "started " .. starts .. " times")
end
for index, call in ipairs(calls) do
    assert(not string.find(call.command, "systemctl", 1, true)
        or string.find(call.command, "systemctl --user show wall-in-one.service", 1, true)
        or string.find(call.command, "systemctl --user start wall-in-one.service", 1, true)
        or string.find(call.command, "systemctl --user reset-failed wall-in-one.service", 1, true),
        "unexpected systemctl call: " .. call.command)
end
"""

PANEL_HOST = r"""
local states = { wall_in_one_state = STATE, wall_in_one_menu = MENU }
local commands, watches = {}, {}
local tree, closed = nil, 0
local existing = {}
for _, path in ipairs(EXISTING) do existing[path] = true end
local os = { time = function() return MENU.observedAt or 0 end }
local ticks = {}
local menus = {}
local noctalia = {
    tr = translate,
    getConfig = function(key)
        if key == "color" then return "on_surface" end
        if key == "stopped_color" then return "on_surface_variant" end
        if key == "display_mode" then return "always" end
        return nil
    end,
    fileExists = function(path) return existing[path] == true end,
    outputs = function() return { { name = "eDP-1", description = "BOE 0x0BCA" }, { name = "eDP-2", description = "" } } end,
    setUpdateInterval = function(_value) end,
    state = {
        get = function(key) return states[key] end,
        set = function(key, value)
            states[key] = value
            if key == "wall_in_one_command" then table.insert(commands, value) end
            if watches[key] ~= nil then watches[key](value) end
        end,
        watch = function(key, callback) watches[key] = callback end,
    },
}
-- Noctalia 5.2, the oldest supported, has no ui.segmented.
local ui = setmetatable({}, { __index = function(_table, kind)
    if kind == "segmented" and not NEWER_HOST then return nil end
    return function(props, children) return { kind = kind, props = props or {}, children = children or {} } end
end })
local panel = {
    render = function(value) tree = value end,
    close = function() closed += 1 end,
    setWantsSecondTicks = function(wanted) table.insert(ticks, wanted) end,
    openContextMenu = function(request) table.insert(menus, request) return true end,
}
local barText, barTooltip = "", ""
local barWidget = setmetatable({
    setText = function(value) barText = value end,
    setTooltip = function(value) barTooltip = value end,
}, { __index = function() return function() end end })

local function walk(node, visit)
    if type(node) ~= "table" then return end
    visit(node)
    for _, child in ipairs(node.children or {}) do walk(child, visit) end
end
local function all(predicate)
    local found = {}
    walk(tree, function(node) if predicate(node) then table.insert(found, node) end end)
    return found
end
local function one(predicate, what)
    local found = all(predicate)
    assert(#found >= 1, "not rendered: " .. what)
    return found[1]
end
local function hasText(text)
    return #all(function(node) return node.props.text == text end) > 0
end
local function anyTextContains(fragment)
    return #all(function(node)
        return type(node.props.text) == "string" and string.find(node.props.text, fragment, 1, true) ~= nil
    end) > 0
end
local function button(text)
    return one(function(node) return node.kind == "button" and node.props.text == text end, "button " .. text)
end
local function tooltip(text)
    return one(function(node) return node.kind == "button" and node.props.tooltip == text end, "tooltip " .. text)
end
local function keyed(key)
    return one(function(node) return node.props.key == key end, "key " .. key)
end
local function click(node)
    assert(node.props.enabled ~= false, "clicked a disabled control")
    assert(type(node.props.onClick) == "function", "control has no click closure")
    node.props.onClick()
end
local function last()
    return commands[#commands]
end
-- Right-clicks a button and returns the menu it opened.
local function rightClick(node)
    assert(type(node.props.onRightClick) == "function", "no right-click menu")
    node.props.onRightClick()
    local request = menus[#menus]
    assert(request.onActivate == "onContextMenu")
    return request
end
local function item(request, label)
    for _, entry in ipairs(request.items) do
        if entry.label == label then return entry end
    end
    return nil
end
-- A stopped service: the header's status line, one status card and the
-- footer links, with nothing that cannot work.
local function onlyStatusCard(kind)
    local body = keyed("body")
    assert(#body.children == 1, "a stopped panel shows " .. #body.children .. " things, not one card")
    assert(body.children[1].props.key == "message-" .. kind, tostring(body.children[1].props.key))
    for _, key in ipairs({ "transport", "scope", "playlists-title", "playlists-empty" }) do
        assert(#all(function(n) return n.props.key == key end) == 0, key .. " shown while stopped")
    end
    assert(#all(function(n) return type(n.props.key) == "string" and string.sub(n.props.key, 1, 7) == "banner-" end) == 0)
    assert(keyed("footer") ~= nil)
end
local function choose(request, label)
    local entry = item(request, label)
    assert(entry ~= nil and entry.id ~= nil, "no menu item " .. label)
    assert(entry.enabled ~= false, "menu item disabled: " .. label)
    onContextMenu(entry.id, request.context)
end
local function sent(verb, argument, connector)
    local command = last()
    assert(command ~= nil, "nothing was sent")
    assert(command.verb == verb, "sent " .. tostring(command.verb) .. ", expected " .. verb)
    assert(command.argument == argument, "argument " .. tostring(command.argument) .. ", expected " .. tostring(argument))
    assert(command.connector == connector,
        "connector " .. tostring(command.connector) .. ", expected " .. tostring(connector))
end
local function dump(node, depth)
    depth = depth or 0
    local parts = { string.rep("  ", depth) .. node.kind }
    for _, name in ipairs({ "key", "text", "tooltip", "name", "path", "selected", "enabled", "opacity", "variant" }) do
        local value = node.props[name]
        if value ~= nil and type(value) ~= "function" then
            table.insert(parts, name .. "=" .. string.format("%q", tostring(value)))
        end
    end
    local lines = { table.concat(parts, " ") }
    for _, child in ipairs(node.children or {}) do
        table.insert(lines, dump(child, depth + 1))
    end
    return table.concat(lines, "\n")
end
"""

PANEL_OPEN = r"""
onOpen(nil)
assert(#commands == 1, "opening sent more than one command")
sent("status", nil, nil)
assert(not anyTextContains("following schedule"), "panel guessed a schedule source")
-- Noctalia reuses a detached node with the same type and key and keeps the
-- props a new render omits, so every node is keyed, uniquely among its
-- siblings, and unkeyed siblings would trade glyphs and sizes.
walk(tree, function(node)
    local seen = {}
    for _, child in ipairs(node.children) do
        assert(type(child.props.key) == "string" and child.props.key ~= "",
            "unkeyed " .. child.kind .. " under " .. tostring(node.props.key))
        local identity = child.kind .. ":" .. child.props.key
        assert(not seen[identity], "duplicate key " .. identity)
        seen[identity] = true
    end
end)
"""

# Per-fixture checks on the service's published state (Luau, after
# SERVICE_RUN; `states`, `calls` and STATE_KEY/MENU_KEY are in scope).
SERVICE_CHECKS: dict[str, str] = {
    "two-outputs": r"""
        local state, menu = states[STATE_KEY], states[MENU_KEY]
        assert(state.displayMode == "independent" and state.colorsDisplay == "eDP-1")
        assert(state.skippedCount == 0 and state.showing == "Lily pond and Rainy window")
        assert(#state.openPages == 5 and state.openPages[1] == "library:problems")
        local left = menu.displays[1]
        assert(left.connector == "eDP-1" and left.name == "Lily pond")
        assert(left.image == "/fixture-media/thumbs/lily-pond.png", "thumbnail must win over the still")
        assert(left.untilTime == "18:00" and left.nextChangeIn == 720 and left.route == "schedule")
        assert(menu.playlists[1].cover == "/fixture-media/thumbs/lily-pond.png")
        assert(menu.playlists[3].cover == "", "a playlist without covers keeps an icon")
    """,
    "stale": r"""
        local state, menu = states[STATE_KEY], states[MENU_KEY]
        assert(state.running and state.stale, "a busy status is stale, not stopped")
        assert(#menu.displays == 2 and menu.displays[2].name == "Rainy window", "last known displays were dropped")
    """,
    "mirrored": r"""
        local state, menu = states[STATE_KEY], states[MENU_KEY]
        assert(state.displayMode == "mirrored" and state.colorsDisplay == "eDP-1")
        -- Release 1 fallbacks: the still's stem without `-still`, the still
        -- as picture, no end time and no countdown.
        assert(state.showing == "lily-pond", state.showing)
        local first = menu.displays[1]
        assert(first.name == "lily-pond" and first.image == "/fixture-media/lily-pond-still.png")
        assert(first.untilTime == "" and first.nextChangeIn == nil)
        assert(#state.openPages == 0)
    """,
    "mixed": r"""
        local state, menu = states[STATE_KEY], states[MENU_KEY]
        assert(state.source == "mixed" and state.playbackState == "mixed")
        assert(menu.displays[1].route == "schedule" and menu.displays[1].manual == false)
        assert(menu.displays[2].route == "manual" and menu.displays[2].manual == true)
        assert(menu.displays[2].playbackState == "paused")
        assert(state.showing == "lily-pond and rainy-window", state.showing)
    """,
    "your-pick": r"""
        local menu = states[MENU_KEY]
        assert(menu.displays[1].route == "manual" and menu.displays[1].cycleEnabled == false)
        assert(states[STATE_KEY].cycleSource == "manual")
    """,
    "battery": r"""
        local state = states[STATE_KEY]
        assert(state.animationsInhibited and state.animationInhibitionReason == "battery")
        assert(state.playbackState == "playing", "battery must not rewrite playback")
    """,
    "skipped": r"""
        assert(states[STATE_KEY].skippedCount == 1)
        assert(#states[MENU_KEY].displays == 1)
        for _, call in ipairs(calls) do
            assert(not string.find(call.command, "--sync-runtime-health", 1, true), "durable finding re-synced")
        end
    """,
    "error": r"""
        local state, menu = states[STATE_KEY], states[MENU_KEY]
        assert(state.runtimeError == "mpvpaper exited with status 1 on eDP-2")
        assert(menu.displays[2].rendererFailed and menu.displays[2].error ~= "")
        assert(not menu.displays[1].rendererFailed)
    """,
    "starting": r"""
        assert(not states[STATE_KEY].running and states[STATE_KEY].lifecycle == "starting")
        assert(states[STATE_KEY].restartAt == 0, "systemd is on it; no plugin start is planned")
        assert(#states[MENU_KEY].displays == 0)
    """,
    "restarting": r"""
        local state = states[STATE_KEY]
        assert(state.lifecycle == "restarting" and state.restartAt == now + 15, tostring(state.restartAt - now))
    """,
    "config-error": r"""
        local state = states[STATE_KEY]
        assert(state.lifecycle == "config-error" and state.restartAt == now + 300)
        assert(state.lifecycleDetail == "The wallpaper service can't start with the current configuration.")
    """,
    "updating": r"""
        local state = states[STATE_KEY]
        assert(state.lifecycle == "updating")
        assert(state.lifecycleDetail == "/home/tester/.local/state/wall-in-one/.deployed-upgrade-v1.json.mutation.lock")
    """,
}

# Per-fixture checks on the rendered panel (after PANEL_OPEN).
PANEL_CHECKS: dict[str, str] = {
    "two-outputs": r"""
        assert(hasText("Lily pond") and hasText("Rainy window"))
        assert(hasText("Frog day · from schedule until 18:00"))
        assert(hasText("Playing · Next in 12 min") and hasText("Playing · Next in 25 min"))
        assert(hasText("Frog day · from schedule until 18:00"), "header summary")
        assert(#all(function(n) return n.kind == "image" end) == 4, "two thumbnails and two covers")
        assert(keyed("playlist-frog-day").props.fill == "primary/0.12", "the playlist on screen is tinted")
        assert(keyed("playlist-mc-day").props.fill == "surface_variant/0", "the tint is always set, then cleared")
        -- Scope: all displays by default, then one display via ctl on.
        assert(keyed("scope-all").props.selected == true)
        click(tooltip("Next wallpaper"))
        sent("next", nil, nil)
        click(keyed("scope-eDP-2"))
        assert(keyed("scope-eDP-2").props.selected == true and keyed("scope-all").props.selected == false)
        assert(keyed("card-eDP-2").props.borderWidth == 1, "the scoped card is marked")
        assert(keyed("card-eDP-1").props.borderWidth == 0)
        click(tooltip("Next wallpaper"))
        sent("next", nil, "eDP-2")
        click(tooltip("Shuffle the order"))
        sent("shuffle", "on", "eDP-2")
        click(tooltip("Change wallpaper automatically"))
        sent("cycle", "off", "eDP-2")
        click(tooltip("Pause animation"))
        sent("pause", nil, "eDP-2")
        click(button("Frog night"))
        sent("playlist-use", "frog-night", "eDP-2")
        -- Choosing a card scopes the transport too; choosing it again
        -- returns to all displays.
        click(keyed("card-eDP-1"))
        click(tooltip("Previous wallpaper"))
        sent("previous", nil, "eDP-1")
        click(keyed("card-eDP-1"))
        click(tooltip("Previous wallpaper"))
        sent("previous", nil, nil)
        -- ⋯ holds Random and Stop.
        assert(#all(function(n) return n.props.text == "Random wallpaper" end) == 0)
        click(tooltip("More playback actions"))
        click(button("Random wallpaper"))
        sent("random", nil, nil)
        click(button("Stop animation (keep still)"))
        sent("stop", nil, nil)
        -- Right-click a playlist: play it on one display only, or open it
        -- in the app at its own page when the app advertises one.
        local playlistMenu = rightClick(button("Frog night"))
        assert(playlistMenu.items[1].kind == "header" and playlistMenu.items[1].label == "Frog night")
        assert(item(playlistMenu, "Play on all displays") and item(playlistMenu, "Play on eDP-1 only"))
        choose(playlistMenu, "Play on eDP-2 only")
        sent("playlist-use", "frog-night", "eDP-2")
        choose(rightClick(button("Frog night")), "Play on all displays")
        sent("playlist-use", "frog-night", nil)
        -- Right-click a display's name for its own actions.
        local displayMenu = rightClick(button("eDP-1"))
        assert(displayMenu.items[1].label == "eDP-1 · BOE 0x0BCA", displayMenu.items[1].label)
        assert(item(displayMenu, "Resume schedule") == nil, "a scheduled display has nothing to resume")
        choose(displayMenu, "Next wallpaper")
        sent("next", nil, "eDP-1")
        choose(rightClick(button("eDP-2")), "Pause animation")
        sent("pause", nil, "eDP-2")
        -- Hover shows what a line cannot hold.
        assert(string.find(keyed("card-eDP-1").props.tooltip, "eDP-1 · BOE 0x0BCA", 1, true))
        assert(keyed("playlist-frog-day").props.tooltip == "8 wallpapers · on eDP-1, eDP-2")
        assert(keyed("playlist-mc-day").props.tooltip == "4 wallpapers")
        -- Footer links open the app on the pages it knows today.
        click(button("Schedule"))
        sent("open-app", "schedules", nil)
        assert(closed == 1)
        -- The app's `media` page is its Library; `browse` is its Store.
        click(button("Library"))
        sent("open-app", "media", nil)
        choose(rightClick(button("Frog night")), "Open in Wall-in-One")
        sent("open-app", "playlist:frog-night", nil)
        choose(rightClick(button("eDP-2")), "Open in Wall-in-One")
        sent("open-app", "displays:eDP-2", nil)
    """,
    "stale": r"""
        -- A stale status arrives as STATE alone, without a MENU: an open
        -- panel must redraw from it.
        local fresh = table.clone(STATE)
        fresh.stale = false
        noctalia.state.set("wall_in_one_state", fresh)
        noctalia.state.set("wall_in_one_menu", MENU)
        assert(not hasText("Status unavailable · last known"))
        noctalia.state.set("wall_in_one_state", STATE)
        assert(hasText("Status unavailable · last known"))
        assert(hasText("Status unavailable, showing the last known state"))
        assert(keyed("card-eDP-1").props.opacity == 0.55, "stale cards are dimmed")
        assert(hasText("Lily pond"), "last known wallpaper is kept")
        click(button("Refresh"))
        sent("status", nil, nil)
    """,
    "mirrored": r"""
        assert(hasText("lily-pond"), "file stem until the app sends names")
        assert(hasText("Frog day · from schedule"))
        assert(hasText("All displays"), "one card stands for both displays")
        assert(#all(function(n) return n.kind == "button" and n.props.text == "eDP-1" end) == 0,
            "mirrored mode has no display scope")
        assert(#all(function(n) return type(n.props.key) == "string" and string.sub(n.props.key, 1, 5) == "card-" end) == 1)
        assert(#all(function(n) return n.props.text == "Resume schedule" end) == 0)
        assert(hasText("Playing"), "no countdown without next_change_in_s")
        assert(#all(function(n) return n.kind == "image" end) == 1, "the still is the card picture")
        click(tooltip("Pause animation"))
        sent("pause", nil, nil)
        click(button("Cozy rain"))
        sent("playlist-use", "cozy-rain", nil)
        -- Mirrored: one display list, so no "only" items and plain verbs.
        local playlistMenu = rightClick(button("Cozy rain"))
        assert(item(playlistMenu, "Play now") and item(playlistMenu, "Play on eDP-1 only") == nil)
        choose(playlistMenu, "Play now")
        sent("playlist-use", "cozy-rain", nil)
        choose(rightClick(button("All displays")), "Next wallpaper")
        sent("next", nil, nil)
        -- The "All displays" menu meant every display; a later switch to
        -- independent mode does not narrow or refuse it.
        local everywhere = rightClick(button("All displays"))
        local state2 = table.clone(STATE)
        state2.displayMode = "independent"
        noctalia.state.set("wall_in_one_state", state2)
        noctalia.state.set("wall_in_one_menu", MENU)
        choose(everywhere, "Next wallpaper")
        sent("next", nil, nil)
        noctalia.state.set("wall_in_one_state", STATE)
        noctalia.state.set("wall_in_one_menu", MENU)
        -- No advertised deep link: the app's own playlists page.
        choose(rightClick(button("Cozy rain")), "Open in Wall-in-One")
        sent("open-app", "playlists", nil)
    """,
    "mixed": r"""
        assert(hasText("Different on each display"))
        assert(hasText("Frog day · from schedule") and hasText("Frog night · your pick"))
        local resumes = all(function(n) return n.props.text == "Resume schedule" end)
        assert(#resumes == 1, "Resume schedule belongs only to the picked display")
        click(resumes[1])
        sent("schedule-follow", nil, "eDP-2")
        -- A half-paused pair plays explicitly; it never toggles.
        click(tooltip("Play on all displays"))
        sent("play", nil, nil)
        click(keyed("scope-eDP-2"))
        click(tooltip("Resume animation"))
        sent("play", nil, "eDP-2")
        click(keyed("scope-eDP-1"))
        click(tooltip("Pause animation"))
        sent("pause", nil, "eDP-1")
        assert(hasText("eDP-1") and hasText("eDP-2"))
        -- "Different on each display", spelled out on hover.
        local titles = keyed("titles").props.tooltip
        assert(string.find(titles, "eDP-2: rainy-window · Frog night · your pick", 1, true), titles)
        -- The picked display's menu can resume its schedule.
        choose(rightClick(button("eDP-2")), "Resume schedule")
        sent("schedule-follow", nil, "eDP-2")
        choose(rightClick(button("eDP-2")), "Resume animation")
        sent("play", nil, "eDP-2")

        -- Noctalia keeps an open menu's actions across status updates. A
        -- one-display action whose display went away must do nothing (with
        -- a notice), never fall back to every display.
        local function restore()
            noctalia.state.set("wall_in_one_state", STATE)
            noctalia.state.set("wall_in_one_menu", MENU)
        end
        local function unplugEDP2()
            local menu2 = table.clone(MENU)
            menu2.displays = { MENU.displays[1] }
            noctalia.state.set("wall_in_one_menu", menu2)
        end
        local function goMirrored()
            local state2 = table.clone(STATE)
            state2.displayMode = "mirrored"
            noctalia.state.set("wall_in_one_state", state2)
            noctalia.state.set("wall_in_one_menu", MENU)
        end
        local function stale(openMenu, label, change)
            restore()
            local request = openMenu()
            change()
            local before = #commands
            choose(request, label)
            assert(#commands == before, label .. " was sent after its display stopped being separate")
            assert(hasText("eDP-2 is no longer controlled on its own, so nothing was sent."), "no notice")
            click(button("Dismiss"))
            assert(not anyTextContains("nothing was sent"), "the notice did not dismiss")
        end
        local function playlistMenu() return rightClick(button("Frog night")) end
        local function displayMenu() return rightClick(button("eDP-2")) end
        stale(playlistMenu, "Play on eDP-2 only", unplugEDP2)
        stale(displayMenu, "Next wallpaper", unplugEDP2)
        stale(playlistMenu, "Play on eDP-2 only", goMirrored)
        stale(displayMenu, "Next wallpaper", goMirrored)
        -- Control: the same menus with eDP-2 still separate do reach it.
        restore()
        choose(playlistMenu(), "Play on eDP-2 only")
        sent("playlist-use", "frog-night", "eDP-2")
        choose(displayMenu(), "Next wallpaper")
        sent("next", nil, "eDP-2")
        -- A menu opened for every display stays global after an unplug.
        local everywhere = playlistMenu()
        unplugEDP2()
        choose(everywhere, "Play on all displays")
        sent("playlist-use", "frog-night", nil)
        restore()
    """,
    "your-pick": r"""
        assert(hasText("Cozy rain · your pick"))
        assert(hasText("Playing · Not changing"))
        click(button("Resume schedule"))
        sent("schedule-follow", nil, nil)
        click(tooltip("More playback actions"))
        local count = #commands
        click(button("Use the app's rotation settings"))
        assert(#commands == count + 2)
        assert(commands[count + 1].verb == "cycle" and commands[count + 1].argument == "default")
        sent("shuffle", "default", nil)
    """,
    "battery": r"""
        assert(hasText("On battery: animations are paused and stills stay on screen"))
        click(button("Battery settings"))
        sent("open-app", "settings", nil)
        assert(closed == 1)
    """,
    "skipped": r"""
        assert(hasText("1 wallpaper is being skipped after a playback problem"))
        assert(hasText("alpine-morning") and hasText("MC day · from schedule"))
        assert(#all(function(n) return n.props.text == "All displays" end) == 0, "one display needs no label")
        click(button("Review"))
        sent("open-app", "media", nil)
        -- A newer app that advertises the problem list gets the deep link.
        local state = table.clone(STATE)
        state.openPages = { "library:problems" }
        noctalia.state.set("wall_in_one_state", state)
        noctalia.state.set("wall_in_one_menu", MENU)
        click(button("Review"))
        sent("open-app", "library:problems", nil)
        state = table.clone(STATE)
        state.skippedCount = 3
        noctalia.state.set("wall_in_one_state", state)
        noctalia.state.set("wall_in_one_menu", MENU)
        assert(hasText("3 wallpapers are being skipped after playback problems"))
    """,
    "error": r"""
        assert(hasText("mpvpaper exited with status 1 on eDP-2"))
        assert(hasText("Playback problem"))
        click(button("Open app"))
        sent("open-app", nil, nil)
    """,
    "starting": r"""
        onlyStatusCard("starting")
        assert(hasText("Starting…") and hasText("Starting the wallpaper service…"))
        assert(hasText("Your last wallpaper stays on screen"))
        assert(not anyTextContains("Start ") and not hasText("Start"), "nothing asks the user to start it")
    """,
    "restarting": r"""
        onlyStatusCard("restarting")
        assert(hasText("Restarting in 15 s…"), "the header counts down")
        assert(hasText("The wallpaper service stopped") and hasText("Your last wallpaper stays on screen"))
        assert(#all(function(n) return n.props.text == "Restarting in 15 s…" end) == 1, "the countdown shows once")
        assert(ticks[#ticks] == true, "a countdown asks for second ticks")
        os.time = function() return MENU.observedAt + 14 end
        update()
        assert(hasText("Restarting in 1 s…"), "the countdown moves between polls")
        os.time = function() return MENU.observedAt + 30 end
        update()
        assert(hasText("Restarting…") and ticks[#ticks] == false)
    """,
    "config-error": r"""
        -- One condition, one card: title, detail, and its one action.
        onlyStatusCard("config-error")
        assert(hasText("The wallpaper service can't start"))
        assert(hasText("Its configuration was rejected. Your last wallpaper stays on screen."))
        assert(hasText("Trying again in 5 min…"))
        assert(#all(function(n) return n.kind == "button" and n.props.text == "Open Wall-in-One" end) == 1)
        click(button("Open Wall-in-One"))
        sent("open-app", nil, nil)
        assert(closed == 1)
    """,
    "updating": r"""
        onlyStatusCard("updating")
        assert(hasText("Updating…") and hasText("Wall-in-One is updating"))
        assert(hasText("The service starts again when the update is done."))
        assert(string.find(keyed("message-updating").props.tooltip, "deployed-upgrade", 1, true),
            "the lock being waited on is shown on hover")
    """,
}

WIDGET_CHECKS: dict[str, str] = {
    "two-outputs": r"""
        assert(barText == "Lily pond and Rainy wi…", barText)
        assert(string.find(barTooltip, "Frog day · from schedule until 18:00", 1, true))
        assert(not string.find(barTooltip, "Different on each display", 1, true))
    """,
    "mirrored": r"""
        assert(barText == "lily-pond", "the bar shows the wallpaper, not the playlist")
    """,
    "mixed": r"""
        assert(string.find(barTooltip, "Different on each display", 1, true))
        assert(string.find(barTooltip, "eDP-2: rainy-window · Frog night · your pick", 1, true), barTooltip)
        assert(string.find(barTooltip, "Playback differs by display", 1, true))
        assert(not string.find(barTooltip, "following", 1, true))
    """,
    "starting": r"""
        assert(barText == "Starting…")
    """,
    "restarting": r"""
        assert(barText == "Restarting…")
    """,
    "updating": r"""
        assert(barText == "Updating…")
        assert(string.find(barTooltip, "deployed-upgrade", 1, true))
    """,
    "stale": r"""
        assert(barText == "Status unavailable")
    """,
}


def discover_luau() -> Path | None:
    from test_thin_client import discover_tool

    return discover_tool("luau")


class PanelFixtureMatrix(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.luau = discover_luau()
        cls.fixtures = companion_fixtures.materialize(MEDIA)
        translations = flatten(json.loads(read("translations/en.json")))
        cls.prelude = (
            "local TRANSLATIONS = " + to_luau(translations) + "\n" + textwrap.dedent(TRANSLATE) + textwrap.dedent(SERIALIZE)
        )

    def run_luau(self, source: str) -> str:
        from test_thin_client import require_tool

        require_tool(self, "luau", lambda _name: self.luau)
        with tempfile.TemporaryDirectory(prefix="wio-matrix-") as temporary:
            script = Path(temporary) / "case.luau"
            script.write_text(source, encoding="utf-8")
            result = subprocess.run(
                [str(self.luau), str(script)], capture_output=True, text=True, timeout=30, check=False
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def publish(self, name: str) -> tuple[str, str]:
        """Run the real service on a fixture; return its STATE and MENU."""
        fixture = self.fixtures[name]
        before = self.fixtures["two-outputs" if name == "stale" else "mirrored"]["status"]
        run = textwrap.dedent(SERVICE_RUN)
        source = (
            self.prelude
            + textwrap.dedent(SERVICE_HOST)
            + module_shim()
            + "\n"
            + read("service.luau")
            + "\nlocal BEFORE_STATUS = "
            + to_luau(before)
            + "\nlocal FIXTURE_STATUS = "
            + to_luau(fixture.get("status"))
            + f"\nlocal EXIT = {int(fixture['exit'])}"
            + "\nlocal STDERR = "
            + to_luau(fixture.get("stderr", ""))
            + "\nlocal UNIT_TEXT = "
            + to_luau(companion_fixtures.unit_text(fixture.get("unit") or companion_fixtures.unit("active")))
            + "\nlocal START_RESULT = "
            + to_luau(
                {
                    "timedOut": False,
                    "exitCode": (fixture.get("start") or {}).get("exit", 0),
                    "stdout": "",
                    "stderr": (fixture.get("start") or {}).get("stderr", ""),
                }
            )
            + "\nlocal LOCK = "
            + to_luau(fixture.get("lock"))
            + "\nlocal SETTLE = "
            + to_luau((fixture.get("settle") or {}).get("lifecycle"))
            + "\nlocal STARTS = "
            + str((fixture.get("settle") or {}).get("starts", 0))
            + "\n"
            + run
            + textwrap.dedent(SERVICE_CHECKS[name])
            + '\nprint("@@STATE@@" .. serialize(states[STATE_KEY]))'
            + '\nprint("@@MENU@@" .. serialize(states[MENU_KEY]))\n'
        )
        output = self.run_luau(source)
        state = re.search(r"^@@STATE@@(.*)$", output, re.MULTILINE)
        menu = re.search(r"^@@MENU@@(.*)$", output, re.MULTILINE)
        assert state is not None and menu is not None, output
        return state.group(1), menu.group(1)

    def present(
        self, entry: str, state: str, menu: str, checks: str, opener: str = "", newer_host: bool = False
    ) -> str:
        source = (
            self.prelude
            + f"local NEWER_HOST = {to_luau(newer_host)}\n"
            + f"local STATE = {state}\nlocal MENU = {menu}\nlocal EXISTING = {to_luau(EXISTING)}\n"
            + textwrap.dedent(PANEL_HOST)
            + module_shim()
            + "\n"
            + read(entry)
            + "\n"
            + textwrap.dedent(opener)
            + textwrap.dedent(checks)
        )
        return self.run_luau(source)

    def test_every_fixture_has_checks(self) -> None:
        self.assertEqual(set(SERVICE_CHECKS), set(companion_fixtures.FIXTURES))
        self.assertEqual(set(PANEL_CHECKS), set(companion_fixtures.FIXTURES))

    def test_fixture_matrix(self) -> None:
        dump_dir = os.environ.get("WIO_PANEL_DUMP")
        for name in companion_fixtures.FIXTURES:
            with self.subTest(fixture=name):
                state, menu = self.publish(name)
                # The dump shows the panel as opened, before any check clicks.
                dump = '\nprint("@@DUMP@@")\nprint(dump(tree))\nprint("@@END@@")\n' if dump_dir else ""
                output = self.present("panel.luau", state, menu, dump + PANEL_CHECKS[name], PANEL_OPEN)
                if dump_dir:
                    Path(dump_dir).mkdir(parents=True, exist_ok=True)
                    tree = output.split("@@DUMP@@\n", 1)[1].split("@@END@@", 1)[0]
                    (Path(dump_dir) / f"{name}.txt").write_text(tree, encoding="utf-8")
                if name in WIDGET_CHECKS:
                    self.present("widget.luau", state, menu, WIDGET_CHECKS[name])

    def test_a_newer_host_gets_the_container_colour_by_its_new_name(self) -> None:
        state, menu = self.publish("two-outputs")
        self.present(
            "panel.luau",
            state,
            menu,
            'assert(keyed("playlist-mc-day").props.fill == "surface_container/0")',
            PANEL_OPEN,
            newer_host=True,
        )

    def test_install_kind_line_and_conflict_card(self) -> None:
        menu = "{ playlists = {}, displays = {}, error = '' }"
        # Quiet details line for a known kind; nothing for an unknown one.
        for kind, shown, words in (
            ("nix", True, "Installed with Nix"),
            ("system", True, "Installed as a system package"),
            ("unknown", False, ""),
        ):
            state = f"{{ running = true, lifecycle = 'running', installKind = '{kind}', installConflict = false }}"
            checks = f"""
            assert(({str(shown).lower()}) == (#all(function(node) return node.props.key == 'install-kind' end) > 0), 'line {kind}')
            if {str(shown).lower()} then assert(hasText('{words}'), 'text {kind}') end
            assert(#all(function(node) return node.props.key == 'banner-install-conflict' end) == 0, 'banner')
            """
            self.present("panel.luau", state, menu, checks, PANEL_OPEN)
        # Both installs, runtime down: one error card naming both paths.
        down = (
            "{ running = false, lifecycle = 'conflict', installKind = 'unknown', installConflict = true,"
            " lifecycleDetail = 'both /usr/bin/wall-in-one and ~/.nix-profile' }"
        )
        checks = """
        assert(hasText('Wall-in-One is installed twice') and hasText('Two installs'))
        assert(anyTextContains('/usr/bin/wall-in-one'))
        assert(#all(function(node) return node.props.key == 'install-kind' end) == 0)
        """
        self.present("panel.luau", down, menu, checks, PANEL_OPEN)
        # A runtime still answering shows a banner above its normal controls.
        live = "{ running = true, lifecycle = 'running', installKind = 'unknown', installConflict = true }"
        checks = "keyed('banner-install-conflict')"
        self.present("panel.luau", live, menu, checks, PANEL_OPEN)

    def test_reported_install_kind_and_mismatch_notice(self) -> None:
        menu = "{ playlists = {}, displays = {}, error = '' }"
        # A development build has its own wording; the mismatch line is
        # separate, quiet and never an error banner. Each mode says how to restart.
        for kind, words, mismatch, mode, advice in (
            ("source", "Development build", False, "unit", ""),
            ("nix", "Installed with Nix", True, "unit", "systemctl --user restart wall-in-one.service"),
            ("system", "Installed as a system package", True, "direct", "wall-in-one ctl quit"),
        ):
            state = (
                f"{{ running = true, lifecycle = 'running', installKind = '{kind}', installKindReported = '{kind}',"
                f" installConflict = false, installMismatch = {str(mismatch).lower()}, installMode = '{mode}' }}"
            )
            checks = f"""
            assert(hasText('{words}'), 'text {kind}')
            assert(({str(mismatch).lower()}) == (#all(function(node) return node.props.key == 'install-mismatch' end) > 0), 'mismatch {kind}')
            if {str(mismatch).lower()} then assert(anyTextContains('{advice}'), 'advice {kind}') end
            assert(#all(function(node) return node.props.key == 'banner-install-conflict' end) == 0, 'banner')
            """
            self.present("panel.luau", state, menu, checks, PANEL_OPEN)
        # Which install the running one is, in plain words; a unit's file is named.
        state = (
            "{ running = true, lifecycle = 'running', installKind = 'nix', installKindReported = 'nix',"
            " installConflict = false, installMismatch = true, installMode = 'unit',"
            " installUnitPath = '/usr/lib/systemd/user/wall-in-one.service' }"
        )
        checks = """
        assert(anyTextContains('from your Nix install') and anyTextContains('not the system package one'))
        assert(anyTextContains('systemctl --user restart wall-in-one.service'))
        -- The unit file has its own line, so the command is never cut off.
        assert(#all(function(node) return node.props.key == 'install-unit-path' end) == 1)
        assert(anyTextContains('/usr/lib/systemd/user/wall-in-one.service'), 'unit file')
        assert(#all(function(node) return node.props.key == 'install-mismatch' end) == 1)
        """
        self.present("panel.luau", state, menu, checks, PANEL_OPEN)
        # Mode not known yet: say which install, but name no command.
        state = (
            "{ running = true, lifecycle = 'running', installKind = 'nix', installKindReported = 'nix',"
            " installConflict = false, installMismatch = true, installMode = 'unknown' }"
        )
        checks = """
        assert(anyTextContains('from your Nix install'))
        assert(not anyTextContains('systemctl') and not anyTextContains('ctl quit'), 'a command was named')
        """
        self.present("panel.luau", state, menu, checks, PANEL_OPEN)

    def test_conflict_ui_while_the_service_runs_and_while_starting(self) -> None:
        menu = "{ playlists = {{ id = 'a', name = 'Alpha', entries = 3 }}, displays = {}, error = '' }"
        live = (
            "{ running = true, lifecycle = 'running', installKind = 'nix', installKindReported = 'nix',"
            " installConflict = true, installNix = '/home/u/.nix-profile/bin/wall-in-one',"
            " installSystem = '/usr/bin/wall-in-one' }"
        )
        # Both paths in the banner; no "Installed with Nix" beside "installed twice";
        # the controls are off rather than failing with an error.
        checks = """
        keyed('banner-install-conflict')
        assert(anyTextContains('/home/u/.nix-profile/bin/wall-in-one') and anyTextContains('/usr/bin/wall-in-one'),
            'both paths')
        assert(not hasText('Installed with Nix'), 'footer line while conflicted')
        for _, key in ipairs({ 'previous', 'next', 'shuffle', 'cycle', 'more' }) do
            assert(keyed(key).props.enabled == false, key .. ' enabled under a conflict')
        end
        assert(keyed('play').props.enabled == false)
        assert(keyed('name').props.enabled == false, 'playlist enabled under a conflict')
        """
        self.present("panel.luau", live, menu, checks, PANEL_OPEN)
        # Found mid-start: the conflict card, not "Starting".
        starting = (
            "{ running = false, launching = true, lifecycle = 'conflict', installKind = 'unknown',"
            " installConflict = true, lifecycleDetail = 'both /usr/bin/wall-in-one and ~/.nix-profile' }"
        )
        checks = "assert(hasText('Wall-in-One is installed twice'), 'panel shows Starting instead of the conflict')"
        self.present("panel.luau", starting, menu, checks, PANEL_OPEN)
        # The bar says so too, while the service answers and while starting.
        for state in (live, starting):
            self.present(
                "widget.luau",
                state,
                menu,
                "assert(barText == 'Two installs', barText)\n"
                "assert(string.find(barTooltip, 'installed twice', 1, true) or string.find(barTooltip, 'Two installs', 1, true), barTooltip)",
            )

    def test_not_installed_state_still_renders(self) -> None:
        # The missing-executable state (an absent unit now means a direct start).
        menu = "{ playlists = {}, displays = {}, error = '' }"
        state = "{ running = false, lifecycle = 'not-installed', installKind = 'unknown', installConflict = false }"
        checks = """
        onlyStatusCard('not-installed')
        assert(hasText('Not installed') and hasText("The wallpaper service isn't installed"))
        assert(ticks[#ticks] ~= true, 'nothing to count down to')
        """
        self.present("panel.luau", state, menu, checks, PANEL_OPEN)
        self.present("widget.luau", state, menu, "assert(barText == 'Not installed')")


if __name__ == "__main__":
    unittest.main(verbosity=2)
