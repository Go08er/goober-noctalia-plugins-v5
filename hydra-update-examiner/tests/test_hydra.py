#!/usr/bin/env python3
"""HUE's service and its Hydra module on a stand-in host. Never asks Hydra."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
MODULE = (PLUGIN / "lib/hydra.luau").read_text(encoding="utf-8")
SERVICE = (PLUGIN / "service.luau").read_text(encoding="utf-8")
HOST = (PLUGIN / "tests/host.luau").read_text(encoding="utf-8")
EVALS = (PLUGIN / "tests/fixtures/evals.html").read_text(encoding="utf-8")


def texts() -> dict[str, str]:
    def walk(node: dict, prefix: str):
        for key, value in node.items():
            if isinstance(value, dict):
                yield from walk(value, f"{prefix}{key}.")
            else:
                yield prefix + key, value

    return dict(walk(json.loads((PLUGIN / "translations/en.json").read_text(encoding="utf-8")), ""))


def quoted(text: str) -> str:
    return "[==[\n" + text + "]==]"


class Hue(unittest.TestCase):
    def run_luau(self, *parts: str) -> str:
        luau = os.environ.get("LUAU") or shutil.which("luau")
        if luau is None:
            self.fail("the standalone luau runtime is not on PATH")
        table = "{" + ",".join(f"[{json.dumps(k)}]={quoted(v)}" for k, v in texts().items()) + "}"
        prelude = f"local EVALS = {quoted(EVALS)}\nlocal TEXTS = {table}\n{HOST}"
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "test.luau"
            script.write_text("\n".join((prelude, *parts)), encoding="utf-8")
            done = subprocess.run([luau, str(script)], text=True, capture_output=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def service(self, checks: str, before: str = "") -> str:
        """Run `checks` after the service has loaded; `before` sets the scene."""
        load = (
            f"local function load()\nlocal hydra = (function()\n{MODULE}\nend)()\n"
            f"local function require() return hydra end\n{SERVICE}\nend\n"
        )
        return self.run_luau(before, load, "load()", checks)

    def test_the_first_check(self) -> None:
        self.service("""
            equal(since(), "revision evals gate parts")
            local now = status()
            equal(now.state, "close")
            equal(now.text, "98%")
            equal(now.facts.pending, 247)
            equal(now.facts.total, 160739)
            equal(now.facts.progress, "99.8")
            equal(now.facts.evalStartedAt, 1797583670)
            equal(#now.facts.gateWaiting, 3)
            equal(now.facts.gateWaiting[1].job, "job205")
            equal(now.loading, false)
            equal(now.updated_at, "at 1797600000")
            for _, one in headers do
                assert(one:find("User-Agent: hydra-update-examiner/9.8.7 (+https://github.com/Go08er/goober-noctalia-plugins-v5)", 1, true))
            end
        """)

    def test_the_tooltip(self) -> None:
        output = self.service("print(status().tooltip)")
        self.assertEqual(output.strip(), """\
nixos-unstable: 98%
waiting for tested gate: Running

Hydra eval: nixos:unstable #1833040
Gate (tested): Running, build 357847233
Gate blockers: 0 failed, 3 pending / 207

Candidate progress: 99.8%
Pending jobs: 247 / 160739
Failed/aborted: 2833

Eval revision: efeb377579cc
Channel revision: 23bf3288d87f (known)""")

    def test_what_each_check_asks_for(self) -> None:
        self.service("""
            since()
            wait(40) update() equal(since(), "")                         -- known for less than a minute
            wait(30) update() equal(since(), "evals")
            wait(3600) update() equal(since(), "evals gate parts")       -- close to the end: often
            web.counts = { 60000, 100, 100000 }
            wait(3600) update() equal(since(), "evals")
            wait(3600) update() equal(since(), "evals gate")
            wait(5 * 3600) update() equal(since(), "revision evals gate parts")
            wait(60) onIpc("refresh") equal(since(), "revision evals gate parts")
            wait(10) onIpc("refresh") equal(since(), "")                 -- the click cooldown
            onIpc("force-refresh") equal(since(), "revision evals gate parts")
            web.id = 1833041
            wait(3600) update() equal(since(), "evals gate parts")
            equal(status().facts.evalId, 1833041)
        """)

    def test_a_published_update_rests(self) -> None:
        self.service("""
            web.gate.finished, web.gate.buildstatus, web.counts, web.parts = 1, 0, { 157906, 2833, 0 }, { ok = 207 }
            wait(3600) update()
            equal(status().facts.detail, "imminent") equal(status().text, "100%") equal(status().state, "close")
            since() web.revision["nixos-unstable"] = REVISION
            wait(61) update() equal(since(), "revision")                 -- passed: watch the channel
            equal(status().state, "launched") equal(status().text, "Launched")
            wait(240) update() equal(since(), "evals")
            wait(3600) update() equal(since(), "evals")
        """)

    def test_states(self) -> None:
        cases = {
            "web.parts = { ok = 200, failed = 1, waiting = 6 }": "stalled 85% blocked_constituents",
            "web.parts = { ok = 100, failed = 7, waiting = 100 }": "stalled 25% blocked_constituents",
            "web.gate.finished, web.gate.buildstatus, web.parts = 1, 1, { ok = 207 }": "stalled 85% blocked_status_failures",
            "web.gate.finished, web.gate.buildstatus, web.parts = 1, 4, {}": "stalled 85% blocked_status",
            "web.gate.finished, web.gate.buildstatus, web.parts = true, 0, { ok = 207 }": "close 99% close_draining",
            "web.gate = nil": "running 70% gate_unresolved",
            "web.gate = nil config.close_threshold = 60": "close 70% gate_unresolved",
            "web.parts = { ok = 100, waiting = 107 } web.counts = { 60000, 0, 40000 }": "running 52% waiting_gate",
            "web.counts = { 60000, 9000, 31000 } web.gate = nil": "running 39% gate_unresolved",
            "web.revision['nixos-unstable'] = REVISION": "launched Launched launched",
        }
        for before, want in cases.items():
            with self.subTest(before):
                self.service(
                    f"local now = status() equal(`{{now.state}} {{now.text}} {{now.facts.detail}}`, {json.dumps(want)})",
                    before,
                )

    def test_gate_statuses(self) -> None:
        names = {
            0: "succeeded", 1: "failed", 2: "dependency_failed", 3: "aborted", 4: "canceled", 5: "failed",
            6: "failed_with_output", 7: "timed_out", 9: "aborted", 10: "log_limit_exceeded", 11: "output_limit_exceeded",
        }
        for code, name in names.items():
            with self.subTest(code):
                self.service(f"equal(status().facts.gateStatus, '{name}')", f"web.gate.finished, web.gate.buildstatus = 1, {code}")
        self.service("equal(status().facts.gateStatus, 'queued')", "web.gate.starttime = nil")

    def test_a_finished_gate_is_looked_at_again_three_times(self) -> None:
        self.service("""
            since()
            local seen = {}
            for hour = 1, 30 do
                wait(3600) update()
                if since():find("gate") then table.insert(seen, hour) end
            end
            equal(table.concat(seen, " "), "2 6 14")
            web.gate.id += 1                                             -- Hydra restarted it
            wait(60) onIpc("refresh") equal(since(), "revision evals gate parts")
            web.down.gate, seen = true, {}
            for hour = 1, 30 do
                wait(3600) update()
                if since():find("gate") then table.insert(seen, hour) end
            end
            equal(table.concat(seen, " "), "2 6 14")                     -- failed looks count too
        """, "web.gate.finished, web.gate.buildstatus = 1, 1")

    def test_missing_parts_of_a_finished_gate(self) -> None:
        for reply in ("web.down.parts = true", "web.parts = {}", "web.parts = '<html>'"):
            with self.subTest(reply):
                self.service("""
                    equal(status().state, "stalled") equal(status().facts.gateTotal, nil)
                    since()
                    local seen = 0
                    for _ = 1, 8 do
                        wait(900) update()
                        if since():find("parts") then seen += 1 end
                    end
                    equal(seen, 2)
                    web.down.parts, web.parts = nil, { ok = 200, failed = 7 }
                    onIpc("force-refresh")
                    equal(status().facts.gateTotal, 207)
                """, "web.gate.finished, web.gate.buildstatus = 1, 1 " + reply)

    def test_failures_keep_the_last_answer(self) -> None:
        cases = {
            "web.down.revision = true": "Could not fetch a valid git revision from channels.nixos.org for nixos-unstable.",
            "web.revision['nixos-unstable'] = 'moved'": "Could not fetch a valid git revision from channels.nixos.org for nixos-unstable.",
            "web.down.evals = true": "Could not find the latest nixos:unstable evaluation.",
            "web.page = '<html>down for maintenance</html>'": "Could not find the latest nixos:unstable evaluation.",
            "web.counts[2] = '1e3'": "Found eval 1833040, but could not parse job counts.",
            "web.counts = { 0, 0, 0 }": "Found eval 1833040, but could not parse job counts.",
            "web.down.gate = true": "Could not refresh the tested gate for eval #1833040.",
            "web.gate = '<html>'": "Could not parse the tested gate for eval #1833040.",
            "web.gate = { id = 5, finished = 1 }": "Could not parse the tested gate for eval #1833040.",
            "web.down.parts = true": "Could not refresh blocker constituents for gate build 357847233.",
            "web.parts = '<html>'": "Could not parse blocker constituents for gate build 357847233.",
        }
        for reply, want in cases.items():
            with self.subTest(reply):
                self.service(f"""
                    local good = status().tooltip
                    {reply}
                    wait(600) onIpc("refresh")
                    equal(status().state, "stale") equal(status().updated_at, "")
                    equal(status().facts.pending, 247)
                    equal(status().tooltip, good .. "\\n\\nLast known status: 10 minute(s) old.\\nRefresh failed; showing the last successful result.\\n" .. {json.dumps(want)})
                    web.counts = {{ 157659, 2833, 247 }}
                """)
                self.service(f"""
                    equal(status().state, "error") equal(status().text, "ERR") equal(status().facts, nil)
                    equal(status().tooltip, "Hydra status unavailable.\\n" .. {json.dumps(want)})
                    equal(files["/data/state.json"], nil)
                """, reply)

    def test_what_was_known_survives_a_restart(self) -> None:
        self.service("""
            local first = status()
            wait(30) since() load()
            equal(since(), "")                                           -- known for less than a minute
            equal(status().text, first.text) assert(status().sequence > first.sequence)
            web.down.evals = true
            wait(7200) load()
            equal(status().state, "stale") equal(status().text, first.text)
            config.channel_preset = "nixos-unstable-small"
            web.revision["nixos-unstable-small"] = OLDER
            load() equal(status().state, "error")                        -- another channel's answer is no answer
            files["/data/state.json"] = "{ format = 1, entry = {"
            load() equal(status().state, "error")
        """)

    def test_channels(self) -> None:
        self.service("""
            local function pick(name, jobset, gate)
                config.channel_preset, config.custom_channel = "custom", ` {name} `
                web.revision[name] = OLDER
                onConfigChanged()
                equal(status().state, "close") equal(status().facts.channel, name)
                equal(status().url, `https://hydra.nixos.org/jobset/{jobset}/evals`) equal(status().facts.gate, gate)
            end
            pick("nixos-unstable-small", "nixos/unstable-small", "tested")
            pick("nixos-26.11", "nixos/release-26.11", "tested")
            pick("nixos-26.11-small", "nixos/release-26.11-small", "tested")
            pick("nixpkgs-unstable", "nixpkgs/unstable", "unstable")
            since()
            for _, name in { "nixos-26.11-large", "home-manager", "nixos-stabler", "../x" } do
                config.custom_channel = name
                onConfigChanged()
                equal(status().state, "error") assert(status().tooltip:find("Unsupported channel: " .. name, 1, true))
            end
            config.custom_channel = "  "
            onConfigChanged()
            assert(status().tooltip:find("Choose an exact channel", 1, true))
            equal(since(), "")
        """)

    def test_stable_channels(self) -> None:
        self.service("""
            equal(status().facts.channel, "nixos-26.05") equal(since(), "revision revision evals gate parts")
            wait(7 * 3600) update() equal(since(), "revision evals gate parts")
            web.revision["nixos-26.11"] = OLDER
            wait(18 * 3600) update()                                     -- the new release, a day later
            equal(status().facts.channel, "nixos-26.11") equal(since(), "revision evals gate parts")
            year, month = 2027, 5
            wait(3600) update() equal(since(), "evals gate parts")
            web.down.revision = true
            wait(24 * 3600) update() equal(status().facts.channel, "nixos-26.11") equal(status().state, "stale")
        """, "config.channel_preset = 'nixos-stable' web.revision['nixos-26.05'] = OLDER")
        self.service("""
            equal(status().facts.channel, "nixos-25.11-small") equal(since(), "revision evals gate parts")
        """, "month = 3 config.channel_preset = 'nixos-stable-small' web.revision['nixos-25.11-small'] = OLDER")
        self.service("""
            assert(status().tooltip:find("Could not resolve the current stable", 1, true)) equal(since(), "revision revision revision")
        """, "config.channel_preset = 'nixos-stable'")

    def test_failed_checks_wait_longer(self) -> None:
        self.service("""
            local function fail(kind)
                web.down.evals = true
                wait(3600)
                if kind == nil then update() else onIpc(kind) end
                return intervals[#intervals] / 60000
            end
            equal(intervals[1], 600000)
            equal(fail(), 20) equal(fail("refresh"), 20) equal(fail(), 40) equal(fail(), 60) equal(fail(), 60)
            web.down.evals = nil
            wait(3600) onIpc("refresh") equal(intervals[#intervals], 600000)
            fail() config.close_threshold = 80 onConfigChanged() equal(intervals[#intervals], 600000)
            config.refresh_interval_minutes = 1440
            onConfigChanged() equal(fail(), 1440)
        """, "config.refresh_interval_minutes = 10")

    def test_refresh_during_a_check(self) -> None:
        self.service("""
            local function start(run)
                since() wait(3600) held = {} run() equal(status().loading, true)
            end
            start(update)
            onIpc("refresh") onIpc("refresh") release()                  -- refused: inside the cooldown
            equal(since(), "evals gate parts") equal(status().loading, false)
            start(update)
            wait(31) onIpc("refresh") onIpc("refresh") release()
            equal(since(), "evals gate parts revision evals gate parts")
            start(function() onIpc("refresh") end)
            wait(31) onIpc("refresh") release()
            equal(since(), "revision evals gate parts")                  -- one refresh serves both
            start(function() onIpc("refresh") end)
            web.revision["nixos-unstable-small"] = OLDER
            config.channel_preset = "nixos-unstable-small"
            onConfigChanged() equal(status().text, "HYD")
            wait(31) onIpc("refresh") release()
            equal(status().facts.channel, "nixos-unstable-small")
            equal(since(), "revision evals gate parts revision evals gate parts")
        """)

    def test_opening_hydra(self) -> None:
        self.service("""
            onIpc("open") equal(launched[1], "xdg-open 'https://hydra.nixos.org/jobset/nixos/unstable/evals'")
        """)
        self.service("""
            onIpc("open") equal(#launched, 0) equal(errors[1], "Could not open the Hydra page.")
        """, "web.down.revision = true")

    def test_every_key_has_a_text(self) -> None:
        known = texts()
        keys = [f"errors.{k}" for k in re.findall(r'"([a-z]+_[a-z_]+)"(?=(?: else "[a-z_]+")?, \{)', MODULE)]
        keys += [f"errors.{k}" for k in re.findall(r'then "([a-z_]+)" else "[a-z_]+", \{', MODULE)]
        keys += [f"detail.{k}" for k in ("launched", "blocked_constituents", "blocked_status", "blocked_status_failures", "imminent", "close_draining", "waiting_gate", "gate_unresolved")]
        keys += [f"gate_status.{k}" for k in re.findall(r'\[\d+\] = "([a-z_]+)"', MODULE)] + ["gate_status.queued", "gate_status.running", "gate_status.not_used"]
        self.assertEqual(sorted(set(keys) - set(known)), [])
        for group in ("errors", "detail", "gate_status"):
            self.assertEqual(sorted(k for k in known if k.startswith(group + ".") and k not in keys), [])


if __name__ == "__main__":
    unittest.main()
