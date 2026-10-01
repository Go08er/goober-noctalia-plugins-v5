"""Small offline contract test for the Wall-in-One 0.1 thin client."""

from __future__ import annotations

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


def discover_tool(name: str) -> Path | None:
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
    store = Path("/nix/store")
    if store.is_dir():
        candidates.extend(sorted(store.glob(f"*-luau-*/bin/{name}"), reverse=True))
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


class ThinClientContract(unittest.TestCase):
    def test_manifest_translations_and_entries(self) -> None:
        manifest_source = read("plugin.toml")
        manifest = tomllib.loads(manifest_source)
        self.assertEqual(manifest["id"], "goober/wall-in-one")
        self.assertEqual(manifest["name"], "Wall-in-One")
        self.assertEqual(manifest["version"], "0.2.0")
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
        self.assertEqual(manifest["dependencies"], ["wall-in-one"])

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
            "panel.banner.start",
            "panel.banner.try_again",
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
            "panel.transport.start",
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
        self.assertEqual(source.count("noctalia.runAsync("), 4)

        begin = source[
            source.index("local function beginLaunch") : source.index(
                "local function finish"
            )
        ]
        direct = source[
            source.index("launchDirect = function") : source.index(
                "local function beginLaunch"
            )
        ]
        # Without a user unit, the standalone Rust runtime is what should idle
        # all session. Its wait mode is quiet before the first app-written
        # configuration appears; the old Python service is not a fallback
        # because it cannot publish the required atomic inventory.
        runtime = source[
            source.index("local function runtimeBinary") : source.index(
                "launchDirect = function"
            )
        ]
        self.assertIn('"wall-in-one-service"', runtime)
        self.assertIn("noctalia.fileExists(sibling)", runtime)
        self.assertIn('noctalia.commandExists("wall-in-one-service")', runtime)

        self.assertIn("local runtime = runtimeBinary(command)", direct)
        self.assertIn('shellQuote(runtime) .. " --wait-for-config"', direct)
        self.assertIn('noctalia.tr("state.missing_runtime")', direct)
        self.assertNotIn('shellQuote(command) .. " --service"', direct)
        self.assertIn('--service-startup-prepare', direct)
        self.assertIn('--check-config', direct)
        self.assertIn('local SYSTEMD_START = "systemctl --user start wall-in-one.service"', source)
        self.assertIn('configuredOverride() == "" and noctalia.commandExists("systemctl")', begin)
        self.assertIn(
            "startupStep(SYSTEMD_START, STARTUP_PREPARE_TIMEOUT_MS, function()", begin
        )
        self.assertIn("launchDirect(command)", begin)

        invoke = source[
            source.index("invoke = function(job)") : source.index("pump = function()")
        ]
        for fragment in (
            'if job.verb == "open-app" then',
            'table.insert(parts, "open")',
            "noctalia.runAsync(table.concat(parts, \" \"))",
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
        self.assertIn("startupDeadline = os.time() + STARTUP_TIMEOUT_SECONDS", begin)
        self.assertIn("if os.time() >= startupDeadline then", source)
        self.assertIn("if #queue >= QUEUE_LIMIT then", source)
        self.assertIn(
            "noctalia.setUpdateInterval(if launching then STARTUP_POLL_MS else configuredIntervalMs())",
            source,
        )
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
            "launch",
            "status",
        ):
            self.assertIn(f'"{verb}"', panel)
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
        for page in ("browse", "playlists", "schedules", "displays"):
            self.assertIn(f'page = "{page}"', panel)
        for deep, fallback in (
            ('"library:problems"', '"browse"'),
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
        compiler = discover_tool("luau-compile")
        if compiler is None:
            self.skipTest("luau-compile is not discoverable")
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
                fileExists = function(path)
                    return path == configuredBinary or path == configuredRuntime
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
        runtime = discover_tool("luau")
        if runtime is None:
            self.skipTest("standalone luau runtime is not discoverable")
        prefix = self.service_prefix()
        checks = r"""
            local quotedBinary = "'/tmp/wall in '\"'\"' one/wall-in-one'"
            local quotedRuntime = "'/tmp/wall in '\"'\"' one/wall-in-one-service'"
            local function complete(index, result)
                assert(type(calls[index].callback) == "function", "call has no completion callback")
                calls[index].callback(result)
            end

            -- The plugin probes first and starts nothing when an existing
            -- service answers. Exit 3 is the only path that launches one.
            assert(#calls == 1 and calls[1].command == quotedBinary .. " ctl status")
            assert(calls[1].timeout == 55000)
            complete(1, { timedOut = false, exitCode = 3, stdout = "", stderr = "" })
            assert(#calls == 2 and calls[2].command == quotedBinary .. " --service-startup-prepare")
            complete(2, { timedOut = false, exitCode = 0, stdout = "", stderr = "" })
            assert(#calls == 3 and calls[3].command == quotedRuntime .. " --check-config")
            complete(3, { timedOut = false, exitCode = 0, stdout = "", stderr = "" })
            -- The remaining assertions concern the runtime client; discard
            -- the two verified preparation calls from its call history.
            table.remove(calls, 2)
            table.remove(calls, 2)
            assert(#calls == 3, "absent service did not launch and start readiness polling")
            assert(calls[2].command == quotedRuntime .. " --wait-for-config", calls[2].command)
            assert(calls[2].callback == nil and calls[2].timeout == nil)
            assert(calls[3].command == quotedBinary .. " ctl status", calls[3].command)
            assert(calls[3].timeout == 6000 and type(calls[3].callback) == "function")
            assert(startupDeadline == 160 and intervals[#intervals] == 250)

            complete(3, {
                timedOut = false,
                exitCode = 0,
                stdout = "RUNTIME_STATUS",
                stderr = "",
            })
            assert(states[STATE_KEY].running == true and states[STATE_KEY].launching == false)
            assert(states[STATE_KEY].playlist == "Day set" and states[STATE_KEY].entryId == "morning")
            assert(states[STATE_KEY].shuffle == true and states[STATE_KEY].cycleEnabled == true)
            assert(states[STATE_KEY].playbackState == "playing" and states[STATE_KEY].stopped == false)
            assert(states[STATE_KEY].cycleDefault == false and states[STATE_KEY].cycleSource == "manual")
            assert(intervals[#intervals] == 15000, "successful startup did not restore resting polling")

            -- That one status reply also publishes the complete menu. No
            -- authoring process or listing round trip exists in this test.
            local menu = states[MENU_KEY]
            assert(#menu.playlists == 2 and menu.playlists[1].name == "Day set")
            assert(menu.playlists[1].active == true and menu.playlists[1].entries == 4)
            assert(menu.playlists[1].id == "day" and menu.playlists[1].cover == "")
            assert(menu.schedule == nil and menu.schedules == nil, "the panel no longer reads rule inventory")
            assert(menu.displays[1].connector == "eDP-1" and menu.displays[1].playlist == "Day set")
            -- The bar shows the wallpaper: the still's name, not the playlist.
            assert(menu.displays[1].name == "morning" and states[STATE_KEY].showing == "morning")
            assert(#calls == 3, "status inventory unexpectedly triggered another control call")

            -- A session-only health record schedules one serialized durable
            -- hand-off. A durable record does not recursively reschedule it.
            fixtureStatus.taboo_entries = { { durable = false } }
            publishStatus("RUNTIME_STATUS")
            assert(calls[4].command == quotedBinary .. " --sync-runtime-health")
            assert(calls[4].timeout == 55000)
            fixtureStatus.taboo_entries = { { durable = true } }
            complete(4, { timedOut = false, exitCode = 0, stdout = "saved", stderr = "" })
            assert(calls[5].command == quotedBinary .. " ctl status")
            complete(5, { timedOut = false, exitCode = 0, stdout = "RUNTIME_STATUS", stderr = "" })
            assert(#calls == 5, "durable health recursively scheduled another sync")

            fixtureStatus.status_version = 99
            publishStatus("RUNTIME_STATUS")
            assert(states[STATE_KEY].running == false)
            assert(string.find(states[STATE_KEY].error, "invalid_status", 1, true) ~= nil)
            fixtureStatus.status_version = 2
            fixtureStatus.taboo_entries = {}
            publishStatus("RUNTIME_STATUS")

            fixtureStatus.power_source = "battery"
            fixtureStatus.power_available = true
            fixtureStatus.stop_animations_on_battery = true
            fixtureStatus.animations_inhibited = true
            fixtureStatus.animation_inhibition_reason = "battery"
            publishStatus("RUNTIME_STATUS")
            assert(states[STATE_KEY].powerSource == "battery" and states[STATE_KEY].powerAvailable)
            assert(states[STATE_KEY].stopAnimationsOnBattery and states[STATE_KEY].animationsInhibited)
            assert(states[STATE_KEY].animationInhibitionReason == "battery")
            assert(states[STATE_KEY].playbackState == "playing", "power state replaced manual playback")

            -- Arguments and a configured path containing spaces and quotes are
            -- independently shell-quoted; the graphical app is detached.
            onIpc("playlist-use", { argument = "Night's set" })
            assert(calls[6].command == quotedBinary .. " ctl playlist-use 'Night'\"'\"'s set'", calls[6].command)
            assert(calls[6].timeout == 55000 and type(calls[6].callback) == "function")
            complete(6, { timedOut = false, exitCode = 0, stdout = "playing Night's set", stderr = "" })
            assert(calls[7].command == quotedBinary .. " ctl status")

            -- Startup actions are replayed only after an accepted status-v2
            -- handshake. A newer schema is presentation-incompatible and
            -- must fail closed instead of sending the captured mutation.
            table.clear(queue)
            busy = false
            calls = {}
            fixtureStatus.status_version = 99
            beginLaunch({ verb = "next", argument = nil })
            complete(1, { timedOut = false, exitCode = 0, stdout = "", stderr = "" })
            complete(2, { timedOut = false, exitCode = 0, stdout = "", stderr = "" })
            table.remove(calls, 1)
            table.remove(calls, 1)
            assert(#calls == 2 and calls[2].command == quotedBinary .. " ctl status")
            complete(2, { timedOut = false, exitCode = 0, stdout = "RUNTIME_STATUS", stderr = "" })
            assert(#calls == 2, "incompatible status replayed a captured action")
            assert(states[STATE_KEY].running == false)
            fixtureStatus.status_version = 2

            -- Clear the post-change refresh chain before checking presentation.
            table.clear(queue)
            busy = false
            calls = {}
            onIpc("open-app", nil)
            assert(#calls == 1 and calls[1].command == quotedBinary)
            assert(calls[1].callback == nil and calls[1].timeout == nil)
            calls = {}
            onIpc("open-app", { argument = "schedules" })
            assert(#calls == 1 and calls[1].command == quotedBinary .. " ctl open 'schedules'")

            -- Only an explicitly absent unit permits the direct fallback.
            calls = {}
            table.clear(queue)
            busy = false
            clearLaunch()
            configuredBinary = ""
            systemctlAvailable = true
            onIpc("launch", nil)
            assert(#calls == 1 and calls[1].command == "systemctl --user show wall-in-one.service --property=LoadState --value")
            assert(calls[1].timeout == 3000 and type(calls[1].callback) == "function")
            complete(1, { timedOut = false, exitCode = 0, stdout = "not-found\n", stderr = "" })
            assert(calls[2].command == "'wall-in-one' --service-startup-prepare")
            complete(2, { timedOut = false, exitCode = 0, stdout = "", stderr = "" })
            assert(calls[3].command == "'wall-in-one-service' --check-config")
            complete(3, { timedOut = false, exitCode = 0, stdout = "", stderr = "" })
            assert(#calls == 5)
            assert(calls[4].command == "'wall-in-one-service' --wait-for-config" and calls[4].callback == nil)
            assert(calls[5].command == "'wall-in-one' ctl status" and calls[5].timeout == 6000)

            -- Loaded-unit failures (including a still-running systemd start)
            -- preserve the boundary instead of spawning a detached runtime.
            for _, failure in ipairs({
                { timedOut = false, exitCode = 1, stdout = "", stderr = "migration blocked" },
                { timedOut = false, exitCode = 75, stdout = "", stderr = "migration busy" },
                { timedOut = true, exitCode = 124, stdout = "", stderr = "" },
            }) do
                calls = {}
                table.clear(queue)
                busy = false
                clearLaunch()
                onIpc("launch", nil)
                complete(1, { timedOut = false, exitCode = 0, stdout = "loaded\n", stderr = "" })
                assert(calls[2].command == "systemctl --user start wall-in-one.service")
                assert(calls[2].timeout == 55000)
                complete(2, failure)
                assert(#calls == 2, "failed systemd preflight spawned a detached runtime")
                assert(states[STATE_KEY].running == false and states[STATE_KEY].error ~= "")
                assert(#states[MENU_KEY].playlists == 0, "failed startup retained stale inventory")
            end

            -- A masked unit or failed load-state query is not an absent unit.
            for _, result in ipairs({
                { timedOut = false, exitCode = 0, stdout = "masked\n", stderr = "" },
                { timedOut = false, exitCode = 1, stdout = "", stderr = "no user bus" },
            }) do
                calls = {}
                clearLaunch()
                onIpc("launch", nil)
                complete(1, result)
                assert(#calls == 1 and states[STATE_KEY].error ~= "")
            end

            -- Direct migrations fail closed too, and Open app remains usable.
            calls = {}
            configuredBinary = "/tmp/wall in ' one/wall-in-one"
            clearLaunch()
            onIpc("launch", nil)
            assert(calls[1].command == quotedBinary .. " --service-startup-prepare")
            complete(1, { timedOut = false, exitCode = 1, stdout = "", stderr = "choose a library root" })
            assert(#calls == 1 and states[STATE_KEY].error == "choose a library root")
            onIpc("open-app", nil)
            assert(#calls == 2 and calls[2].command == quotedBinary and calls[2].callback == nil)

            calls = {}
            clearLaunch()
            onIpc("launch", nil)
            onIpc("open-app", nil)
            assert(#calls == 2 and calls[2].command == quotedBinary,
                "opening configuration waited behind startup preparation")
            complete(1, { timedOut = false, exitCode = 0, stdout = "", stderr = "" })
            assert(calls[3].command == quotedRuntime .. " --check-config")
            complete(3, { timedOut = false, exitCode = 78, stdout = "", stderr = "invalid runtime config" })
            assert(#calls == 3 and states[STATE_KEY].error == "invalid runtime config",
                "invalid runtime config launched a detached service")
        """

        with tempfile.TemporaryDirectory(
            prefix="wall-in-one-thin-client-"
        ) as temporary:
            harness = Path(temporary) / "service_harness.luau"
            harness.write_text(
                textwrap.dedent(prefix)
                + "\n"
                + module_shim()
                + "\n"
                + read("service.luau")
                + "\n"
                + textwrap.dedent(checks),
                encoding="utf-8",
            )
            completed = subprocess.run(
                [str(runtime), str(harness)],
                cwd=ROOT,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=15,
                check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stdout)

    def run_service_case(self, checks: str) -> None:
        runtime = discover_tool("luau")
        if runtime is None:
            self.skipTest("standalone luau runtime is not discoverable")
        complete = r"""
            local function complete(result)
                assert(type(calls[#calls].callback) == "function")
                calls[#calls].callback(result)
            end
            local healthy = { timedOut=false, exitCode=0, stdout="RUNTIME_STATUS" }
        """
        with tempfile.TemporaryDirectory(prefix="wio-behavior-") as temporary:
            script = Path(temporary) / "case.luau"
            script.write_text(textwrap.dedent(self.service_prefix()) + module_shim() + "\n" + read("service.luau")
                + textwrap.dedent(complete) + textwrap.dedent(checks))
            result = subprocess.run([str(runtime), str(script)], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_startup_status_timeouts_preserve_readiness_and_replay_in_both_launch_paths(self) -> None:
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
                        SYSTEMD_SETUP
                        onIpc("next", nil)
                        complete({timedOut=false, exitCode=3})
                        if systemctlAvailable then
                            assert(calls[#calls].command:find("LoadState", 1, true))
                            complete({timedOut=false, exitCode=0, stdout="loaded"})
                            assert(calls[#calls].command == "systemctl --user start wall-in-one.service")
                            complete({timedOut=false, exitCode=0})
                        else
                            assert(calls[#calls].command:find("--service-startup-prepare", 1, true))
                            complete({timedOut=false, exitCode=0})
                            complete({timedOut=false, exitCode=0})
                        end
                        assert(calls[#calls].command:find("ctl status", 1, true))
                        assert(calls[#calls].timeout >= 6000)
                        now = 102
                        complete(TIMEOUT_RESULT)
                        assert(states[STATE_KEY].launching, "first timeout cancelled startup")
                        assert(states[STATE_KEY].error == "")
                        update()
                        complete(healthy)
                        assert(states[STATE_KEY].running and not states[STATE_KEY].launching)
                        assert(calls[#calls].command:find("ctl next", 1, true), "lost pending Next")
                        complete({timedOut=false, exitCode=0})
                        complete(healthy)
                        local nextCount = 0
                        for _, call in ipairs(calls) do
                            if call.command:find("ctl next", 1, true) then nextCount += 1 end
                        end
                        assert(nextCount == 2, "Next must be retried only after confirmed absence")
                        for _, message in ipairs(logs) do
                            assert(not message:find("launch_failed", 1, true))
                        end
                    """.replace("SYSTEMD_SETUP", 'configuredBinary=""; systemctlAvailable=true' if systemd else "")
                        .replace("TIMEOUT_RESULT", timeout))

    def test_startup_deadline_and_preflight_retry_still_fail_closed(self) -> None:
        self.run_service_case(r"""
            complete({timedOut=false, exitCode=3})
            local count = #calls
            complete({timedOut=false, exitCode=75, stderr="migration must retry"})
            assert(#calls == count and not states[STATE_KEY].launching)
            assert(states[STATE_KEY].error == "migration must retry")
            onIpc("launch", nil)
            complete({timedOut=false, exitCode=0})
            complete({timedOut=false, exitCode=0})
            now = 161
            complete({timedOut=false, exitCode=75})
            assert(not states[STATE_KEY].launching)
            assert(states[STATE_KEY].error == "state.launch_failed")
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
            -- same display after startup.
            watchers[COMMAND_KEY]({ verb = "pause", connector = "eDP-2", sequence = 8 })
            assert(calls[#calls].command == quotedBinary .. " ctl on 'eDP-2' pause")
            complete({timedOut=false, exitCode=3})
            complete({timedOut=false, exitCode=0})
            complete({timedOut=false, exitCode=0})
            complete(healthy)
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
        runtime = discover_tool("luau")
        if runtime is None:
            self.skipTest("standalone luau runtime is not discoverable")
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
            }
            local ui = setmetatable({}, { __index = function(_table, _key)
                return function(properties, children) return { props = properties, children = children } end
            end })
            local panel = { render = function(value) tree = value end, close = function() end }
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
