"""Small offline contract test for the Wall-in-One 0.1 thin client."""

from __future__ import annotations

import inspect
import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any

import tomllib

from luau_modules import module_paths, module_shim

ROOT = Path(__file__).resolve().parents[1]


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def flatten_strings(value: Any, prefix: str = "") -> dict[str, str]:
    if not isinstance(value, dict):
        raise TypeError(f"translation node {prefix or '<root>'} is not an object")
    flattened: dict[str, str] = {}
    for key, child in value.items():
        assert isinstance(key, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]*", key), key
        dotted = f"{prefix}.{key}" if prefix else key
        if isinstance(child, dict):
            flattened.update(flatten_strings(child, dotted))
        else:
            assert isinstance(child, str) and child.strip(), (
                f"invalid translation: {dotted}"
            )
            flattened[dotted] = child
    return flattened


ALLOW_NO_LUAU = "WALL_IN_ONE_ALLOW_NO_LUAU"


def discover_tool(name: str) -> Path | None:
    """The tool from $LUAU / $LUAU_COMPILE, else PATH, else beside the other Luau tool."""
    candidates: list[Path] = []
    configured = os.environ.get(name.upper().replace("-", "_"))
    if configured:
        candidates.append(Path(configured))
    found = shutil.which(name)
    if found:
        candidates.append(Path(found))
    for sibling_name in ("luau", "luau-compile"):
        sibling = shutil.which(sibling_name)
        if sibling:
            candidates.append(Path(sibling).with_name(name))
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def require_tool(case: unittest.TestCase, name: str, finder=None) -> Path:
    """The tool's path. Missing is a failure, never a silent skip, unless
    WALL_IN_ONE_ALLOW_NO_LUAU=1 says the skip is wanted."""
    found = (finder or discover_tool)(name)
    if found is not None:
        return found
    if os.environ.get(ALLOW_NO_LUAU) == "1":
        case.skipTest(f"{name} is not discoverable ({ALLOW_NO_LUAU}=1)")
    case.fail(
        f"{name} was not found, so the behaviour tests cannot run. Put it on PATH or set "
        f"{name.upper().replace('-', '_')}=/path/to/{name}; set {ALLOW_NO_LUAU}=1 to skip them on purpose."
    )


# Luau helpers appended after service.luau in every service case. `complete`
# answers the newest process call; the rest build the fake replies.
SERVICE_HELPERS = r"""
    local function complete(result)
        local call = calls[#calls]
        assert(type(call.callback) == "function", "no pending callback for " .. tostring(call.command))
        call.answered = true
        call.callback(result)
    end
    -- Answers the newest unanswered call whose command contains `fragment`.
    local function answer(fragment, result)
        for index = #calls, 1, -1 do
            local call = calls[index]
            if not call.answered and call.callback ~= nil and string.find(call.command, fragment, 1, true) then
                call.answered = true
                call.callback(result)
                return
            end
        end
        error("no pending call matching " .. fragment)
    end
    local healthy = { timedOut=false, exitCode=0, stdout="RUNTIME_STATUS", stderr="" }
    local ok = { timedOut=false, exitCode=0, stdout="", stderr="" }
    local down = { timedOut=false, exitCode=3, stdout="", stderr="" }
    -- Lock probe replies: no lock file exists, or the runtime guard / the
    -- deployed-upgrade lock is held by some process.
    local free = { timedOut=false, exitCode=0, stdout="F -\nF -\nF -\nM 0:40 /home\n" }
    local guardHeld = { timedOut=false, exitCode=0,
        stdout="F 4242 /run/user/1000\nF -\nF -\nM 0:30 /run/user/1000\nL 00:1e:4242 777\n" }
    local upgradeHeld = { timedOut=false, exitCode=0,
        stdout="F 11 /home\nF 4243 /home\nF 12 /home\nM 0:40 /home\nL 00:28:4243 778\n" }
    local unknown = { timedOut=false, exitCode=0, stdout="X\n" }
    local function unit(active, result, extra)
        local lines = {
            "LoadState=loaded",
            "ActiveState=" .. active,
            "SubState=" .. (if active == "failed" then "failed" elseif active == "active" then "running" else "dead"),
            "Result=" .. (result or "success"),
            "ExecMainStatus=0",
            "ExecStartPre={ path=wall-in-one ; argv[]=wall-in-one --service-startup-prepare ; code=exited ; status=0 }",
        }
        if extra ~= nil then table.insert(lines, extra) end
        return { timedOut=false, exitCode=0, stdout=table.concat(lines, "\n") .. "\n", stderr="" }
    end
    local function ran(fragment)
        return string.find(calls[#calls].command, fragment, 1, true) ~= nil
    end
    local function expect(fragment)
        assert(ran(fragment), "expected " .. fragment .. ", ran: " .. tostring(calls[#calls].command))
    end
    local function count(fragment)
        local found = 0
        for _, call in ipairs(calls) do
            if string.find(call.command, fragment, 1, true) then found += 1 end
        end
        return found
    end
    local function tick(seconds)
        now += seconds
        update()
    end
    local function published() return states[STATE_KEY] end
"""


class ThinClientContract(unittest.TestCase):
    def test_manifest_translations_and_entries(self) -> None:
        manifest_source = read("plugin.toml")
        manifest = tomllib.loads(manifest_source)
        self.assertEqual(manifest["id"], "goober/wall-in-one")
        self.assertEqual(manifest["name"], "Wall-in-One")
        self.assertEqual(manifest["version"], "0.3.0")
        # Noctalia 5.2's level: modules (22), context menus (28) and
        # container tooltips (32). Older hosts get 0.1.3 from catalog.toml.
        self.assertEqual(manifest["plugin_api"], 32)
        catalog = tomllib.loads((ROOT.parent / "catalog.toml").read_text(encoding="utf-8"))
        row = next(item for item in catalog["plugin"] if item["id"] == "goober/wall-in-one")
        self.assertEqual(
            row["release"],
            [{"plugin_api": 17, "version": "0.1.3", "rev": "931dba1b00e64150c028783dcfe8184f1e329b12"}],
        )
        controls = manifest["panel"][0]
        self.assertEqual((controls["width"], controls["height"]), (380, 600))
        self.assertEqual(controls["placement"], "attached")
        self.assertEqual(manifest["dependencies"], ["wall-in-one", "stat", "awk"])

        expected = {
            "service": [("control", "service.luau")],
            "widget": [("wall-in-one", "widget.luau")],
            "panel": [("controls", "panel.luau")],
        }
        declared: set[str] = set()
        for entry_type, entries in expected.items():
            actual = [(item["id"], item["entry"]) for item in manifest[entry_type]]
            self.assertEqual(actual, entries)
            for _entry_id, relative_name in entries:
                relative = Path(relative_name)
                self.assertFalse(relative.is_absolute())
                self.assertNotIn("..", relative.parts)
                entry = ROOT / relative
                self.assertTrue(
                    entry.is_file(), f"missing {entry_type} entry: {relative_name}"
                )
                self.assertEqual(entry.resolve().parent, ROOT.resolve())
                self.assertTrue(read(relative_name).startswith("--!nonstrict\n"))
                declared.add(relative_name)
        self.assertEqual(declared, {path.name for path in ROOT.glob("*.luau")})

        translations = flatten_strings(
            json.loads(
                read("translations/en.json"), object_pairs_hook=reject_duplicate_keys
            )
        )
        referenced: set[str] = set(
            re.findall(
                r'(?:label_key|description_key)\s*=\s*"([^"]+)"', manifest_source
            )
        )
        sources_by_name = {name: read(name) for name in declared}
        sources_by_name.update(
            {f"lib/{path.name}": path.read_text(encoding="utf-8") for path in module_paths()}
        )
        for entry_name, entry_source in sources_by_name.items():
            referenced.update(
                re.findall(
                    r'noctalia\.(?:tr|trp)\(\s*["\']([^"\']+)["\']', entry_source
                )
            )
        # These keys are selected dynamically, so a literal tr() scan cannot
        # see them.
        dynamic = {
            "panel.banner.battery",
            "panel.banner.power_unknown",
            "panel.card.paused",
            "panel.card.playing",
            "panel.card.still_only",
            "panel.links.displays",
            "panel.links.library",
            "panel.links.playlists",
            "panel.links.schedule",
            "panel.playlists.empty",
            "panel.playlists.unavailable",
            "panel.transport.pause",
            "panel.transport.play_all",
            "panel.transport.resume",
            "panel.card.starting",
            "panel.life.checking",
            "panel.life.config_error",
            "panel.life.conflict",
            "panel.install.nix",
            "panel.install.system",
            "panel.install.source",
            "panel.install.mismatch_unit",
            "panel.install.mismatch_direct",
            "panel.install.mismatch_unknown",
            "panel.install.kind_nix",
            "panel.install.kind_system",
            "panel.install.unit_path",
            "panel.summary.conflict",
            "widget.conflict",
            "panel.life.config_error_detail",
            "panel.life.error",
            "panel.life.disabled",
            "panel.life.disabled_detail",
            "panel.life.not_installed",
            "panel.life.not_installed_detail",
            "panel.life.restarting",
            "panel.life.restarting_in",
            "panel.life.retrying_in",
            "panel.life.start_limit",
            "panel.life.unit_unavailable",
            "panel.life.updating",
            "panel.life.updating_detail",
            "panel.summary.config_error",
            "panel.summary.disabled",
            "panel.summary.error",
            "panel.summary.not_installed",
            "panel.summary.restarting",
            "panel.summary.start_limit",
            "panel.summary.starting",
            "panel.summary.unit_unavailable",
            "panel.summary.updating",
            "widget.cannot_start",
            "widget.disabled",
            "widget.not_installed",
            "widget.restarting",
            "widget.starting",
            "widget.stopped",
            "widget.updating",
            "reason.assignment",
            "reason.default",
            "reason.manual",
            "reason.schedule",
            "state.startup_timed_out",
            "state.unit_query_timed_out",
            "state.unit_start_timed_out",
        }
        sources = "\n".join(sources_by_name.values())
        for key in dynamic:
            self.assertIn(f'"{key}"', sources, f"stale dynamic translation key: {key}")
        referenced.update(dynamic)
        missing = referenced - translations.keys()
        self.assertFalse(missing, f"missing translations: {missing}")
        unused = {
            key
            for key in translations.keys() - referenced
            if not key.startswith(("settings.", "display_mode."))
        }
        self.assertFalse(unused, f"unused translations: {unused}")

        actions = manifest["widget"][0]["actions"]
        self.assertEqual(
            actions,
            {
                "left": "panel-toggle goober/wall-in-one:controls",
                "right": "panel-toggle goober/wall-in-one:controls",
            },
        )
        self.assertNotIn("shortcut", manifest)

    def test_service_launch_and_retry_contract_is_explicit(self) -> None:
        source = read("service.luau")
        # Status/actions, open-app, startup steps, the detached runtime, the
        # unit inspection, the user-manager socket test, the read-only unit
        # probe while it runs, and the lock probe: nothing else spawns a process.
        self.assertEqual(source.count("noctalia.runAsync("), 8)
        keepalive = (ROOT / "lib" / "keepalive.luau").read_text(encoding="utf-8")

        direct = source[source.index("launchDirect = function") : source.index("local function startNow")]
        start = source[source.index("local function startNow") : source.index("local function probeAndStart")]
        # Without a user unit, the standalone Rust runtime is what should idle
        # all session. Its wait mode is quiet before the first app-written
        # configuration appears; the old Python service is not a fallback
        # because it cannot publish the required atomic inventory.
        runtime = source[
            source.index("local function runtimeBinary") : source.index("local function planRestart")
        ]
        self.assertIn('"wall-in-one-service"', runtime)
        self.assertIn("noctalia.fileExists(sibling)", runtime)
        self.assertIn('noctalia.commandExists("wall-in-one-service")', runtime)

        self.assertIn("local runtime = runtimeBinary(command)", direct)
        self.assertIn('shellQuote(runtime) .. " --wait-for-config"', direct)
        self.assertIn('noctalia.tr("state.missing_runtime")', direct)
        self.assertNotIn('shellQuote(command) .. " --service"', direct)
        self.assertIn("--service-startup-prepare", direct)
        self.assertIn("--check-config", direct)
        self.assertIn('M.START = "systemctl --user start wall-in-one.service"', keepalive)
        self.assertIn('M.RESET_FAILED = "systemctl --user reset-failed wall-in-one.service"', keepalive)
        self.assertIn('configuredOverride() == "" and noctalia.commandExists("systemctl")', source)
        self.assertIn("startupStep(keepalive.START, STARTUP_PREPARE_TIMEOUT_MS, function()", start)
        self.assertIn("launchDirect(command)", start)
        # Every start goes through the lock probe first.
        self.assertEqual(source.count("startNow()"), 2, "one definition and one call")
        self.assertIn("startNow()", source[source.index("local function probeAndStart") : source.index("local function runScheduled")])
        # Burst safety: at most three plugin starts in any 60 s window, well
        # inside StartLimitBurst=5 even with systemd's own restarts.
        self.assertIn("M.DELAYS = { 5, 15, 60, 300 }", keepalive)

        invoke = source[
            source.index("invoke = function(job)") : source.index("pump = function()")
        ]
        for fragment in (
            'local parts = { shellQuote(command) }',
            'if job.verb == "health-sync" then',
            'table.insert(parts, "--sync-runtime-health")',
            "table.insert(parts, shellQuote(job.argument))",
            'noctalia.runAsync(table.concat(parts, " "), function(result)',
            'if launching and job.verb == "status" then STARTUP_CALL_TIMEOUT_MS else CALL_TIMEOUT_MS',
        ):
            self.assertIn(fragment, invoke)

        constants = {
            name: int(value)
            for name, value in re.findall(
                r"local (CALL_TIMEOUT_MS|STARTUP_CALL_TIMEOUT_MS|SYSTEMD_QUERY_TIMEOUT_MS|STARTUP_POLL_MS|"
                r"STARTUP_TIMEOUT_SECONDS|QUEUE_LIMIT) = (\d+)",
                source,
            )
        }
        self.assertEqual(
            constants,
            {
                "CALL_TIMEOUT_MS": 55000,
                "STARTUP_CALL_TIMEOUT_MS": 6000,
                "SYSTEMD_QUERY_TIMEOUT_MS": 3000,
                "STARTUP_POLL_MS": 250,
                "STARTUP_TIMEOUT_SECONDS": 60,
                "QUEUE_LIMIT": 8,
            },
        )
        self.assertLessEqual(
            constants["STARTUP_POLL_MS"], constants["STARTUP_CALL_TIMEOUT_MS"]
        )
        self.assertLess(
            constants["STARTUP_CALL_TIMEOUT_MS"], constants["CALL_TIMEOUT_MS"]
        )
        self.assertIn("startupDeadline = os.time() + STARTUP_TIMEOUT_SECONDS", start)
        self.assertIn("if os.time() >= startupDeadline then", source)
        self.assertIn("if #queue >= QUEUE_LIMIT then", source)
        self.assertIn("interval = STARTUP_POLL_MS", source)
        self.assertIn("math.min(interval, math.max(TICK_MS, (restartAt - os.time()) * 1000))", source)
        self.assertIn(
            'math.max(5, math.min(300, tonumber(cfg("refresh_interval_seconds")) or 15))',
            source,
        )
        self.assertTrue(source.rstrip().endswith('enqueue("status", nil, true)'))

        panel = read("panel.luau")
        for verb in (
            "playlist-use",
            "schedule-follow",
            "previous",
            "play",
            "pause",
            "next",
            "random",
            "stop",
            "shuffle",
            "cycle",
            "open-app",
            "status",
        ):
            self.assertIn(f'"{verb}"', panel)
        # The service keeps the runtime up; the panel offers no Start.
        self.assertNotIn('"launch"', panel)
        # Mixed playback must never flip into its inverse.
        self.assertNotIn('"toggle"', panel)
        for authoring_verb in (
            'send("playlists"',
            'send("schedule"',
            'send("displays"',
            'send("display-assign"',
            'send("display-clear"',
            'send("dynamics"',
            'send("reload-palette"',
        ):
            self.assertNotIn(authoring_verb, panel)
        # Footer links use only pages every supported app's `ctl open`
        # accepts; deeper pages are used only when the app advertises them.
        for page in ("media", "playlists", "schedules", "displays"):
            self.assertIn(f'page = "{page}"', panel)
        # The app's `browse` is its Store and `media` its Library.
        self.assertIn('{ key = "panel.links.library", page = "media" }', panel)
        self.assertNotIn('"browse"', panel)
        for deep, fallback in (
            ('"library:problems"', '"media"'),
            ('"settings:battery"', '"settings"'),
            ('"settings:log"', "nil"),
        ):
            self.assertIn(f"openApp({deep}, {fallback})", panel)
        self.assertIn('"random", noctalia.tr("panel.more.random"), "dice"', panel)
        self.assertIn('act("stop")', panel)
        self.assertIn('act("cycle", "default")', panel)
        # Dropped with the old layout: rotation-mode rows, the stop hint,
        # Refresh as a permanent button, Plugin settings, assignment text.
        for removed in ("panel.modes.", "stop_hint", "openSettings", "assigned_playlist", "panel.displays."):
            self.assertNotIn(removed, panel)

        # Inventory comes only from the same decoded status snapshot as the
        # playback state. Runtime listing and display-mutation verbs do not
        # exist and must never be sent while the GUI is closed.
        self.assertIn("noctalia.json.decode(line)", source)
        for obsolete in ("publishPlaylists", "publishSchedule", "publishDisplays"):
            self.assertNotIn(obsolete, source)
        verbs = source[source.index("local VERBS = {") : source.index("local TARGETED_VERBS = {")]
        for obsolete in (
            "playlists = true",
            "schedule = true",
            "displays = true",
            '["display-assign"] = true',
            '["display-clear"] = true',
        ):
            self.assertNotIn(obsolete, verbs)
        # `ctl on <connector> <verb>` mirrors the app's allow-list exactly
        # (client.py TARGETED_RUNTIME_ARGUMENTS).
        targeted = source[source.index("local TARGETED_VERBS = {") : source.index("local MAX_CONNECTOR_BYTES")]
        self.assertEqual(
            {left or right for left, right in re.findall(r'(?:\["([a-z-]+)"\]|([a-z]+)) = true', targeted)},
            {
                "playlist-use",
                "schedule-follow",
                "play",
                "pause",
                "stop",
                "toggle",
                "shuffle",
                "cycle",
                "next",
                "previous",
                "random",
            },
        )

    def test_luau_entries_compile_when_compiler_is_available(self) -> None:
        compiler = require_tool(self, "luau-compile")
        for entry in sorted(ROOT.glob("*.luau")) + module_paths():
            completed = subprocess.run(
                [str(compiler), "--null", str(entry)],
                cwd=ROOT,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=15,
                check=False,
            )
            self.assertEqual(
                completed.returncode, 0, f"{entry.name}:\n{completed.stdout}"
            )

    @staticmethod
    def service_prefix() -> str:
        return r"""
            local calls = {}
            local intervals = {}
            local states = {}
            local watchers = {}
            local logs = {}
            local now = 100
            local configuredBinary = "/tmp/wall in ' one/wall-in-one"
            local configuredRuntime = "/tmp/wall in ' one/wall-in-one-service"
            local systemctlAvailable = false
            -- Paths the install detection finds; see run_service_case(files=).
            local installFiles = {}
            local env = { HOME = "/home/tester", USER = "tester", XDG_RUNTIME_DIR = "/run/user/1000" }
            local fixtureStatus = {
                status_version = 2,
                playlist_id = "day",
                playlist = "Day set",
                source = "schedule",
                entry_id = "morning",
                kind = "still",
                still = "/tmp/morning.png",
                motion_active = false,
                playback_state = "playing",
                paused = false,
                stopped = false,
                shuffle = true,
                cycle_enabled = true,
                cycle_default = false,
                cycle_source = "manual",
                last_error = "",
                taboo_entries = {},
                playlists = {
                    { id = "day", name = "Day set", entries = 4, active = true },
                    { id = "night", name = "Night", entries = 2, active = false },
                },
                schedule = {
                    following = true,
                    playlist_id = "day",
                    playlist = "Day set",
                    rule_id = "r1",
                },
                schedules = {
                    {
                        id = "r1",
                        playlist_id = "day",
                        playlist = "Day set",
                        months = {},
                        weekdays = {},
                        start = "06:00",
                        ["end"] = "22:00",
                        enabled = true,
                        selected = true,
                        in_force = true,
                    },
                },
                displays = {
                    {
                        connector = "eDP-1",
                        assigned_playlist_id = "day",
                        assigned_playlist = "Day set",
                        playlist_id = "day",
                        playlist = "Day set",
                        entry_id = "morning",
                        kind = "still",
                        still = "/tmp/morning.png",
                        motion_active = false,
                    },
                },
            }
            local os = { time = function() return now end }
            local noctalia = {
                getConfig = function(key)
                    if key == "binary_path" then return configuredBinary end
                    if key == "refresh_interval_seconds" then return 15 end
                    return nil
                end,
                string = {
                    trim = function(value)
                        return string.match(tostring(value), "^%s*(.-)%s*$")
                    end,
                },
                expandPath = function(path) return path end,
                getenv = function(name) return env[name] end,
                fileExists = function(path)
                    return path == configuredBinary or path == configuredRuntime or installFiles[path] == true
                end,
                commandExists = function(name)
                    if name == "systemctl" then return systemctlAvailable end
                    if name == "wall-in-one" then return configuredBinary == "" end
                    if name == "wall-in-one-service" then return configuredBinary == "" end
                    return false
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
                tr = function(key) return key end,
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
    def test_service_process_shapes_and_bounds_in_mock_host(self) -> None:
        self.run_service_case(r"""
            local quotedBinary = "'/tmp/wall in '\"'\"' one/wall-in-one'"
            local quotedRuntime = "'/tmp/wall in '\"'\"' one/wall-in-one-service'"
            -- The plugin probes first and starts nothing when the service
            -- answers.
            assert(#calls == 1 and calls[1].command == quotedBinary .. " ctl status")
            assert(calls[1].timeout == 55000)
            complete(healthy)
            assert(#calls == 1, "a healthy runtime was started again")
            assert(published().running == true and published().launching == false)
            assert(published().lifecycle == "running" and published().restartAt == 0)
            assert(published().playlist == "Day set" and published().entryId == "morning")
            assert(published().shuffle == true and published().cycleEnabled == true)
            assert(published().playbackState == "playing" and published().stopped == false)
            assert(published().cycleDefault == false and published().cycleSource == "manual")
            assert(intervals[#intervals] == 15000, "resting polling")

            -- That one status reply also publishes the complete menu. No
            -- authoring process or listing round trip exists in this test.
            local menu = states[MENU_KEY]
            assert(#menu.playlists == 2 and menu.playlists[1].name == "Day set")
            assert(menu.playlists[1].active == true and menu.playlists[1].entries == 4)
            assert(menu.playlists[1].id == "day" and menu.playlists[1].cover == "")
            assert(menu.schedule == nil and menu.schedules == nil, "the panel no longer reads rule inventory")
            assert(menu.displays[1].connector == "eDP-1" and menu.displays[1].playlist == "Day set")
            -- The bar shows the wallpaper: the still's name, not the playlist.
            assert(menu.displays[1].name == "morning" and published().showing == "morning")

            -- A session-only health record schedules one serialized durable
            -- hand-off. A durable record does not recursively reschedule it.
            fixtureStatus.taboo_entries = { { durable = false } }
            publishStatus("RUNTIME_STATUS")
            expect(quotedBinary .. " --sync-runtime-health")
            assert(calls[#calls].timeout == 55000)
            fixtureStatus.taboo_entries = { { durable = true } }
            complete({ timedOut = false, exitCode = 0, stdout = "saved", stderr = "" })
            expect(quotedBinary .. " ctl status")
            local total = #calls
            complete(healthy)
            assert(#calls == total, "durable health recursively scheduled another sync")

            fixtureStatus.status_version = 99
            publishStatus("RUNTIME_STATUS")
            assert(published().running == false)
            assert(string.find(published().error, "invalid_status", 1, true) ~= nil)
            fixtureStatus.status_version = 2
            fixtureStatus.taboo_entries = {}
            publishStatus("RUNTIME_STATUS")

            fixtureStatus.power_source = "battery"
            fixtureStatus.power_available = true
            fixtureStatus.stop_animations_on_battery = true
            fixtureStatus.animations_inhibited = true
            fixtureStatus.animation_inhibition_reason = "battery"
            publishStatus("RUNTIME_STATUS")
            assert(published().powerSource == "battery" and published().powerAvailable)
            assert(published().stopAnimationsOnBattery and published().animationsInhibited)
            assert(published().animationInhibitionReason == "battery")
            assert(published().playbackState == "playing", "power state replaced manual playback")

            -- Arguments and a configured path containing spaces and quotes are
            -- independently shell-quoted.
            onIpc("playlist-use", { argument = "Night's set" })
            expect(quotedBinary .. " ctl playlist-use 'Night'\"'\"'s set'")
            assert(calls[#calls].timeout == 55000)
            complete({ timedOut = false, exitCode = 0, stdout = "playing Night's set", stderr = "" })
            expect(quotedBinary .. " ctl status")
            complete(healthy)

            -- A startup action replays only after an accepted status-v2
            -- reply; a newer schema fails closed without sending it.
            fixtureStatus.status_version = 99
            onIpc("next", nil)
            complete(down)
            assert(published().lifecycle == "restarting" and published().restartAt == now + 5)
            tick(5)
            expect("wall-in-one-lock-probe")
            complete(free)
            expect(quotedBinary .. " --service-startup-prepare")
            complete(ok)
            expect(quotedRuntime .. " --check-config")
            complete(ok)
            assert(calls[#calls - 1].command == quotedRuntime .. " --wait-for-config")
            assert(calls[#calls - 1].callback == nil and calls[#calls - 1].timeout == nil)
            expect(quotedBinary .. " ctl status")
            assert(calls[#calls].timeout == 6000 and intervals[#intervals] == 250)
            total = #calls
            complete(healthy)
            assert(#calls == total, "incompatible status replayed a captured action")
            assert(published().running == false)
            fixtureStatus.status_version = 2
        """)

    def run_service_case(
        self, checks: str, files: tuple[str, ...] = (), packaged: bool = False, seed: str = ""
    ) -> None:
        runtime = require_tool(self, "luau")
        complete = SERVICE_HELPERS
        with tempfile.TemporaryDirectory(prefix="wio-behavior-") as temporary:
            script = Path(temporary) / "case.luau"
            # `packaged`: no executable override, with systemctl, as installed.
            seed_lines = 'configuredBinary = ""\nsystemctlAvailable = true\n' if packaged else ""
            seed_lines += "".join(f'installFiles["{path}"] = true\n' for path in files) + seed
            script.write_text(textwrap.dedent(self.service_prefix()) + seed_lines + module_shim() + "\n" + read("service.luau")
                + textwrap.dedent(complete) + textwrap.dedent(checks))
            result = subprocess.run([str(runtime), str(script)], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_load_starts_a_stopped_runtime_through_the_right_path(self) -> None:
        for systemd in (False, True):
            with self.subTest(systemd=systemd):
                self.run_service_case(r"""
                    if SYSTEMD then
                        configuredBinary = ""
                        systemctlAvailable = true
                    end
                    -- Plugin load found nothing listening: start at once.
                    complete(down)
                    if SYSTEMD then
                        expect("systemctl --user show wall-in-one.service -p LoadState")
                        complete(unit("inactive"))
                    end
                    expect("sh -c ")
                    expect("wall-in-one-lock-probe")
                    expect("'/run/user/1000/wall-in-one-runtime.sock.lock'")
                    expect("'/home/tester/.local/state/wall-in-one/.deployed-upgrade-v1.json.mutation.lock'")
                    expect("'/home/tester/.local/state/wall-in-one/.legacy-migration-v1.json.mutation.lock'")
                    complete(free)
                    assert(published().launching and published().lifecycle == "starting")
                    if SYSTEMD then
                        assert(calls[#calls].command == "systemctl --user start wall-in-one.service")
                        assert(calls[#calls].timeout == 55000)
                        complete(ok)
                    else
                        expect("--service-startup-prepare")
                        complete(ok)
                        expect("--check-config")
                        complete(ok)
                        assert(calls[#calls - 1].command:find("--wait-for-config", 1, true))
                    end
                    expect("ctl status")
                    assert(calls[#calls].timeout == 6000 and intervals[#intervals] == 250)
                    complete(healthy)
                    assert(published().running and published().lifecycle == "running")
                    assert(intervals[#intervals] == 15000, "readiness restores resting polling")
                    if SYSTEMD then
                        assert(count("--service-startup-prepare") == 0, "the unit owns its own preflight")
                    else
                        assert(count("systemctl") == 0, "an executable override never touches systemd")
                    end
                """.replace("SYSTEMD", "true" if systemd else "false"))

    def test_install_kind_is_detected_and_published(self) -> None:
        cases = (
            ("nix", ("/home/tester/.nix-profile/bin/wall-in-one",)),
            ("nix", ("/etc/profiles/per-user/tester/bin/wall-in-one",)),
            ("system", ("/usr/bin/wall-in-one",)),
            # Not a distribution location: a hand-made link or a source install.
            ("unknown", ("/usr/local/bin/wall-in-one",)),
            # Two profile links are one kind (the same store path): no conflict.
            (
                "nix",
                (
                    "/home/tester/.nix-profile/bin/wall-in-one",
                    "/home/tester/.local/state/nix/profile/bin/wall-in-one",
                    "/run/current-system/sw/bin/wall-in-one",
                ),
            ),
            ("unknown", ()),
        )
        for kind, files in cases:
            with self.subTest(kind=kind, files=files):
                self.run_service_case(
                    f"""
                    assert(published().installKind == "{kind}", tostring(published().installKind))
                    assert(published().installConflict == false)
                    -- Behaves as before: the status probe runs, and a stopped
                    -- runtime is started through the user unit.
                    expect("ctl status")
                    complete(down)
                    expect("systemctl --user show")
                    assert(published().lifecycle ~= "conflict")
                    """,
                    files,
                    packaged=True,
                )

    def test_nix_and_system_installs_together_start_nothing(self) -> None:
        self.run_service_case(
            r"""
            assert(published().installConflict == true and published().installKind == "unknown")
            assert(published().installNix == "/home/tester/.nix-profile/bin/wall-in-one")
            assert(published().installSystem == "/usr/bin/wall-in-one")
            assert(published().lifecycle == "conflict")
            -- Read-only status still goes out and a live runtime still shows.
            expect("ctl status")
            complete(healthy)
            assert(published().running == true and published().installConflict == true)
            -- Nothing but status is ever sent: not a verb, not the app.
            local sent = #calls
            onIpc("next", nil)
            onIpc("launch", nil)
            onIpc("open-app", "browse")
            assert(#calls == sent, "a conflict let a command through")
            assert(published().error ~= "")
            -- A stopped runtime is neither started nor restarted, at any delay.
            onIpc("refresh", nil)
            complete(down)
            assert(published().lifecycle == "conflict" and published().restartAt == 0)
            for _ = 1, 8 do tick(400) end
            for _, call in ipairs(calls) do
                assert(not string.find(call.command, "systemctl", 1, true), call.command)
                assert(not string.find(call.command, "--wait-for-config", 1, true), call.command)
                assert(not string.find(call.command, "startup-prepare", 1, true), call.command)
            end
            -- Removing one install resumes normal handling, starting the unit.
            installFiles["/usr/bin/wall-in-one"] = nil
            tick(61)
            tick(61)
            local last = #calls
            if calls[last].callback ~= nil and not calls[last].answered then complete(down) end
            assert(published().installConflict == false and published().installKind == "nix")
            assert(count("systemctl --user show") >= 1, "the runtime was not inspected after the conflict ended")
            """,
            ("/home/tester/.nix-profile/bin/wall-in-one", "/usr/bin/wall-in-one"),
            packaged=True,
        )

    def test_reported_install_kind_wins_for_display(self) -> None:
        # (path files, reported install_kind, shown kind, reported, mismatch)
        nix = ("/home/tester/.nix-profile/bin/wall-in-one",)
        system = ("/usr/bin/wall-in-one",)
        cases = (
            (system, '"nix"', "nix", "nix", True),
            (nix, '"system"', "system", "system", True),
            (nix, '"nix"', "nix", "nix", False),
            (system, '"source"', "source", "source", False),
            ((), '"source"', "source", "source", False),
            # No path hit at all: the report still shows, with nothing to mismatch.
            ((), '"nix"', "nix", "nix", False),
            # A 0.3 service has no key; an unknown or mistyped value is ignored.
            (system, "nil", "system", "", False),
            (nix, '"flatpak"', "nix", "", False),
            (nix, '""', "nix", "", False),
            (system, "7", "system", "", False),
        )
        for files, reported, shown, kind, mismatch in cases:
            with self.subTest(files=files, reported=reported):
                self.run_service_case(
                    f"""
                    fixtureStatus.install_kind = {reported}
                    expect("ctl status")
                    complete(healthy)
                    assert(published().running == true)
                    assert(published().installKind == "{shown}", tostring(published().installKind))
                    assert(published().installKindReported == "{kind}", tostring(published().installKindReported))
                    assert(published().installMismatch == {str(mismatch).lower()})
                    assert(published().installConflict == false)
                    """,
                    files,
                    packaged=True,
                )

    def test_reported_kind_resets_when_the_service_stops(self) -> None:
        self.run_service_case(
            r"""
            fixtureStatus.install_kind = "nix"
            complete(healthy)
            assert(published().installKindReported == "nix" and published().installMismatch == true)
            onIpc("refresh", nil)
            complete(down)
            -- Not running: back to path detection, with no stale mismatch.
            assert(published().installKindReported == "" and published().installMismatch == false)
            assert(published().installKind == "system")
            """,
            ("/usr/bin/wall-in-one",),
            packaged=True,
        )

    def test_conflict_still_blocks_when_the_service_reports_a_kind(self) -> None:
        self.run_service_case(
            r"""
            fixtureStatus.install_kind = "nix"
            expect("ctl status")
            complete(healthy)
            assert(published().running == true)
            assert(published().installKind == "nix" and published().installKindReported == "nix")
            assert(published().installConflict == true, "a reported kind cleared the conflict")
            assert(published().installMismatch == false)
            local sent = #calls
            onIpc("next", nil)
            onIpc("launch", nil)
            onIpc("open-app", "browse")
            assert(#calls == sent, "a conflict let a command through")
            assert(published().error ~= "")
            -- Down again: still a conflict, still no start of any kind.
            onIpc("refresh", nil)
            complete(down)
            assert(published().lifecycle == "conflict" and published().installKindReported == "")
            for _ = 1, 8 do tick(400) end
            for _, call in ipairs(calls) do
                assert(not string.find(call.command, "systemctl", 1, true), call.command)
                assert(not string.find(call.command, "--wait-for-config", 1, true), call.command)
            end
            """,
            ("/home/tester/.nix-profile/bin/wall-in-one", "/usr/bin/wall-in-one"),
            packaged=True,
        )

    # ---- companion 0.3.0 review fixes ----

    NIX_BIN = "/home/tester/.nix-profile/bin/wall-in-one"
    SYSTEM_BIN = "/usr/bin/wall-in-one"
    NOT_FOUND = '{timedOut=false, exitCode=0, stdout="LoadState=not-found\\nActiveState=inactive\\n"}'
    # Answers whatever call is pending the way a stopped service with UNIT would.
    DRIVE = r"""
        local socketPresent = false
        local function drive(reply, steps, prepare)
            for _ = 1, steps do
                tick(5)
                local call = calls[#calls]
                if call.callback ~= nil and not call.answered then
                    if ran("ctl status") then complete(down)
                    elseif ran("systemctl --user show") then
                        complete(if type(reply) == "function" then reply() else reply)
                    elseif ran("test -S") then
                        complete(if socketPresent then ok else { timedOut=false, exitCode=1, stdout="", stderr="" })
                    elseif ran("wall-in-one-lock-probe") then complete(free)
                    elseif ran("--service-startup-prepare") then complete(prepare or ok)
                    elseif ran("--check-config") or ran("systemctl --user start")
                        or ran("reset-failed") then complete(ok) end
                end
            end
        end
    """

    def test_no_user_unit_falls_back_to_a_direct_start(self) -> None:
        self.run_service_case(
            self.DRIVE + r"""
            local notFound = REPLY
            assert(published().installKind == "nix")
            expect("ctl status")
            complete(down)
            expect("systemctl --user show")
            complete(notFound)
            drive(notFound, 70)
            assert(count("--service-startup-prepare") >= 1,
                "no unit exists and nothing was started directly; lifecycle=" .. published().lifecycle)
            assert(count("--check-config") >= 1)
            assert(count("systemctl --user start") == 0 and count("reset-failed") == 0)
            assert(published().installMode == "direct")
            """.replace("REPLY", self.NOT_FOUND),
            (self.NIX_BIN,),
            packaged=True,
        )

    def test_a_unit_that_appears_later_is_used_the_next_time_a_start_is_needed(self) -> None:
        self.run_service_case(
            self.DRIVE + r"""
            local notFound = REPLY
            expect("ctl status")
            complete(down)
            complete(notFound)
            expect("wall-in-one-lock-probe")
            complete(free)
            expect("--service-startup-prepare")
            complete(ok)
            complete(ok)
            expect("ctl status")
            complete(healthy)
            -- The directly started runtime answers; its owner is checked once.
            expect("systemctl --user show")
            complete(notFound)
            assert(published().running == true and published().installMode == "direct")
            -- The unit appears. It is only read (never started) while the
            -- runtime runs.
            for _ = 1, 3 do
                tick(400)
                if ran("ctl status") and not calls[#calls].answered then complete(healthy) end
                if ran("systemctl --user show") and not calls[#calls].answered then complete(unit("inactive")) end
            end
            assert(published().running == true and published().installMode == "direct")
            assert(count("systemctl --user start") == 0, "the unit was started over a running runtime")
            -- It dies later: now the unit is seen and used.
            onIpc("refresh", nil)
            complete(down)
            expect("systemctl --user show")
            complete(unit("failed", "exit-code"))
            drive(unit("failed", "exit-code"), 30)
            assert(count("systemctl --user start") >= 1, "the unit was not used once it existed")
            assert(published().installMode == "unit", tostring(published().installMode))
            """.replace("REPLY", self.NOT_FOUND),
            (self.NIX_BIN,),
            packaged=True,
        )

    def test_masked_and_bad_unit_stay_terminal_even_with_a_binary(self) -> None:
        for reply, lifecycle in (
            ('{timedOut=false, exitCode=0, stdout="LoadState=masked\\nActiveState=inactive\\n"}', "disabled"),
            ('{timedOut=false, exitCode=0, stdout="LoadState=bad-setting\\n"}', "unit-unavailable"),
        ):
            with self.subTest(lifecycle=lifecycle):
                self.run_service_case(
                    self.DRIVE + r"""
                    expect("ctl status")
                    complete(down)
                    complete(REPLY)
                    drive(REPLY, 70)
                    assert(published().lifecycle == "LIFECYCLE", published().lifecycle)
                    assert(count("--service-startup-prepare") == 0 and count("systemctl --user start") == 0)
                    """.replace("REPLY", reply).replace("LIFECYCLE", lifecycle),
                    (self.NIX_BIN,),
                    packaged=True,
                )

    def test_direct_start_is_pinned_to_the_install_found(self) -> None:
        # Only the Nix install is found; a stray /usr/bin/wall-in-one-service
        # must not be what a direct start runs.
        self.run_service_case(
            r"""
            expect("ctl status")
            complete(down)
            expect("wall-in-one-lock-probe")
            complete(free)
            expect("--service-startup-prepare")
            assert(string.find(calls[#calls].command, "'/home/tester/.nix-profile/bin/wall-in-one' --service-startup-prepare", 1, true),
                calls[#calls].command)
            complete(ok)
            expect("'/home/tester/.nix-profile/bin/wall-in-one-service' --check-config")
            """,
            (self.NIX_BIN, "/home/tester/.nix-profile/bin/wall-in-one-service", "/usr/bin/wall-in-one-service"),
            seed='systemctlAvailable = false\n',
            packaged=True,
        )

    def test_conflict_found_mid_start_stops_every_chained_step(self) -> None:
        both = (self.NIX_BIN,)
        # 1. The periodic recheck finds it while the preflight runs.
        self.run_service_case(
            r"""
            complete(healthy)
            tick(170)
            expect("ctl status")
            complete(down)
            assert(published().lifecycle == "restarting")
            tick(5)
            expect("wall-in-one-lock-probe")
            complete(free)
            expect("--service-startup-prepare")
            installFiles["/usr/bin/wall-in-one"] = true
            tick(5)
            assert(published().installConflict == true and published().lifecycle == "conflict", published().lifecycle)
            assert(published().launching == false, "Starting... stayed on")
            assert(intervals[#intervals] ~= 250, "fast polling stayed on")
            answer("--service-startup-prepare", ok)
            if ran("--check-config") then complete(ok) end
            assert(count("--wait-for-config") == 0, "the runtime was started under a conflict")
            assert(published().lifecycle == "conflict")
            """,
            both,
            seed='systemctlAvailable = false\n',
            packaged=True,
        )
        # 2. A settings change finds it between the preflight and the config check.
        self.run_service_case(
            r"""
            expect("ctl status")
            complete(down)
            expect("wall-in-one-lock-probe")
            complete(free)
            expect("--service-startup-prepare")
            answer("--service-startup-prepare", ok)
            expect("--check-config")
            installFiles["/usr/bin/wall-in-one"] = true
            onConfigChanged()
            assert(published().installConflict == true and published().launching == false)
            answer("--check-config", ok)
            assert(count("--wait-for-config") == 0, "the runtime was started under a conflict")
            """,
            both,
            seed='systemctlAvailable = false\n',
            packaged=True,
        )
        # 3. The unit's reset-failed then start chain.
        self.run_service_case(
            r"""
            expect("ctl status")
            complete(down)
            expect("systemctl --user show")
            complete(unit("failed", "start-limit-hit"))
            assert(published().lifecycle == "start-limit", published().lifecycle)
            tick(300)
            if ran("ctl status") then complete(down) end
            if ran("systemctl --user show") then complete(unit("failed", "start-limit-hit")) end
            expect("wall-in-one-lock-probe")
            complete(free)
            expect("systemctl --user reset-failed")
            installFiles["/usr/bin/wall-in-one"] = true
            onConfigChanged()
            assert(published().installConflict == true)
            answer("systemctl --user reset-failed", ok)
            assert(count("systemctl --user start") == 0, "the unit was started under a conflict")
            assert(published().lifecycle == "conflict" and published().launching == false)
            """,
            both,
            packaged=True,
        )

    def test_usr_local_bin_is_not_a_system_package(self) -> None:
        # A hand-made link into a Nix profile or a source install: no conflict.
        self.run_service_case(
            r"""
            assert(published().installConflict == false,
                "false conflict: " .. published().installNix .. " " .. published().installSystem)
            assert(published().installKind == "nix")
            """,
            (self.NIX_BIN, "/usr/local/bin/wall-in-one"),
            packaged=True,
        )
        installs = read("lib/install.luau")
        self.assertNotIn('"/usr/local/bin/wall-in-one"', installs.split("M.SYSTEM")[1].split("}")[0])

    def test_executable_override_starts_directly_and_says_so(self) -> None:
        # The documented way out of a conflict means a direct start; the
        # settings text and the conflict text must tell the user to turn the
        # user unit off.
        self.run_service_case(
            r"""
            complete(down)
            configuredBinary = "/home/tester/.nix-profile/bin/wall-in-one"
            onConfigChanged()
            complete(down)
            assert(published().installConflict == false and published().installMode == "direct")
            if ran("wall-in-one-lock-probe") then complete(free) end
            assert(count("systemctl --user") == 0, "the override still used the user unit")
            """,
            (self.NIX_BIN, self.SYSTEM_BIN),
            packaged=True,
        )
        text = json.loads(read("translations/en.json"))
        for words in (text["settings"]["binary"]["description"], text["state"]["install_conflict"]):
            self.assertIn("directly", words)
            self.assertIn("user unit", words)
        self.assertIn("Executable", text["panel"]["banner"]["install_conflict"])
        self.assertIn("Executable", text["state"]["install_conflict"])

    def test_banner_refresh_rechecks_the_installs_at_once(self) -> None:
        self.run_service_case(
            r"""
            complete(healthy)
            assert(published().installConflict == true)
            installFiles["/usr/bin/wall-in-one"] = nil
            -- Another status (the panel opening) does not look again...
            tick(1)
            if ran("ctl status") and not calls[#calls].answered then complete(healthy) end
            assert(published().installConflict == true)
            -- ...but Refresh does, by either route.
            noctalia.state.set(COMMAND_KEY, { verb = "status" })
            if ran("ctl status") and not calls[#calls].answered then complete(healthy) end
            assert(published().installConflict == false, "Refresh did not recheck the installs")
            installFiles["/usr/bin/wall-in-one"] = true
            tick(181)
            if ran("ctl status") and not calls[#calls].answered then complete(healthy) end
            assert(published().installConflict == true)
            installFiles["/usr/bin/wall-in-one"] = nil
            onIpc("refresh", nil)
            assert(published().installConflict == false, "onIpc refresh did not recheck the installs")
            """,
            (self.NIX_BIN, self.SYSTEM_BIN),
            packaged=True,
        )

    def test_mismatch_mode_is_read_from_the_unit_not_guessed(self) -> None:
        # Service reports "system", only the Nix install is found.
        for systemd, reply, mode in (
            (True, 'unit("active")', "unit"),
            (True, 'unit("inactive")', "direct"),
            (True, self.NOT_FOUND, "direct"),
            # A failed read-only look says nothing: no guess either way.
            (True, '{timedOut=false, exitCode=1, stderr="Failed to connect to bus"}', "unknown"),
            (False, None, "direct"),
        ):
            with self.subTest(mode=mode, reply=reply):
                probe = "" if reply is None else f"""
                    expect("systemctl --user show")
                    assert(published().installMode == "unknown", "guessed before the unit was read")
                    complete({reply})
                    """
                self.run_service_case(
                    r"""
                    fixtureStatus.install_kind = "system"
                    local before = count("systemctl --user show")
                    complete(healthy)
                    assert(published().installMismatch == true)
                    PROBE
                    assert(published().installMode == "MODE", tostring(published().installMode))
                    """.replace("PROBE", probe).replace("MODE", mode),
                    (self.NIX_BIN,),
                    packaged=True,
                    seed=f"systemctlAvailable = {str(systemd).lower()}\n",
                )
        # The loaded unit's file is published, so a unit pointing at the other
        # install is visible.
        self.run_service_case(
            r"""
            fixtureStatus.install_kind = "system"
            complete(healthy)
            expect("systemctl --user show")
            complete({ timedOut=false, exitCode=0,
                stdout="LoadState=loaded\nActiveState=active\nSubState=running\nResult=success\n"
                    .. "FragmentPath=/usr/lib/systemd/user/wall-in-one.service\n" })
            assert(published().installUnitPath == "/usr/lib/systemd/user/wall-in-one.service")
            assert(published().installMode == "unit")
            -- Read once, not on every status.
            tick(20)
            if ran("ctl status") and not calls[#calls].answered then complete(healthy) end
            assert(count("systemctl --user show") == 1)
            """,
            (self.NIX_BIN,),
            packaged=True,
        )

    def test_failing_direct_starts_re_ask_for_the_unit_after_300_s(self) -> None:
        self.run_service_case(
            self.DRIVE + r"""
            local unitNow = function() return NOTFOUND end
            local failing = { timedOut=false, exitCode=1, stdout="", stderr="preflight failed" }
            expect("ctl status")
            complete(down)
            expect("systemctl --user show")
            complete(unitNow())
            drive(unitNow, 20, failing)
            assert(count("--service-startup-prepare") >= 2, "direct starts did not loop")
            -- The user links the unit in (or enables targets.genericLinux).
            unitNow = function() return unit("inactive") end
            local shows = count("systemctl --user show")
            drive(unitNow, 200, failing)
            assert(count("systemctl --user show") > shows,
                "the unit was not asked about again in 1000 s of failing direct starts")
            assert(count("systemctl --user start") >= 1, "the unit was not used once it appeared")
            """.replace("NOTFOUND", self.NOT_FOUND),
            (self.NIX_BIN, self.NIX_BIN + "-service"),
            packaged=True,
        )
        # A settings change asks at once, without waiting for a failed start.
        self.run_service_case(
            self.DRIVE + r"""
            local unitNow = function() return NOTFOUND end
            expect("ctl status")
            complete(down)
            complete(unitNow())
            drive(unitNow, 4, { timedOut=false, exitCode=1, stdout="", stderr="preflight failed" })
            assert(published().lifecycle == "restarting", published().lifecycle)
            local shows = count("systemctl --user show")
            onConfigChanged()
            for _ = 1, 3 do
                if ran("ctl status") and not calls[#calls].answered then complete(down) end
            end
            tick(1)
            expect("systemctl --user show")
            assert(count("systemctl --user show") == shows + 1)
            """.replace("NOTFOUND", self.NOT_FOUND),
            (self.NIX_BIN, self.NIX_BIN + "-service"),
            packaged=True,
        )

    BUS_ERROR = '{ timedOut=false, exitCode=1, stdout="", stderr="Failed to connect to bus: No medium found" }'
    # A unit that lost the singleton lock and waits to retry.
    AUTO_RESTART = (
        '{ timedOut=false, exitCode=0, stdout=table.concat({ "LoadState=loaded", "ActiveState=activating",'
        ' "SubState=auto-restart", "Result=exit-code", "ExecMainStatus=1",'
        ' "FragmentPath=/home/tester/.config/systemd/user/wall-in-one.service" }, "\\n") .. "\\n" }'
    )

    def test_no_user_manager_needs_two_sightings_before_a_direct_start(self) -> None:
        # No $XDG_RUNTIME_DIR/systemd/private socket, seen twice more than 5 s
        # apart: only then does the service start directly.
        self.run_service_case(
            self.DRIVE + r"""
            local busError = BUS
            expect("ctl status")
            complete(down)
            complete(busError)
            expect("test -S '/run/user/1000/systemd/private'")
            complete({ timedOut=false, exitCode=1, stdout="", stderr="" })
            assert(count("--service-startup-prepare") == 0, "started on one sighting")
            tick(1)
            assert(count("--service-startup-prepare") == 0 and count("lock-probe") == 0, "started within 5 s")
            drive(function() return busError end, 70)
            assert(count("--service-startup-prepare") >= 1,
                "no user manager: lifecycle=" .. published().lifecycle .. ", never started")
            assert(count("systemctl --user start") == 0)
            assert(published().installMode == "direct")
            """.replace("BUS", self.BUS_ERROR),
            (self.NIX_BIN, self.NIX_BIN + "-service"),
            packaged=True,
        )
        # An unset XDG_RUNTIME_DIR is no user manager, with no socket test.
        self.run_service_case(
            self.DRIVE + r"""
            local busError = BUS
            expect("ctl status")
            complete(down)
            complete(busError)
            assert(count("test -S") == 0 and count("--service-startup-prepare") == 0)
            drive(function() return busError end, 70)
            assert(count("--service-startup-prepare") >= 1, "lifecycle=" .. published().lifecycle)
            """.replace("BUS", self.BUS_ERROR),
            (self.NIX_BIN, self.NIX_BIN + "-service"),
            packaged=True,
            seed="env.XDG_RUNTIME_DIR = nil\n",
        )

    def test_one_transient_show_failure_does_not_start_directly(self) -> None:
        # The socket exists, so a failed `show` is a user manager busy
        # re-executing: unavailable for now, asked again soon, never a start.
        self.run_service_case(
            self.DRIVE + r"""
            socketPresent = true
            local autoRestart = AUTO
            complete(healthy)
            tick(15)
            expect("ctl status")
            complete(down)
            expect("systemctl --user show")
            complete(BUS)
            expect("test -S")
            complete(ok)
            assert(published().lifecycle == "unit-unavailable", published().lifecycle)
            drive(function() return autoRestart end, 6)
            assert(count("--service-startup-prepare") == 0,
                "a transient show failure started a direct runtime; lifecycle=" .. published().lifecycle)
            """.replace("BUS", self.BUS_ERROR).replace("AUTO", self.AUTO_RESTART),
            (self.NIX_BIN, self.NIX_BIN + "-service"),
            packaged=True,
        )

    def test_a_failing_show_with_the_socket_present_backs_off(self) -> None:
        # A stale socket file or a manager that keeps refusing: 2 s rechecks
        # for the first ~30 s, then every 5 minutes; nothing is ever started.
        self.run_service_case(
            self.DRIVE + r"""
            socketPresent = true
            local busError = BUS
            expect("ctl status")
            complete(down)
            complete(busError)
            drive(function() return busError end, 120)   -- 600 s
            local spawned = count("systemctl --user show") + count("test -S")
            assert(spawned <= 60, spawned .. " show/test processes in 10 min")
            assert(count("--service-startup-prepare") == 0)
            -- A successful show starts the fast count again.
            assert(published().lifecycle == "unit-unavailable", published().lifecycle)
            """.replace("BUS", self.BUS_ERROR),
            (self.NIX_BIN, self.NIX_BIN + "-service"),
            packaged=True,
        )

    def test_an_old_or_timed_out_sighting_does_not_start_a_direct_runtime(self) -> None:
        # One sighting long before the second is not "two": the window is 60 s.
        self.run_service_case(
            self.DRIVE + r"""
            local busError = BUS
            expect("ctl status")
            complete(down)
            complete(busError)
            expect("test -S")
            complete({ timedOut=false, exitCode=1, stdout="", stderr="" })
            assert(count("--service-startup-prepare") == 0)
            -- The runtime comes back (a sighting is forgotten when it runs)...
            tick(1)
            if ran("ctl status") and not calls[#calls].answered then complete(healthy) end
            tick(300)
            if ran("ctl status") and not calls[#calls].answered then complete(down) end
            expect("systemctl --user show")
            complete(busError)
            expect("test -S")
            complete({ timedOut=false, exitCode=1, stdout="", stderr="" })
            assert(count("--service-startup-prepare") == 0, "an old sighting counted as the first of two")
            """.replace("BUS", self.BUS_ERROR),
            (self.NIX_BIN, self.NIX_BIN + "-service"),
            packaged=True,
        )
        # A timed-out socket test proves nothing: transient, no direct start.
        self.run_service_case(
            self.DRIVE + r"""
            local busError = BUS
            expect("ctl status")
            complete(down)
            complete(busError)
            expect("test -S")
            complete({ timedOut=true, exitCode=-1, stdout="", stderr="" })
            assert(published().lifecycle == "unit-unavailable", published().lifecycle)
            for _ = 1, 3 do
                tick(3)
                if ran("systemctl --user show") and not calls[#calls].answered then complete(busError) end
                if ran("test -S") and not calls[#calls].answered then
                    complete({ timedOut=true, exitCode=-1, stdout="", stderr="" })
                end
            end
            assert(count("--service-startup-prepare") == 0, "a test -S timeout counted as no socket")
            """.replace("BUS", self.BUS_ERROR),
            (self.NIX_BIN, self.NIX_BIN + "-service"),
            packaged=True,
        )

    def test_a_failed_read_only_probe_does_not_decide_the_next_start(self) -> None:
        self.run_service_case(
            self.DRIVE + r"""
            local autoRestart = AUTO
            fixtureStatus.install_kind = "system"
            complete(healthy)
            expect("systemctl --user show")
            complete(BUS)
            assert(published().installMode == "unknown", published().installMode)
            tick(15)
            expect("ctl status")
            complete(down)
            local before = count("systemctl --user show")
            drive(function() return autoRestart end, 4)
            assert(count("systemctl --user show") > before, "the outage was not put to systemd")
            assert(count("--service-startup-prepare") == 0, "a failed probe led to a direct start")
            """.replace("BUS", self.BUS_ERROR).replace("AUTO", self.AUTO_RESTART),
            (self.NIX_BIN,),
            packaged=True,
        )

    def test_probe_and_inspect_overlap(self) -> None:
        # A probe still in flight when the runtime dies must not overturn the
        # unit start that inspect decided on.
        self.run_service_case(
            self.DRIVE + r"""
            fixtureStatus.install_kind = "system"
            complete(healthy)
            expect("systemctl --user show")
            local probe = calls[#calls]
            onIpc("next", nil)
            expect("ctl next")
            complete(down)
            answer("systemctl --user show", unit("failed", "exit-code"))
            probe.answered = true
            probe.callback(BUS)
            drive(function() return unit("failed", "exit-code") end, 6)
            assert(count("--service-startup-prepare") == 0, "a stale probe switched a unit start to a direct start")
            assert(count("systemctl --user start") >= 1)
            """.replace("BUS", self.BUS_ERROR),
            (self.NIX_BIN,),
            packaged=True,
        )

    def test_activating_unit_is_not_taken_as_the_owner(self) -> None:
        self.run_service_case(
            r"""
            expect("ctl status")
            complete(down)
            complete(NOTFOUND)
            expect("wall-in-one-lock-probe")
            complete(free)
            expect("--service-startup-prepare")
            complete(ok)
            complete(ok)
            expect("ctl status")
            complete(healthy)
            expect("systemctl --user show")
            complete(AUTO)
            assert(published().installMode == "direct", published().installMode)
            """.replace("NOTFOUND", self.NOT_FOUND).replace("AUTO", self.AUTO_RESTART),
            (self.NIX_BIN, self.NIX_BIN + "-service"),
            packaged=True,
        )

    def test_probe_rate_is_bounded_when_show_times_out(self) -> None:
        self.run_service_case(
            r"""
            fixtureStatus.install_kind = "system"
            complete(healthy)
            for _ = 1, 20 do
                if ran("systemctl --user show") and not calls[#calls].answered then
                    complete({ timedOut=true, exitCode=-1, stdout="", stderr="" })
                end
                tick(15)
                if ran("ctl status") and not calls[#calls].answered then complete(healthy) end
            end
            assert(count("systemctl --user show") <= 3, "probed " .. count("systemctl --user show") .. " times")
            """,
            (self.NIX_BIN,),
            packaged=True,
        )

    def test_a_path_build_needs_the_executable_setting_once_an_install_is_found(self) -> None:
        # Documented: with a Nix install found, the found install is what runs.
        # A build on PATH is used by setting Executable (a direct start, and no
        # install check).
        self.run_service_case(
            r"""
            expect("ctl status")
            assert(string.find(calls[#calls].command, "'/home/tester/.nix-profile/bin/wall-in-one' ctl status", 1, true),
                calls[#calls].command)
            configuredBinary = "/tmp/dev/wall-in-one"
            installFiles["/tmp/dev/wall-in-one"] = true
            complete(down)
            onConfigChanged()
            for _ = 1, 6 do
                tick(5)
                local call = calls[#calls]
                if call.callback ~= nil and not call.answered then complete(down) end
            end
            local last
            for _, call in ipairs(calls) do
                if string.find(call.command, "ctl status", 1, true) then last = call.command end
            end
            assert(string.find(last, "'/tmp/dev/wall-in-one' ctl status", 1, true), last)
            assert(published().installMode == "direct" and published().installConflict == false)
            """,
            (self.NIX_BIN,),
            packaged=True,
        )

    def test_unit_runtime_that_won_the_race_is_shown_as_unit(self) -> None:
        # A direct start is accepted, but the unit (which appeared meanwhile)
        # is what answers: one read-only look corrects the mode.
        self.run_service_case(
            r"""
            expect("ctl status")
            complete(down)
            complete(NOTFOUND)
            expect("wall-in-one-lock-probe")
            complete(free)
            expect("--service-startup-prepare")
            complete(ok)
            complete(ok)
            expect("ctl status")
            complete(healthy)
            assert(published().running == true and published().installMode == "direct")
            expect("systemctl --user show")
            complete(unit("active"))
            assert(published().installMode == "unit", tostring(published().installMode))
            """.replace("NOTFOUND", self.NOT_FOUND),
            (self.NIX_BIN, self.NIX_BIN + "-service"),
            packaged=True,
        )

    def test_found_install_is_used_without_path_for_every_call(self) -> None:
        # Noctalia run as a systemd user service has no ~/.nix-profile/bin on
        # PATH: the found install is used for the start and for every command.
        self.run_service_case(
            self.DRIVE + r"""
            assert(published().installKind == "nix")
            assert(string.find(calls[1].command, "'/home/tester/.nix-profile/bin/wall-in-one' ctl status", 1, true),
                calls[1].command)
            complete(down)
            drive(function() return NOTFOUND end, 10)
            assert(count("'/home/tester/.nix-profile/bin/wall-in-one' --service-startup-prepare") >= 1,
                "installKind=nix but nothing is started; lifecycle=" .. published().lifecycle)
            """.replace("NOTFOUND", self.NOT_FOUND),
            (self.NIX_BIN, self.NIX_BIN + "-service"),
            packaged=True,
            seed='noctalia.commandExists = function(name) return name == "systemctl" and systemctlAvailable end\n',
        )

    def test_ctl_quit_advice_restarts_from_the_found_install(self) -> None:
        self.run_service_case(
            self.DRIVE + r"""
            fixtureStatus.install_kind = "nix"
            complete(healthy)
            assert(published().installMismatch == true and published().installMode == "direct")
            tick(15)
            expect("ctl status")
            complete(down)
            drive(function() return unit("inactive") end, 6)
            assert(count("'/usr/bin/wall-in-one' --service-startup-prepare") >= 1,
                "no restart from the found install after quit")
            assert(count("'/usr/bin/wall-in-one-service' --wait-for-config") >= 1)
            """,
            (self.SYSTEM_BIN, "/usr/bin/wall-in-one-service"),
            packaged=True,
            seed="systemctlAvailable = false\n",
        )

    def test_parse_unit_tolerates_fragment_path_variants(self) -> None:
        runtime = require_tool(self, "luau")
        checks = r"""
        local keepalive = require("./lib/keepalive.luau")
        local function p(text) return keepalive.parseUnit(text) end
        local old = p("LoadState=loaded\nActiveState=failed\nSubState=failed\nResult=exit-code\nExecMainStatus=1\n")
        assert(old.path == "" and keepalive.classify(old) == "down")
        local empty = p("LoadState=not-found\nActiveState=inactive\nFragmentPath=\n")
        assert(empty.path == "" and keepalive.classify(empty) == "not-installed")
        local spaced = p("LoadState=loaded\nActiveState=inactive\nFragmentPath=/home/a b/.config/systemd/user/wall-in-one.service\n")
        assert(spaced.path == "/home/a b/.config/systemd/user/wall-in-one.service", spaced.path)
        local pre = p("ExecStartPre={ path=wall-in-one ; argv[]=wall-in-one --service-startup-prepare ; code=exited ; status=78 }\nLoadState=loaded\nActiveState=failed\nFragmentPath=/u\n")
        assert(keepalive.classify(pre) == "config-error" and pre.path == "/u")
        """
        with tempfile.TemporaryDirectory(prefix="wio-parse-") as temporary:
            script = Path(temporary) / "case.luau"
            script.write_text("local noctalia = {}\n" + module_shim() + "\n" + textwrap.dedent(checks))
            result = subprocess.run([str(runtime), str(script)], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_preview_fixture_count_is_not_hard_coded_in_the_vm(self) -> None:
        # The VM asserted a fixture count that went stale; it now derives it.
        nix = (ROOT.parent / "tests" / "vm" / "companion-preview.nix").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"len\(order\)\s*==\s*\d+", nix), "a hard-coded fixture count")
        import companion_fixtures  # noqa: PLC0415

        # The VM derives its count from the fixture list, so name the set here:
        # dropping a fixture on purpose means changing this list too.
        self.assertEqual(
            sorted(companion_fixtures.FIXTURES),
            sorted([
                "two-outputs", "stale", "mirrored", "mixed", "your-pick", "battery", "skipped", "error",
                "starting", "restarting", "config-error", "updating",
            ]),
        )
        for text in ("13 fixture", "13 fixtures"):
            for doc in ("README.md", "tests/vm/README.md", "wall-in-one/tests/README.md"):
                self.assertNotIn(text, (ROOT.parent / doc).read_text(encoding="utf-8"), doc)
        for doc in ("README.md", "tests/vm/README.md", "wall-in-one/tests/README.md"):
            self.assertIn(f"{len(companion_fixtures.FIXTURES)} fixture", (ROOT.parent / doc).read_text(encoding="utf-8"), doc)

    def test_conflict_never_publishes_restarting(self) -> None:
        self.run_service_case(
            r"""
            local seen = {}
            watchers[STATE_KEY] = function(value) table.insert(seen, value.lifecycle) end
            complete(healthy)
            assert(published().lifecycle == "running" and published().installConflict == true)
            onIpc("refresh", nil)
            complete(down)
            assert(published().lifecycle == "conflict")
            for _, name in ipairs(seen) do
                assert(name ~= "restarting", "published lifecycle sequence: " .. table.concat(seen, ","))
            end
            """,
            (self.NIX_BIN, self.SYSTEM_BIN),
            packaged=True,
        )

    def test_a_dropped_launch_under_a_conflict_says_so(self) -> None:
        self.run_service_case(
            r"""
            complete(healthy)
            local sent = #calls
            onIpc("launch", nil)
            assert(#calls == sent)
            assert(published().error ~= "", "a dropped launch was silent")
            """,
            (self.NIX_BIN, self.SYSTEM_BIN),
            packaged=True,
        )

    def test_user_unset_falls_back_to_logname_for_the_per_user_profile(self) -> None:
        self.run_service_case(
            r"""
            assert(published().installKind == "nix", "installKind=" .. published().installKind)
            """,
            ("/etc/profiles/per-user/tester/bin/wall-in-one",),
            packaged=True,
            seed='env.USER = nil\nenv.LOGNAME = "tester"\n',
        )
        # A slash in the name is still refused.
        self.run_service_case(
            r"""
            assert(published().installKind == "unknown")
            """,
            ("/etc/profiles/per-user/../tester/bin/wall-in-one",),
            packaged=True,
            seed='env.USER = "../tester"\n',
        )

    def test_queued_status_keeps_progressing(self) -> None:
        # A job refused synchronously (a command under a conflict) must not
        # strand the status queued behind it.
        for conflict in (False, True):
            with self.subTest(conflict=conflict):
                self.run_service_case(
                    r"""
                    complete(healthy)
                    assert(published().lifecycle == "running")
                    onIpc("next", nil)
                    expect("ctl next")
                    onIpc("next", nil)
                    onIpc("refresh", nil)
                    if INJECT_CONFLICT then
                        installFiles["/usr/bin/wall-in-one"] = true
                        onConfigChanged()
                        assert(published().installConflict)
                    end
                    local before = #calls
                    answer("ctl next", ok)
                    if not INJECT_CONFLICT then
                        expect("ctl next")
                        answer("ctl next", ok)
                        expect("ctl status")
                        complete(healthy)
                    else
                        -- The rejected second Next must not leave the status
                        -- queued with nothing busy: it runs, during the conflict.
                        assert(#calls > before and ran("ctl status"), "status stayed queued behind a rejected action")
                        assert(busy == true, "the status was not started")
                        complete(healthy)
                        installFiles["/usr/bin/wall-in-one"] = nil
                        onConfigChanged()
                        for _ = 1, 5 do tick(61) end
                        onIpc("refresh", nil)
                        assert(not published().installConflict)
                    end
                    """,
                    (self.NIX_BIN,),
                    packaged=True,
                    seed=f"local INJECT_CONFLICT = {'true' if conflict else 'false'}\n",
                )

    def test_aborted_start_cannot_launch_the_previous_executable(self) -> None:
        for switch in (False, True):
            with self.subTest(switch=switch):
                self.run_service_case(
                    r"""
                    complete(down)
                    expect("wall-in-one-lock-probe")
                    complete(free)
                    expect("--service-startup-prepare")
                    if SWITCH_INSTALL then
                        installFiles["/usr/bin/wall-in-one"] = true
                        onConfigChanged()
                        assert(published().lifecycle == "conflict" and not published().launching)
                        configuredBinary = "/usr/bin/wall-in-one"
                        onConfigChanged()
                        assert(not install.conflict, "explicit override did not resolve detection")
                    end
                    answer("--service-startup-prepare", ok)
                    if ran("--check-config") then answer("--check-config", ok) end
                    local old = count("'/home/tester/.nix-profile/bin/wall-in-one-service' --wait-for-config")
                    if SWITCH_INSTALL then
                        assert(old == 0, "aborted callback launched the old Nix runtime after a system override")
                        assert(published().launching == false)
                    else
                        assert(old == 1, "control did not launch its selected runtime")
                    end
                    """,
                    (self.NIX_BIN, "/home/tester/.nix-profile/bin/wall-in-one-service", "/usr/bin/wall-in-one-service"),
                    packaged=True,
                    seed="systemctlAvailable = false\n" + f"local SWITCH_INSTALL = {'true' if switch else 'false'}\n",
                )

    def test_setting_executable_mid_start_drops_the_old_start(self) -> None:
        # No conflict at all: one Nix install, a direct start under way, and
        # the user sets Executable to another build.
        self.run_service_case(
            r"""
            complete(down)
            expect("wall-in-one-lock-probe")
            complete(free)
            expect("'/home/tester/.nix-profile/bin/wall-in-one' --service-startup-prepare")
            configuredBinary = "/opt/sys/wall-in-one"
            onConfigChanged()
            answer("--service-startup-prepare", ok)
            if ran("--check-config") and not calls[#calls].answered then answer("--check-config", ok) end
            assert(count("'/home/tester/.nix-profile/bin/wall-in-one-service' --wait-for-config") == 0,
                "the abandoned Nix start launched after Executable was set")
            assert(published().launching == false and published().lifecycle ~= "starting")
            """,
            (self.NIX_BIN, "/home/tester/.nix-profile/bin/wall-in-one-service",
             "/opt/sys/wall-in-one", "/opt/sys/wall-in-one-service"),
            packaged=True,
            seed="systemctlAvailable = false\n",
        )

    def test_changing_executable_between_two_paths_drops_the_old_start(self) -> None:
        # Both paths classify "unknown", so the install kind does not change.
        self.run_service_case(
            r"""
            complete(down)
            expect("wall-in-one-lock-probe")
            complete(free)
            expect("'/opt/a/wall-in-one' --service-startup-prepare")
            configuredBinary = "/opt/b/wall-in-one"
            onConfigChanged()
            answer("--service-startup-prepare", ok)
            if ran("--check-config") and not calls[#calls].answered then answer("--check-config", ok) end
            assert(count("'/opt/a/wall-in-one-service' --wait-for-config") == 0,
                "the start with the previous Executable launched after /opt/b was chosen")
            """,
            ("/opt/a/wall-in-one", "/opt/a/wall-in-one-service", "/opt/b/wall-in-one", "/opt/b/wall-in-one-service"),
            seed='configuredBinary = "/opt/a/wall-in-one"\nsystemctlAvailable = false\n',
        )

    def test_a_stale_lock_probe_does_not_start_after_an_abort(self) -> None:
        # The lock probe is a startup step too.
        self.run_service_case(
            r"""
            complete(down)
            expect("wall-in-one-lock-probe")
            installFiles["/usr/bin/wall-in-one"] = true
            onConfigChanged()
            assert(published().lifecycle == "conflict")
            installFiles["/usr/bin/wall-in-one"] = nil
            configuredBinary = "/usr/bin/wall-in-one"
            onConfigChanged()
            answer("wall-in-one-lock-probe", free)
            assert(count("--service-startup-prepare") == 0, "a stale lock probe began a start")
            """,
            (self.NIX_BIN, "/home/tester/.nix-profile/bin/wall-in-one-service"),
            packaged=True,
            seed="systemctlAvailable = false\n",
        )

    def test_missing_luau_fails_unless_opted_out(self) -> None:
        # A run that cannot find luau must not pass vacuously.
        missing = lambda _name: None  # noqa: E731
        saved = os.environ.pop(ALLOW_NO_LUAU, None)
        try:
            with self.assertRaises(self.failureException) as raised:
                require_tool(self, "luau", missing)
            self.assertIn("LUAU=", str(raised.exception))
            self.assertIn(ALLOW_NO_LUAU, str(raised.exception))
            os.environ[ALLOW_NO_LUAU] = "0"
            with self.assertRaises(self.failureException):
                require_tool(self, "luau", missing)
            os.environ[ALLOW_NO_LUAU] = "1"
            with self.assertRaises(unittest.SkipTest):
                require_tool(self, "luau", missing)
            self.assertEqual(require_tool(self, "luau", lambda _name: Path("/x/luau")), Path("/x/luau"))
        finally:
            os.environ.pop(ALLOW_NO_LUAU, None)
            if saved is not None:
                os.environ[ALLOW_NO_LUAU] = saved

    def test_luau_is_found_from_the_environment_or_path_only(self) -> None:
        self.assertNotIn("/nix/store", inspect.getsource(discover_tool))
        with tempfile.TemporaryDirectory(prefix="wio-tool-") as directory:
            tool = Path(directory) / "luau"
            tool.write_text("#!/bin/sh\n")
            tool.chmod(0o755)
            saved = os.environ.get("LUAU")
            os.environ["LUAU"] = str(tool)
            try:
                self.assertEqual(discover_tool("luau"), tool)
            finally:
                if saved is None:
                    os.environ.pop("LUAU", None)
                else:
                    os.environ["LUAU"] = saved

    def test_binary_path_override_skips_the_conflict_check(self) -> None:
        self.run_service_case(
            r"""
            assert(published().installConflict == false)
            assert(published().installKind == "unknown")
            expect("ctl status")
            complete(down)
            expect("wall-in-one-lock-probe")
            complete(free)
            expect("--service-startup-prepare")
            """,
            ("/home/tester/.nix-profile/bin/wall-in-one", "/usr/bin/wall-in-one"),
        )

    def test_startup_status_timeouts_keep_waiting_and_replay_once(self) -> None:
        for systemd in (False, True):
            for timeout in (
                '{timedOut=true, exitCode=-1}',
                '{timedOut=false, exitCode=75}',
                '{timedOut=false, exitCode=1, stderr="error: timed out after 5s"}',
                '{timedOut=false, exitCode=3}',
            ):
                with self.subTest(systemd=systemd, timeout=timeout):
                    self.run_service_case(r"""
                        complete(healthy)
                        if SYSTEMD then
                            configuredBinary = ""
                            systemctlAvailable = true
                        end
                        onIpc("next", nil)
                        complete(down)
                        if SYSTEMD then
                            complete(unit("failed", "exit-code"))
                        end
                        -- An action never jumps the backoff; it waits for it.
                        assert(published().restartAt == now + 5)
                        tick(5)
                        complete(free)
                        if SYSTEMD then
                            complete(ok)
                        else
                            complete(ok)
                            complete(ok)
                        end
                        expect("ctl status")
                        now += 2
                        complete(TIMEOUT_RESULT)
                        assert(published().launching, "first timeout cancelled startup")
                        assert(published().error == "")
                        update()
                        complete(healthy)
                        assert(published().running and not published().launching)
                        expect("ctl next")
                        complete(ok)
                        complete(healthy)
                        assert(count("ctl next") == 2, "Next is retried only after confirmed absence")
                        for _, message in ipairs(logs) do
                            assert(not message:find("launch_failed", 1, true))
                        end
                    """.replace("SYSTEMD", "true" if systemd else "false").replace("TIMEOUT_RESULT", timeout))

    def test_a_replay_older_than_a_minute_is_dropped(self) -> None:
        self.run_service_case(r"""
            complete(healthy)
            onIpc("next", nil)
            complete(down)
            -- The runtime is under an upgrade lock for two minutes.
            for _ = 1, 24 do
                tick(5)
                if ran("wall-in-one-lock-probe") then complete(guardHeld) end
                if ran("ctl status") then complete(down) end
            end
            assert(published().lifecycle == "updating")
            tick(5)
            complete(free)
            complete(ok)
            complete(ok)
            complete(healthy)
            assert(count("ctl next") == 1, "a two-minute-old Next must not fire")
        """)

    def test_preflight_failures_never_launch_and_back_off(self) -> None:
        self.run_service_case(r"""
            complete(down)
            complete(free)
            -- A preflight that must retry: no detached runtime, then backoff.
            complete({timedOut=false, exitCode=75, stderr="migration must retry"})
            assert(count("--wait-for-config") == 0)
            assert(not published().launching and published().lifecycle == "restarting")
            assert(published().lifecycleDetail == "migration must retry")
            assert(published().restartAt == now + 15, "second attempt waits 15 s")
            -- An invalid runtime document (EX_CONFIG) only on the slow cadence.
            tick(15)
            complete(free)
            complete(ok)
            complete({timedOut=false, exitCode=78, stderr="invalid runtime config"})
            assert(count("--wait-for-config") == 0, "invalid runtime config launched a detached service")
            assert(published().lifecycle == "config-error")
            assert(published().lifecycleDetail == "invalid runtime config")
            assert(published().restartAt == now + 300)
            local starts = count("--service-startup-prepare")
            for _ = 1, 59 do
                tick(5)
                if ran("ctl status") then complete(down) end
            end
            assert(count("--service-startup-prepare") == starts, "a config error retried early")
            tick(5)
            expect("wall-in-one-lock-probe")
            complete(free)
            expect("--service-startup-prepare")
            -- A runtime that never answers fails the startup deadline.
            complete(ok)
            complete(ok)
            now += 61
            complete({timedOut=false, exitCode=75})
            assert(not published().launching and published().lifecycle ~= "running")
            assert(published().restartAt > now)
        """)

    def test_unit_states_the_plugin_must_not_start(self) -> None:
        for reply, lifecycle in (
            ('{timedOut=false, exitCode=0, stdout="LoadState=masked\\nActiveState=inactive\\n"}', "disabled"),
            ('{timedOut=false, exitCode=0, stdout="LoadState=bad-setting\\n"}', "unit-unavailable"),
            ('{timedOut=true, exitCode=-1}', "unit-unavailable"),
        ):
            with self.subTest(lifecycle=lifecycle, reply=reply):
                self.run_service_case(r"""
                    configuredBinary = ""
                    systemctlAvailable = true
                    complete(down)
                    complete(REPLY)
                    assert(published().lifecycle == "LIFECYCLE", published().lifecycle)
                    assert(published().restartAt == 0, "never a start countdown")
                    for _ = 1, 70 do
                        tick(5)
                        if ran("ctl status") then complete(down) end
                        if ran("systemctl --user show") then complete(REPLY) end
                    end
                    assert(count("systemctl --user start") == 0 and count("--service-startup-prepare") == 0)
                    assert(count("wall-in-one-lock-probe") == 0)
                """.replace("REPLY", reply).replace("LIFECYCLE", lifecycle))

    def test_keepalive_backs_off_and_stays_inside_the_start_burst(self) -> None:
        self.run_service_case(r"""
            configuredBinary = ""
            systemctlAvailable = true
            complete(healthy)
            -- The runtime dies later; systemd has stopped trying.
            update()
            complete(down)
            complete(unit("failed", "exit-code"))
            assert(published().lifecycle == "restarting" and published().restartAt == now + 5)
            assert(intervals[#intervals] == 5000, "the service wakes when the restart is due")
            local startedAt = {}
            for _ = 1, 900 do
                tick(1)
                if ran("ctl status") and calls[#calls].timeout ~= 6000 then complete(down) end
                if ran("systemctl --user show") then complete(unit("failed", "exit-code")) end
                if ran("wall-in-one-lock-probe") then complete(free) end
                if ran("systemctl --user start") then
                    table.insert(startedAt, now)
                    complete({timedOut=false, exitCode=1, stderr="Job for wall-in-one.service failed"})
                    complete(unit("failed", "exit-code"))
                end
            end
            -- 5 s, then 15 s, 60 s, and every 5 minutes after that.
            assert(startedAt[2] - startedAt[1] == 15, tostring(startedAt[2] - startedAt[1]))
            assert(startedAt[3] - startedAt[2] == 60)
            assert(startedAt[4] - startedAt[3] == 300)
            for first = 1, #startedAt do
                local inWindow = 0
                for _, at in ipairs(startedAt) do
                    if at >= startedAt[first] and at < startedAt[first] + 60 then inWindow += 1 end
                end
                assert(inWindow <= 3, "more than three starts in 60 s")
            end
            -- Healthy for two minutes resets the backoff.
            tick(300)
            complete(free)
            complete(ok)
            complete(healthy)
            assert(published().lifecycle == "running")
            for _ = 1, 9 do
                tick(15)
                complete(healthy)
            end
            update()
            complete(down)
            complete(unit("failed", "exit-code"))
            assert(published().restartAt == now + 5, "the backoff did not reset after a healthy run")
        """)

    def test_keepalive_defers_to_systemd_and_its_failure_reasons(self) -> None:
        self.run_service_case(r"""
            configuredBinary = ""
            systemctlAvailable = true
            complete(healthy)
            -- systemd is restarting it itself: never add a start.
            update()
            complete(down)
            complete(unit("activating", "success", "SubState=auto-restart"))
            assert(published().lifecycle == "starting" and published().restartAt == 0)
            tick(2)
            expect("systemctl --user show")
            complete(unit("active"))
            -- The status poll queued behind the inspection runs first.
            if ran("ctl status") then complete(down) end
            tick(2)
            expect("systemctl --user show")
            -- start-limit-hit: reset-failed and start, only after 5 minutes.
            complete(unit("failed", "start-limit-hit"))
            assert(published().lifecycle == "start-limit" and published().restartAt == now + 300)
            for _ = 1, 59 do
                tick(5)
                if ran("ctl status") then complete(down) end
            end
            assert(count("systemctl --user start") == 0 and count("reset-failed") == 0)
            tick(5)
            complete(free)
            assert(calls[#calls].command == "systemctl --user reset-failed wall-in-one.service")
            complete(ok)
            assert(calls[#calls].command == "systemctl --user start wall-in-one.service")
            -- The preflight's EX_CONFIG (78) stops the unit; slow cadence only.
            complete({timedOut=false, exitCode=1, stderr="Job for wall-in-one.service failed"})
            complete(unit("failed", "exit-code",
                "ExecStartPre={ path=wall-in-one-service ; argv[]=wall-in-one-service --check-config ; code=exited ; status=78 }"))
            assert(published().lifecycle == "config-error" and published().restartAt == now + 300)
            assert(published().lifecycleDetail == "state.config_error")
            -- The runtime's own exit 78 is the same boundary.
            local main = unit("failed", "exit-code")
            main.stdout = string.gsub(main.stdout, "ExecMainStatus=0", "ExecMainStatus=78")
            cancelSchedule()
            inspect(false)
            complete(main)
            assert(published().lifecycle == "config-error" and published().restartAt == now + 300)
        """)

    def test_keepalive_never_starts_under_the_apps_upgrade_locks(self) -> None:
        self.run_service_case(r"""
            configuredBinary = ""
            systemctlAvailable = true
            complete(healthy)
            -- A user stopped the service and the app's upgrade is running.
            update()
            complete(down)
            complete(unit("inactive"))
            tick(5)
            expect("wall-in-one-lock-probe")
            complete(upgradeHeld)
            assert(published().lifecycle == "updating")
            assert(published().lifecycleDetail == "/home/tester/.local/state/wall-in-one/.deployed-upgrade-v1.json.mutation.lock")
            assert(published().restartAt == now + 5, "an upgrade is checked again shortly, without backoff")
            for _ = 1, 40 do
                tick(5)
                if ran("ctl status") then complete(down) end
                if ran("wall-in-one-lock-probe") then
                    complete(if now % 10 == 0 then upgradeHeld else guardHeld)
                end
            end
            assert(count("systemctl --user start") == 0, "started the service under an app lock")
            assert(published().lifecycle == "updating")
            -- The upgrade finished: start at once, as the first attempt.
            tick(5)
            if ran("ctl status") then complete(down) tick(0) end
            complete(free)
            expect("systemctl --user start wall-in-one.service")
            complete(ok)
            complete(healthy)
            assert(published().lifecycle == "running")
            -- A probe that cannot tell starts at most once per five minutes.
            update()
            complete(down)
            complete(unit("inactive"))
            -- One recent start: this outage waits 15 s, not 5.
            assert(published().restartAt == now + 15)
            tick(15)
            complete(unknown)
            assert(published().lifecycleDetail == "state.lock_unknown")
            assert(published().restartAt > now, "unknown lock state started again within 5 minutes")
            assert(count("systemctl --user start") == 1)
            assert(#logs >= 1)
        """)

    def test_open_app_raises_or_launches_once(self) -> None:
        self.run_service_case(r"""
            local quotedBinary = "'/tmp/wall in '\"'\"' one/wall-in-one'"
            complete(healthy)
            -- One path for both cases: `ctl open` raises a running app or
            -- launches it on that page.
            onIpc("open-app", nil)
            assert(calls[#calls].command == quotedBinary .. " ctl open 'media'")
            assert(calls[#calls].timeout == 15000)
            local total = #calls
            onIpc("open-app", { argument = "schedules" })
            onIpc("open-app", { argument = "playlists" })
            assert(#calls == total, "a second open while one is in flight")
            complete({ timedOut=false, exitCode=0, stdout="launch requested for media", stderr="" })
            assert(intervals[#intervals] == 1000)
            tick(3)
            if ran("ctl status") then complete(healthy) end
            assert(count("ctl open") == 1, "opened again while the launch settles")
            tick(6)
            assert(count("ctl open 'playlists'") == 1 and count("ctl open 'schedules'") == 0,
                "the last requested page is shown once")
            answer("ctl open 'playlists'", { timedOut=false, exitCode=0, stdout="opened playlists", stderr="" })
            answer("ctl status", healthy)
            -- A failure is reported without marking the runtime stopped.
            onIpc("open-app", { argument = "settings" })
            answer("ctl open 'settings'", { timedOut=false, exitCode=1, stdout="", stderr="the settings page is not available" })
            assert(published().running and published().error == "the settings page is not available")
        """)

    def test_a_failed_action_keeps_the_runtime_state(self) -> None:
        self.run_service_case(r"""
            complete(healthy)
            onIpc("playlist-use", { argument = "missing" })
            complete({ timedOut=false, exitCode=1, stdout="", stderr="no such playlist" })
            assert(published().running and published().error == "no such playlist")
            assert(#states[MENU_KEY].playlists == 2, "a failed action cleared the menu")
            update()
            complete(healthy)
            assert(published().error == "")
        """)

    def test_busy_status_keeps_last_good_menu_but_real_errors_do_not(self) -> None:
        for result in (
            '{timedOut=true, exitCode=-1}',
            '{timedOut=false, exitCode=75}',
            '{timedOut=false, exitCode=1, stderr="error: timed out after 5s"}',
        ):
            with self.subTest(result=result):
                self.run_service_case(r"""
                    complete(healthy)
                    update()
                    complete(TIMEOUT_RESULT)
                    assert(states[STATE_KEY].running and states[STATE_KEY].stale)
                    assert(#states[MENU_KEY].playlists == 2)
                    update()
                    complete(healthy)
                    assert(states[STATE_KEY].running and not states[STATE_KEY].stale)
                    update()
                    complete({timedOut=false, exitCode=1, stderr="invalid runtime status"})
                    assert(not states[STATE_KEY].running and #states[MENU_KEY].playlists == 0)
                    update()
                    complete(healthy)
                    update()
                    complete({timedOut=false, exitCode=3})
                    assert(not states[STATE_KEY].running and not states[STATE_KEY].stale)
                    assert(#states[MENU_KEY].playlists == 0)
                """.replace("TIMEOUT_RESULT", result))

    def test_a_timed_out_action_is_never_replayed_or_mistaken_for_status(self) -> None:
        self.run_service_case(r"""
            complete(healthy)
            onIpc("next", nil)
            complete({timedOut=false, exitCode=1, stderr="error: timed out after 5s"})
            assert(#calls == 2 and not states[STATE_KEY].stale)
            update()
            complete(healthy)
            assert(#calls == 3, "unknown-outcome action was replayed")
        """)

    def test_health_persistence_errors_back_off_without_clearing_runtime_state(self) -> None:
        for failure in (
            '{timedOut=false, exitCode=1, stderr="no matching authoring"}',
            '{timedOut=false, exitCode=75, stderr="migration must retry"}',
            '{timedOut=true, exitCode=-1}',
        ):
            with self.subTest(failure=failure):
                self.run_service_case(r"""
                    fixtureStatus.taboo_entries = {{durable=false, playlist_id="day", entry_id="one", observed_config_epoch=1}}
                    complete(healthy)
                    assert(calls[#calls].command:find("--sync-runtime-health", 1, true))
                    complete(FAILURE)
                    assert(states[STATE_KEY].running and not states[STATE_KEY].stale)
                    assert(#states[MENU_KEY].playlists == 2)
                    local count = #calls
                    for _ = 1, 3 do
                        now += 15
                        update()
                        complete(healthy)
                        count += 1
                        assert(#calls == count, "unchanged health failure retried too soon")
                    end
                    assert(#logs == 1, "same health warning was logged more than once")
                    now += 301
                    update()
                    complete(healthy)
                    assert(calls[#calls].command:find("--sync-runtime-health", 1, true))
                    complete(FAILURE)
                    assert(#logs == 1)
                    fixtureStatus.taboo_entries[1].observed_config_epoch = 2
                    update()
                    complete(healthy)
                    assert(calls[#calls].command:find("--sync-runtime-health", 1, true), "new generation was suppressed")
                    fixtureStatus.taboo_entries = {{durable=true}}
                    complete({timedOut=false, exitCode=0})
                    complete(healthy)
                    assert(states[STATE_KEY].running and #states[MENU_KEY].playlists == 2)
                """.replace("FAILURE", failure))

    def test_health_spawn_failure_and_order_independent_retry_key(self) -> None:
        self.run_service_case(r"""
            local originalRun = noctalia.runAsync
            noctalia.runAsync = function(command, callback, timeout)
                if command:find("--sync-runtime-health", 1, true) then return false end
                return originalRun(command, callback, timeout)
            end
            local a = {durable=false, playlist_id="day", entry_id="one", observed_config_epoch=1}
            local b = {durable=false, playlist_id="day", entry_id="two", observed_config_epoch=1}
            fixtureStatus.taboo_entries = {a, b}
            fixtureStatus.config_generation = "generation-one"
            fixtureStatus.runtime_instance = "instance-one"
            complete(healthy)
            assert(states[STATE_KEY].running and #states[MENU_KEY].playlists == 2)
            assert(#logs == 1 and not busy)
            noctalia.runAsync = originalRun
            fixtureStatus.taboo_entries = {b, a}
            now += 15
            update()
            complete(healthy)
            assert(#calls == 2, "report ordering restarted health backoff")
            for _, key in ipairs({"config_generation", "runtime_instance"}) do
                fixtureStatus[key] = "changed"
                update()
                complete(healthy)
                assert(calls[#calls].command:find("--sync-runtime-health", 1, true))
                complete({exitCode=75, stderr="retry later"})
                assert(states[STATE_KEY].running)
            end
        """)

    def test_publish_carries_display_mode_colors_display_and_skipped_count(self) -> None:
        self.run_service_case(r"""
            fixtureStatus.display_mode = "independent"
            fixtureStatus.theme_source = { configured = "eDP-1", effective = "eDP-2", fallback = true }
            fixtureStatus.taboo_entries = { { durable = true }, { durable = true } }
            fixtureStatus.taboo_entries_omitted = 3
            fixtureStatus.output_discovery_error = "no outputs"
            fixtureStatus.shuffle_source = "manual"
            fixtureStatus.open_pages = { "library:problems", 7, "" }
            complete(healthy)
            local state = states[STATE_KEY]
            assert(state.displayMode == "independent")
            assert(state.colorsDisplay == "eDP-2", "the effective colors display wins")
            assert(state.skippedCount == 5, "listed and omitted skipped wallpapers both count")
            assert(state.outputError == "no outputs" and state.shuffleSource == "manual")
            assert(#state.openPages == 1 and state.openPages[1] == "library:problems")
            -- No palette or color values are published, only which display.
            for key, value in pairs(state) do
                assert(not string.find(string.lower(key), "palette", 1, true), key)
                assert(type(value) ~= "string" or string.match(value, "^#%x%x%x%x%x%x") == nil, key)
            end

            fixtureStatus.display_mode = "mirrored"
            fixtureStatus.theme_source = { configured = "eDP-1", fallback = false }
            update()
            complete(healthy)
            assert(states[STATE_KEY].displayMode == "mirrored" and states[STATE_KEY].colorsDisplay == "eDP-1")

            -- An app without these fields publishes neutral values.
            fixtureStatus.display_mode = nil
            fixtureStatus.theme_source = nil
            fixtureStatus.taboo_entries = nil
            fixtureStatus.taboo_entries_omitted = nil
            fixtureStatus.open_pages = nil
            update()
            complete(healthy)
            state = states[STATE_KEY]
            assert(state.displayMode == "" and state.colorsDisplay == "" and state.skippedCount == 0)
            assert(#state.openPages == 0)
            update()
            complete({timedOut=false, exitCode=75})
            assert(states[STATE_KEY].stale and states[STATE_KEY].skippedCount == 0)
        """)

    def test_one_display_commands_use_ctl_on(self) -> None:
        self.run_service_case(r"""
            local quotedBinary = "'/tmp/wall in '\"'\"' one/wall-in-one'"
            complete(healthy)
            watchers[COMMAND_KEY]({ verb = "next", connector = "eDP-1", sequence = 1 })
            assert(calls[#calls].command == quotedBinary .. " ctl on 'eDP-1' next", calls[#calls].command)
            complete({timedOut=false, exitCode=0})
            complete(healthy)
            -- Connector and argument are quoted independently.
            watchers[COMMAND_KEY]({ verb = "playlist-use", argument = "Night's set", connector = "HDMI A'1", sequence = 2 })
            assert(calls[#calls].command == quotedBinary
                .. " ctl on 'HDMI A'\"'\"'1' playlist-use 'Night'\"'\"'s set'", calls[#calls].command)
            complete({timedOut=false, exitCode=0})
            complete(healthy)
            -- Verbs the app cannot target, and absurd connectors, are dropped.
            local count = #calls
            watchers[COMMAND_KEY]({ verb = "status", connector = "eDP-1", sequence = 3 })
            watchers[COMMAND_KEY]({ verb = "open-app", argument = "settings", connector = "eDP-1", sequence = 4 })
            watchers[COMMAND_KEY]({ verb = "launch", connector = "eDP-1", sequence = 5 })
            watchers[COMMAND_KEY]({ verb = "next", connector = string.rep("x", 300), sequence = 6 })
            assert(#calls == count, "an untargetable command was sent")
            assert(#logs == 4)
            -- An empty connector is the plain, all-display verb.
            watchers[COMMAND_KEY]({ verb = "random", connector = "", sequence = 7 })
            assert(calls[#calls].command == quotedBinary .. " ctl random")
            complete({timedOut=false, exitCode=0})
            complete(healthy)
            -- A command that finds nothing listening is replayed once on the
            -- same display after the keep-alive restarts the runtime.
            watchers[COMMAND_KEY]({ verb = "pause", connector = "eDP-2", sequence = 8 })
            assert(calls[#calls].command == quotedBinary .. " ctl on 'eDP-2' pause")
            complete(down)
            tick(5)
            complete(free)
            complete(ok)
            complete(ok)
            answer("ctl status", healthy)
            assert(calls[#calls].command == quotedBinary .. " ctl on 'eDP-2' pause", "replay lost its display")
        """)

    def test_display_entries_are_normalized_for_presentation(self) -> None:
        self.run_service_case(r"""
            noctalia.tr = function(key, subst)
                if key == "names.pair" then return subst.first .. " and " .. subst.second end
                if key == "names.more" then return subst.first .. " and " .. subst.count .. " more" end
                return key
            end
            fixtureStatus.display_mode = "independent"
            fixtureStatus.theme_source = { configured = "eDP-1", effective = "eDP-2" }
            fixtureStatus.displays = {
                {
                    connector = "eDP-1", connected = true, still = "/w/lily-pond-still.png",
                    playlist_id = "day", playlist = "Day set", route_source = "schedule",
                    manual_override = false, playback_state = "playing", cycle_enabled = true,
                },
                {
                    connector = "eDP-2", connected = true, still = "/w/rainy.png",
                    playlist_id = "night", playlist = "Night", route_source = "assignment",
                    manual_override = true, playback_state = "weird", paused = true,
                    entry_name = "Rainy window", thumbnail = "/t/rainy.png",
                    ["until"] = "07:00", next_change_in_s = 90.6, last_error = "boom", renderer_failed = true,
                },
                { connector = "HDMI-A-1", connected = false, still = "/w/away.png" },
            }
            complete(healthy)
            local menu = states[MENU_KEY]
            assert(#menu.displays == 2, "a disconnected display is not shown")
            assert(menu.displays[1].connector == "eDP-2", "the colors display comes first")
            local picked, scheduled = menu.displays[1], menu.displays[2]
            -- Release 2 fields win when present.
            assert(picked.name == "Rainy window" and picked.image == "/t/rainy.png")
            assert(picked.untilTime == "07:00" and picked.nextChangeIn == 90)
            assert(picked.route == "manual" and picked.manual and picked.playbackState == "paused")
            assert(picked.error == "boom" and picked.rendererFailed)
            -- Without them: the still's stem minus `-still`, the still, no times.
            assert(scheduled.name == "lily-pond" and scheduled.image == "/w/lily-pond-still.png")
            assert(scheduled.untilTime == "" and scheduled.nextChangeIn == nil and scheduled.route == "schedule")
            assert(states[STATE_KEY].showing == "Rainy window and lily-pond")

            -- A hash-named generated still is no name; an unknown route is
            -- not guessed to be the schedule.
            fixtureStatus.displays = {
                { connector = "eDP-1", still = "/w/video-0123456789abcdef01234567.png", playlist = "Day set", route_source = "later" },
            }
            update()
            complete(healthy)
            assert(states[MENU_KEY].displays[1].name == "" and states[MENU_KEY].displays[1].route == "")
            assert(states[STATE_KEY].showing == "Day set", "the bar falls back to the playlist name")

            fixtureStatus.displays = {
                { connector = "A", still = "/w/one.png" },
                { connector = "B", still = "/w/two.jpg" },
                { connector = "C", still = "/w/three.webp" },
                { connector = "D", still = "/w/one.png" },
            }
            update()
            complete(healthy)
            assert(states[STATE_KEY].showing == "one and 2 more", states[STATE_KEY].showing)

            -- A runtime that reports no displays still has one summary entry.
            fixtureStatus.displays = {}
            fixtureStatus.source = "manual"
            update()
            complete(healthy)
            local only = states[MENU_KEY].displays[1]
            assert(#states[MENU_KEY].displays == 1 and only.name == "morning" and only.route == "manual")
            fixtureStatus.source = "mixed"
            update()
            complete(healthy)
            assert(states[MENU_KEY].displays[1].route == "", "mixed is never reported as the schedule")
        """)

    def test_rendered_control_errors_and_battery_restrictions(self) -> None:
        runtime = require_tool(self, "luau")
        prefix = r"""
            local states = {
                wall_in_one_state = { running = false, error = "choose a library root" },
                wall_in_one_menu = { playlists = {}, displays = {}, schedules = {}, schedule = {} },
            }
            local watches, tree, tooltipText = {}, nil, ""
            local noctalia = {
                tr = function(key) return key end,
                getConfig = function(key)
                    if key == "color" then return "primary" end
                    if key == "stopped_color" then return "on_surface_variant" end
                    return nil
                end,
                state = {
                    get = function(key) return states[key] end,
                    set = function(key, value) states[key] = value end,
                    watch = function(key, callback) watches[key] = callback end,
                },
                setUpdateInterval = function(_value) end,
                fileExists = function(_path) return false end,
                outputs = function() return {} end,
            }
            local ui = setmetatable({}, { __index = function(_table, _key)
                return function(properties, children) return { props = properties, children = children } end
            end })
            local panel = {
                render = function(value) tree = value end,
                close = function() end,
                setWantsSecondTicks = function() end,
                openContextMenu = function() return true end,
            }
            local barWidget = setmetatable({
                setTooltip = function(value) tooltipText = value end,
            }, { __index = function() return function() end end })
            local function hasText(node, expected)
                if type(node) ~= "table" then return false end
                if type(node.props) == "table" and node.props.text == expected then return true end
                for _, child in ipairs(node.children or {}) do
                    if hasText(child, expected) then return true end
                end
                return false
            end
        """
        panel_checks = r"""
            assert(hasText(tree, "choose a library root"), "panel hid the actionable control failure")
            -- One card carries it, with its one action; no separate banner.
            assert(hasText(tree, "panel.life.error") and hasText(tree, "panel.open_app"))
            assert(not hasText(tree, "panel.transport.pause") and not hasText(tree, "panel.playlists.unavailable"))
            local current = {
                running = true, playlist = "Day", playbackState = "paused", source = "manual",
                animationsInhibited = true, animationInhibitionReason = "battery",
            }
            states.wall_in_one_state = current
            watches.wall_in_one_state(current)
            watches.wall_in_one_menu(states.wall_in_one_menu)
            assert(hasText(tree, "panel.banner.battery"))
            assert(current.playbackState == "paused", "power presentation changed manual playback")
            current.animationInhibitionReason = "power-unavailable"
            watches.wall_in_one_state(current)
            watches.wall_in_one_menu(states.wall_in_one_menu)
            assert(hasText(tree, "panel.banner.power_unknown"))
            current.animationsInhibited = false
            watches.wall_in_one_state(current)
            watches.wall_in_one_menu(states.wall_in_one_menu)
            assert(not hasText(tree, "panel.banner.power_unknown"))
            current.stale = true
            watches.wall_in_one_state(current)
            watches.wall_in_one_menu(states.wall_in_one_menu)
            assert(hasText(tree, "panel.summary.stale"))
            assert(hasText(tree, "panel.banner.stale"))
            current.running = false
            states.wall_in_one_state = current
            onOpen(nil)
            assert(states.wall_in_one_command.verb == "status", "unknown status must not start another runtime")
        """
        widget_checks = r"""
            assert(string.find(tooltipText, "choose a library root", 1, true))
            local current = {
                running = true, showing = "Day", playbackState = "paused", source = "manual",
                animationsInhibited = true, animationInhibitionReason = "battery",
            }
            watches.wall_in_one_state(current)
            assert(string.find(tooltipText, "panel.banner.battery", 1, true))
            assert(string.find(tooltipText, "widget.paused", 1, true))
            current.animationInhibitionReason = "power-unavailable"
            watches.wall_in_one_state(current)
            assert(string.find(tooltipText, "panel.banner.power_unknown", 1, true))
            current.stale = true
            watches.wall_in_one_state(current)
            assert(string.find(tooltipText, "state.status_unavailable", 1, true))
            assert(not string.find(tooltipText, "widget.playing", 1, true))
        """
        with tempfile.TemporaryDirectory(prefix="wall-in-one-render-") as temporary:
            for entry, checks in (("panel.luau", panel_checks), ("widget.luau", widget_checks)):
                harness = Path(temporary) / entry
                harness.write_text(
                    textwrap.dedent(prefix) + module_shim() + "\n" + read(entry) + textwrap.dedent(checks)
                )
                result = subprocess.run([str(runtime), str(harness)], capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


# The fixture matrix runs with this file, which is the entry point the app's
# companion-plugin-contract check invokes.
from test_panel_matrix import PanelFixtureMatrix  # noqa: E402,F401

if __name__ == "__main__":
    unittest.main(verbosity=2)
