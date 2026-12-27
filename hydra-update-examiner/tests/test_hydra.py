#!/usr/bin/env python3
"""HUE on a stand-in host: service, panel and widget together. Never asks Hydra."""

from __future__ import annotations

import json
import os
import pty
import re
import select
import shutil
import signal
import subprocess
import tempfile
import time
import tomllib
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
HOST = (PLUGIN / "tests/host.luau").read_text(encoding="utf-8")
EVALS = (PLUGIN / "tests/fixtures/evals.html").read_text(encoding="utf-8")
SOURCES = {path.relative_to(PLUGIN).as_posix(): path.read_text(encoding="utf-8") for path in PLUGIN.glob("**/*.luau")}
MANIFEST = tomllib.loads((PLUGIN / "plugin.toml").read_text(encoding="utf-8"))
SERVICE = SOURCES[MANIFEST["service"][0]["entry"]]
CLEAN = next(one["default"] for one in MANIFEST["setting"] if one["key"] == "clean_command")


# Before each entry, and once for the tests themselves.
REQUIRE = "local modules = newModules()\nlocal function require(path) return modules[path] end\n"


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


class Terminal:
    """A terminal that runs `call`, and a person at its keys."""

    def __init__(self, call: list[str], env: dict[str, str]) -> None:
        self.shown = ""
        self.pid, self.screen = pty.fork()
        if self.pid == 0:
            os.chdir(env["HOME"])
            signal.signal(signal.SIGINT, signal.SIG_DFL)                 # as a terminal does; a job started with `&` ignores it
            os.execve(call[0], call, env)

    def until(self, text: str) -> str:
        """Wait until it shows `text`; what it showed since the last time."""
        end = time.monotonic() + 20
        while text not in self.shown:
            ready, _, _ = select.select([self.screen], [], [], max(0, end - time.monotonic()))
            try:
                new = os.read(self.screen, 65536) if ready else b""
            except OSError:
                new = b""
            if not new:
                raise AssertionError(f"never showed {text!r}, but {self.shown!r}")
            self.shown += new.decode(errors="replace").replace("\r", "")
        before, _, self.shown = self.shown.partition(text)
        return before + text

    def press(self, key: str) -> None:
        os.write(self.screen, key.encode())

    def ended(self) -> bool:
        end = time.monotonic() + 10
        while time.monotonic() < end:
            if os.waitpid(self.pid, os.WNOHANG)[0] != 0:
                self.pid = 0
                return True
            time.sleep(0.02)
        return False

    def marked(self) -> int:
        """How many of its processes have the word a second click looks for."""
        found = 0
        for line in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                if os.getsid(int(line.parent.name)) == self.pid:
                    found += b" hue-update " in line.read_bytes().replace(b"\0", b" ").strip()
            except OSError:
                pass
        return found

    def close(self) -> None:
        """Close the window."""
        if self.screen is not None:
            os.close(self.screen)
            self.screen = None
        if self.pid != 0 and not self.ended():
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
            raise AssertionError("still runs after its window was closed")


class Hue(unittest.TestCase):
    def run_luau(self, *parts: str) -> str:
        luau = os.environ.get("LUAU") or shutil.which("luau")
        if luau is None:
            self.fail("the standalone luau runtime is not on PATH")
        table = "{" + ",".join(f"[{json.dumps(k)}]={quoted(v)}" for k, v in texts().items()) + "}"
        modules = "\n".join(
            f'chunks["./{name}"] = function()\n{SOURCES[name]}\nend'
            for name in ("lib/hydra.luau", "lib/words.luau", "lib/bar.luau", "lib/jobs.luau")
        )
        prelude = (
            f"local EVALS, CLEAN = {quoted(EVALS)}, {json.dumps(CLEAN)}\nlocal TEXTS = {table}\n{HOST}\n"
            f"{modules}\n{REQUIRE}"
        )
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "test.luau"
            script.write_text("\n".join((prelude, *parts)), encoding="utf-8")
            done = subprocess.run([luau, str(script)], text=True, capture_output=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def service(self, checks: str, before: str = "") -> str:
        """Run `checks` after the service has loaded; `before` sets the scene."""
        return self.run_luau(before, f"local function load()\n{REQUIRE}{SERVICE}\nend\nload()", checks)

    def hue(self, checks: str, before: str = "", service: bool = True) -> str:
        """The same with a widget and an open panel, or those two alone."""
        shown = (
            f"local widget = entry(function()\n{REQUIRE}{SOURCES['widget.luau']}\nend)\n"
            f"local actions = entry(function()\n{REQUIRE}{SOURCES['panel.luau']}\nend)\n"
            "local function openPanel() panelOpen = true actions.onOpen() end\n"
            "local function closePanel() panelOpen = false actions.onClose() end\n"
            # Noctalia's two timers of a panel.
            "local function frame() if panelOpen and panelTicks then actions.onFrameTick('16') end end\n"
            "local function seconds(count)\n"
            "    for _ = 1, count do wait(1) if panelOpen and panelSeconds then actions.update() end end\n"
            "end\nopenPanel()\n"
        )
        return self.service(shown + checks, before) if service else self.run_luau(before, shown + checks)

    def test_the_service_is_named_after_the_version(self) -> None:
        # Noctalia starts the service of an update only if its path is a new one.
        self.assertEqual(MANIFEST["service"][0]["entry"], f"service-{MANIFEST['version']}.luau")
        self.assertEqual(MANIFEST["service"][0]["id"], "status")         # key bindings and lib/jobs.luau call it
        self.assertEqual([path.name for path in PLUGIN.glob("service*")], [f"service-{MANIFEST['version']}.luau"])

    def test_a_service_that_says_nothing(self) -> None:
        silent = '"HUE needs a restart | Turn it off and on under Plugins, or restart Noctalia. | "'
        for before in ("", "state.hue_status = { situation = 'current', time = '09:00' }", "state.hue_status = { hue = '9.8.6' }"):
            self.hue(f"""
                local function says(tree, text) return (reads(tree) .. " | "):sub(1, #text) == text end
                equal(state.hydra_command, "status")
                assert(says(panelTree, "Checking | ")) assert(barTooltip:find("^Checking\\n"))
                widget.onHover(true) assert(barTooltip:find("^Checking\\n"))      -- it could still come
                seconds(3) assert(says(panelTree, "Checking | "))
                noctalia.state.set("hue_status", {{ hue = "9.8.6", situation = "current" }})
                seconds(1) assert(says(panelTree, {silent})) equal(panelSeconds, false)
                equal(barTooltip, "HUE needs a restart\\nTurn it off and on under Plugins, or restart Noctalia.")
                equal(find(panelTree, "Update").props.enabled, nil)              -- the three jobs don't need the service
                noctalia.state.set("hue_status", {{ hue = "9.8.7", situation = "checking", blocking = {{ failed = 0, names = {{}} }}, others = {{ failed = 0, names = {{}} }} }})
                assert(says(panelTree, "Checking | ")) assert(barTooltip:find("^Checking\\n"))
                seconds(60) assert(says(panelTree, "Checking | "))              -- it spoke, so the check just takes long
                openPanel() equal(panelSeconds, true)
            """, before, service=False)
        # The tooltip finds out without the panel, and a closed panel does nothing.
        self.hue("""
            closePanel()
            local drawn = panelTree
            seconds(4) equal(panelTree, drawn) equal(state.hue_status, nil)
            widget.onHover(true) assert(barTooltip:find("^HUE needs a restart\\n"))
        """, service=False)

    def test_a_service_that_stops_answering(self) -> None:
        self.hue("""
            equal(panelSeconds, false) seconds(60) assert(reads(panelTree):find("^3 blockers to go"))
            table.clear(watchers.hydra_command)
            openPanel() seconds(3) assert(reads(panelTree):find("^3 blockers to go"))
            seconds(1) assert(reads(panelTree):find("^HUE needs a restart")) assert(barTooltip:find("^HUE needs a restart"))
        """)

    def test_the_first_check(self) -> None:
        self.service("""
            equal(since(), "revision evals gate parts")
            local now = status()
            equal(now.situation, "waiting") equal(now.ready, false) equal(now.close, true)
            equal(now.loading, false) equal(now.offline, false)
            equal(now.time, "13:20") equal(now.day, nil) equal(now.version, "27.05.20261216.23bf328")
            for _, one in headers do
                assert(one:find("User-Agent: hydra-update-examiner/9.8.7 (+https://github.com/Go08er/goober-noctalia-plugins-v5)", 1, true))
            end
        """)

    def test_counting(self) -> None:
        # Of the 160,739 builds 207 are blockers and one is the job that waits for them.
        self.service("""
            local function counts(part) return `{part.done} {part.left} {part.failed} {part.total}` end
            equal(counts(status().blocking), "204 3 0 207")
            equal(counts(status().others), "160288 243 0 160531")        -- 247 minus the 3 and the job itself
            web.parts = { ok = 190, failed = 2, waiting = 15 }
            onIpc("force-refresh")
            equal(counts(status().blocking), "190 15 2 207")
            equal(counts(status().others), "160300 231 0 160531")
            web.gate.finished, web.gate.buildstatus, web.parts = 1, 0, { ok = 207 }
            onIpc("force-refresh")
            equal(counts(status().blocking), "207 0 0 207")
            equal(counts(status().others), "160284 247 0 160531")
            web.gate = nil                                               -- no such job yet: blockers unknown
            onIpc("force-refresh")
            equal(counts(status().blocking), "nil nil 0 nil")
            equal(counts(status().others), "nil 247 0 nil")
        """)

    def test_every_situation(self) -> None:
        passed = "web.gate.finished, web.gate.buildstatus, web.parts = 1, 0, { ok = 207 } "
        published = "web.revision['nixos-unstable'] = REVISION web.counts = { 157906, 2833, 0 } "
        updated = "files[INSTALLED] = '27.05.20261218.efeb377' "
        cases = {
            # what Hydra says: title, line under it, blocking, non-blocking, bar
            published + updated: (
                "Up to date", "Nothing newer is being built.", "all passed | <check>", "all finished | <check>", ""),
            "web.parts = { ok = 2, waiting = 205 } web.counts = { 412, 0, 160327 }": (
                "Up to date", "The next version has just begun.", "2 of 207 | 205 left", "160,121 left", "205"),
            "web.parts = { ok = 150, waiting = 57 }": (
                "Up to date", "The next version is being built.", "150 of 207 | 57 left", "189 left", "57"),
            "": (
                "3 blockers to go", "iso_graphical, chromium and firefox-esr-unwrapped",
                "204 of 207 | 3 left", "243 left", "3"),
            "web.parts = { ok = 206, waiting = 1 }": (
                "1 blocker to go", "firefox-esr-unwrapped", "206 of 207 | 1 left", "245 left", "1"),
            passed + "web.counts = { 151680, 2833, 6226 }": (
                "Blockers passed", "The update comes when the rest has finished.",
                "207 of 207 | <check>", "6,226 left", "6.2k"),
            passed + "web.counts = { 157906, 2833, 0 }": (
                "Blockers passed", "The update should come soon.", "207 of 207 | <check>", "all finished | <check>", ""),
            published: (
                "Update ready", "The channel has moved to a new version.",
                "all passed | <check>", "all finished | <check>", "<download>"),
            "web.parts = { ok = 206, failed = 1 }": (
                "A blocker failed", "firefox-esr-unwrapped must be fixed first.",
                "206 of 207 | 1 failed", "246 left", "<alert-circle>"),
            "web.parts = { ok = 204, failed = 3 }": (
                "3 blockers failed", "iso_graphical, chromium and 1 more must be fixed first.",
                "204 of 207 | 3 failed", "246 left", "<alert-circle>"),
            "web.gate.finished, web.gate.buildstatus, web.down.parts = 1, 1, true": (
                "A blocker failed", "Hydra doesn't say which one.", "not known yet", "247 left", "<alert-circle>"),
            "web.gate = nil": (
                "Up to date", "The next version is being built.", "not known yet", "247 left", ""),
            "files[INSTALLED] = nil web.parts = { ok = 150, waiting = 57 }": (
                "Version unknown", "The next version is being built.",
                "150 of 207 | 57 left", "189 left", "57"),
            "web.down.revision = true": (
                "Can't reach Hydra", "HUE will try again by itself.", "not known yet", "not known yet", "<cloud-off>"),
            "config.channel_preset, config.custom_channel = 'custom', 'nixos-large'": (
                "No such channel", "Choose one in the settings.", "not known yet", "not known yet", "<alert-circle>"),
        }
        for before, (title, more, blocking, others, bar) in cases.items():
            with self.subTest(title, more=more):
                want = f"{title} | {more} | Blocking | {blocking} | Non-blocking | {others}"
                self.hue(f"equal(reads(panelTree), {json.dumps(want, ensure_ascii=False)}) equal(reads(barTree), {json.dumps(bar)})", before)
        self.hue("""
            web.down.evals = true
            wait(3600) actions.onRefresh()
            equal(reads(panelTree), "Can't reach Hydra | This is how it was at 13:20. | Blocking | 204 of 207 | 3 left | Non-blocking | 243 left")
            equal(reads(barTree), "<cloud-off>")
            equal(find(barTree, "done").props.fill, "on_surface/0.5")
            wait(24 * 3600) actions.onRefresh()
            assert(reads(panelTree):find("This is how it was on Dec 18 at 13:20.", 1, true))
            web.down.evals = nil
            wait(60) actions.onRefresh()
            assert(reads(panelTree):find("3 blockers to go", 1, true))
        """)
        self.hue("""
            held = {} openPanel()
            assert(reads(panelTree):find("Checking | Asking Hydra for the first time.", 1, true))
        """, "held = {}")

    def test_tooltips(self) -> None:
        self.assertEqual(self.hue("print(barTooltip)").strip(), """\
3 blockers to go
iso_graphical, chromium and firefox-esr-unwrapped
Blocking: 204 of 207 passed
Non-blocking: 160,288 of 160,531 finished

Channel: nixos-unstable
Installed: 27.05.20261216.23bf328
Checked at 13:20.""")
        self.assertEqual(self.hue("print(barTooltip)", "web.gate = nil files[INSTALLED] = nil").strip(), """\
Version unknown
The next version is being built.
Blocking: not known yet
Non-blocking: 247 left

Channel: nixos-unstable
Installed: not known yet
Checked at 13:20.""")
        self.hue("""equal(find(panelTree, "refresh").props.tooltip, "Check again. Checked at 13:20.")""")

    def test_names(self) -> None:
        self.hue("""
            onIpc("force-refresh")
            assert(reads(panelTree):find("4 blockers to go | installer.simpleUefiSystemdBoot, plasma6 ×2 and 1 more", 1, true))
        """, """
            web.parts = { ok = 203, waiting = 4 }
            web.jobs = {
                [204] = "nixos.tests.installer.simpleUefiSystemdBoot.x86_64-linux", [205] = "nixos.tests.plasma6.x86_64-linux",
                [206] = "nixos.tests.nixos-rebuild-target-host.x86_64-linux", [207] = "nixos.tests.plasma6.aarch64-linux",
            }
        """)

    def test_the_channel_against_the_installed_version(self) -> None:
        self.run_luau("""
            local NEW, OLD, OTHER = REVISION, OLDER, string.rep("a", 40)
            local function ready(channel, version)
                local entry = { channelRevision = channel, evaluation = { began = { [NEW] = 1797583670, [OLD] = 1797461959 } } }
                return modules["./lib/hydra.luau"].updateReady(entry, version)
            end
            equal(ready(NEW, "27.05.20261216.23bf328"), true)
            equal(ready(NEW, "27.05.20261218.efeb377"), false)
            equal(ready(OLD, "27.05.20261218.efeb377"), false)          -- installed is ahead of the channel
            equal(ready(OLD, "27.05.20261220.1234567"), false)          -- not from this channel, but newer
            equal(ready(NEW, "27.05.20261217.1234567"), true)           -- the channel's is from the next morning
            equal(ready(NEW, "27.05.20261210.1234567"), true)
            equal(ready(OTHER, "27.05.20261216.23bf328"), false)        -- the channel is behind all that Hydra lists
            equal(ready(OTHER, "27.05.20261210.1234567"), true)
            equal(ready(NEW, "27.05.1234567"), true)
            equal(ready(NEW, "27.05.20261216.dirty"), nil)
            equal(ready(NEW, "27.05pre-git"), nil)
            equal(ready(NEW, ""), nil)
        """)
        # Today's saved state has no `began`, and an update shows as soon as it is there.
        self.hue("""
            files["/data/state.json"] = files["/data/state.json"]:gsub('%["began"%]=%b{},?', "")
            wait(30) load() equal(status().situation, "waiting")
            web.revision["nixos-unstable"] = REVISION wait(7 * 3600) load()
            equal(status().situation, "ready")
            files[INSTALLED] = "27.05.20261218.efeb377"
            openPanel()                                                  -- without another check
            assert(reads(panelTree):find("Up to date", 1, true))
        """)

    def test_the_update_button(self) -> None:
        self.hue("""
            for _, node in nodes(panelTree) do
                assert(node.props.onClick == nil or type(actions[node.props.onClick]) == "function")
            end
            local update = find(panelTree, "Update")
            equal(update.props.variant, "ghost") assert(update.props.opacity < 1) equal(update.props.enabled, nil)
            equal(update.props.tooltip, "Nothing new from NixOS yet.\\nRuns: echo 'new'")
            web.revision["nixos-unstable"] = REVISION wait(60) actions.onRefresh()
            update = find(panelTree, "Update")
            equal(update.props.variant, "primary") equal(update.props.opacity, 1)
            equal(update.props.tooltip, "Installs the new version\\nRuns: echo 'new'")
            files[INSTALLED] = nil openPanel()
            equal(find(panelTree, "Update").props.tooltip, "Can't tell if there's a new NixOS version.\\nRuns: echo 'new'")
            config.update_command = "  " openPanel()
            equal(find(panelTree, "Update").props.tooltip, "No command set yet. A click opens the settings.")
            actions.onUpdate()
            equal(settingsOpened, 1) equal(#terminals, 0) equal(panelOpen, false)
        """)

    def test_what_clean_says(self) -> None:
        self.hue("""
            local function clean(versions, command)
                links = { "system", "default", "system-1-link-old" }
                for i = 1, versions do table.insert(links, `system-{i + 98}-link`) end
                config.clean_command = command or CLEAN
                openPanel()
                return (find(panelTree, "Clean").props.tooltip:match("^[^\\n]+"))
            end
            equal(clean(7), "Removes 2 old versions, keeps 5")
            equal(clean(6), "Removes 1 old version, keeps 5")
            equal(clean(5), "Removes unused files. All 5 versions stay.")
            equal(clean(7, "nh clean all"), "Frees disk space")
            equal(clean(7, "nix-env --delete-generations +3"), "Frees disk space")
            equal(clean(0), "Frees disk space")
            equal(find(panelTree, "Clean").props.tooltip, "Frees disk space\\nRuns: " .. CLEAN)
        """)

    def test_no_second_start(self) -> None:
        self.hue("""
            for name, click in { update = actions.onUpdate, clean = actions.onClean, optimize = actions.onOptimize } do
                table.clear(terminals) table.clear(notices)
                panelOpen = true
                click() equal(#terminals, 1) equal(panelOpen, false)
                click() equal(#terminals, 1)                             -- its terminal is still opening
                processes = { `sh -c read hue-{name} some command` }
                wait(10) click() equal(#terminals, 1) equal(notices[1], "It is already open in a terminal.")
                wait(9000) click() equal(#terminals, 1)
                processes = { "vim hue-updates", `cat x-hue-{name}` }
                wait(10) click() equal(#terminals, 2)
            end
            hasTerminal = false
            wait(10) actions.onClean() equal(errors[1], "No terminal found. Set TERMINAL to the name of yours.")
        """)

    def terminal(self, command: str, folder: str, shell: str = "", own: bool = True, path: str | None = None) -> Terminal:
        """The terminal that Update opens for this command, with a made-up home."""
        script = self.hue(
            "actions.onUpdate() print(terminals[1])",
            f"config.update_command, config.use_my_shell = {json.dumps(command)}, {str(own).lower()}",
        )
        # Its own `noctalia`, so that no running one hears of this.
        stub = Path(folder) / "noctalia"
        stub.write_text(f"#!{shutil.which('sh')}\necho \"$@\" >> {folder}/told\n", encoding="utf-8")
        stub.chmod(0o755)
        env = {"PATH": f"{folder}:{path or os.environ['PATH']}", "HOME": folder, "SHELL": shell, "TERM": "xterm-256color"}
        terminal = Terminal([shutil.which("sh"), "-c", script.rstrip("\n")], env)
        self.addCleanup(terminal.close)
        terminal.until(f"\n  {command}\n\nPress Enter to run this, or close the window.")
        return terminal

    def test_the_terminal(self) -> None:
        close = "Press Enter to close."
        done, stopped = f"\nDone. {close}", "\nStopped with exit code "
        missing = f"""\nA command wasn't found. Check "Update command" in HUE's settings. {close}"""
        posix = "echo overview\nalias upg='echo aliased'\nupf() { echo \"<$1>\"; return 3; }\n"
        rc = {
            ".bashrc": posix,
            ".zshrc": posix,
            ".config/fish/config.fish": "echo overview\nalias upg 'echo aliased'\nfunction upf; echo \"<$argv[1]>\"; return 3; end\n",
        }
        # A command, then what the person sees and types.
        always = {
            """printf '%s\\n' "it's 42" && echo '%d' > ran""": ["it's 42", done],
            "true && false": [f"{stopped}1. {close}"],
            "sh -c 'exit 7'": [f"{stopped}7. {close}"],
            "no-such-command-of-hue": [missing],
            # As sudo asks for a password.
            """sh -c 'printf "Password: "; read -r word < /dev/tty; echo "got $word"'""": ["Password: ", ("secret\r", "got secret\n"), done],
            # Ctrl+Z does nothing.
            "echo begun; sleep 1; echo slept": ["begun", ("\x1a", "slept\n"), done],
        }
        interrupted = {"echo begun && sleep 60": ["begun", ("\x03", stopped), close]}
        # `sh` ends with its command then, and the window closes.
        closes = {"echo begun && sleep 60": ["begun", ("\x03", None)]}
        aliases = {
            "upg": ["overview", "aliased\n", done],
            "upg && upf 'a  b' && echo not this": ["overview", "aliased\n", "<a  b>\n", f"{stopped}3. {close}"],
        }
        # A command with such a shell of its own, as HUE 0.5.0 needed.
        nested = {
            "bash -ic 'upg'": ["aliased\n", done],
            "bash -ic 'upf x'": ["<x>\n", f"{stopped}3. {close}"],
            "bash -ic 'echo begun; sleep 60'": ["begun", ("\x03", stopped), close],
        }
        cases = {
            "bash": always | interrupted | aliases | nested,
            "zsh": always | interrupted | aliases | nested,
            "fish": always | interrupted | aliases | nested,
            "nu": always | interrupted | aliases,                                      # one we don't know: bash runs it
            "gone": always | interrupted | aliases,                      # isn't there: the same
            "no bash": always | closes | {"upg": [missing]},
            "switched off": always | closes | nested | {"upg": [missing]},
        }
        for name, commands in cases.items():
            shell = shutil.which(name if name in ("zsh", "fish") else "bash")
            if shell is None:
                continue
            for command, steps in commands.items():
                with self.subTest(name, command=command), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                    for file, lines in rc.items():
                        (Path(folder) / file).parent.mkdir(parents=True, exist_ok=True)
                        (Path(folder) / file).write_text(lines, encoding="utf-8")
                    path = None
                    if name in ("nu", "gone", "no bash"):
                        shell = f"{folder}/bin/{name}"
                        (Path(folder) / "bin").mkdir()
                    if name == "nu":
                        Path(shell).symlink_to(shutil.which("false"))
                    elif name == "no bash":
                        path = f"{folder}/bin"
                        for program in ("sh", "sleep", "stty"):
                            (Path(path) / program).symlink_to(shutil.which(program))
                    terminal = self.terminal(command, folder, shell, name != "switched off", path)
                    self.assertEqual(terminal.marked(), 1)               # it waits for Enter
                    terminal.press("\r")
                    for step in steps:
                        if isinstance(step, tuple):
                            time.sleep(0.3)
                            self.assertEqual(terminal.marked(), 1)       # it runs
                            terminal.press(step[0])
                            step = step[1]
                        if step is None:
                            self.assertTrue(terminal.ended())
                            break
                        before = terminal.until(step)
                        if name in ("no bash", "switched off") and command == "upg":
                            self.assertNotIn("overview", before)
                    if terminal.pid == 0:
                        terminal.close()
                        continue
                    self.assertEqual(terminal.marked(), 0)               # it has run
                    self.assertEqual(os.waitpid(terminal.pid, os.WNOHANG)[0], 0)  # the window is still open
                    told = (Path(folder) / "told").read_text()
                    self.assertEqual(told, "msg plugin goober/hydra-update-examiner:status all status\n")
                    terminal.press("\r")
                    self.assertTrue(terminal.ended())
                    terminal.close()
                    if "> ran" in command:
                        self.assertEqual((Path(folder) / "ran").read_text(), "%d\n")

    @unittest.skipUnless(shutil.which("setpriv"), "needs setpriv")
    def test_closing_the_window_ends_a_command_of_several_steps(self) -> None:
        for name, own in (("bash", True), ("zsh", True), ("fish", True), ("bash", False)):
            if shutil.which(name) is None:
                continue
            with self.subTest(name, own=own), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                (Path(folder) / ".zshrc").touch()                        # else zsh asks to make one
                terminal = self.terminal("echo begun; sleep 1; touch second", folder, shutil.which(name), own)
                terminal.press("\r")
                terminal.until("begun\n")
                time.sleep(0.3)
                terminal.close()
                time.sleep(2)
                self.assertFalse((Path(folder) / "second").exists())

    def test_closing_the_window_runs_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.terminal("touch closed", folder).close()
            terminal = self.terminal("touch closed", folder)
            terminal.press("\x03")
            self.assertTrue(terminal.ended())
            self.assertFalse((Path(folder) / "closed").exists())

    def test_the_glide(self) -> None:
        self.hue("""
            local function long() return find(panelTree, "blocking").children[2].children[1].props.width end
            local function short() return find(barTree, "done").props.width end
            local before, small = long(), short()
            local function check(passed)                                 -- the non-blocking builds stay as they are
                web.parts = { ok = passed, waiting = 207 - passed } web.counts[3] = 244 + 207 - passed
                onIpc("force-refresh")
            end
            equal(panelTicks, false) equal(intervals[#intervals], 3600000)
            check(100)                                                   -- back at once: something new has begun
            assert(math.abs(long() - 394 * 100 / 207) < 0.001) assert(math.abs(short() - 32 * 100 / 207) < 0.001)
            equal(panelTicks, false) equal(intervals[#intervals], 3600000)
            local last, lastShort = long(), short()
            check(204)                                                   -- and forward with a glide
            equal(long(), last) equal(short(), lastShort) equal(panelTicks, true) equal(intervals[#intervals], 16)
            for _ = 1, 3 do
                wait(0.1) frame() widget.update()
                assert(long() > last) last = long()
                equal(panelTicks, true) equal(intervals[#intervals], 16)
            end
            check(150)                                                   -- back in the middle of one, too
            assert(math.abs(long() - 394 * 150 / 207) < 0.001) equal(panelTicks, false)
            check(180) wait(0.1) frame() last = long()
            check(200) frame() equal(long(), last)                       -- a new goal on the way: on from where it is
            check(204) wait(0.5) frame() widget.update()
            assert(math.abs(long() - before) < 0.001) assert(math.abs(short() - small) < 0.001)
            equal(panelTicks, false) equal(intervals[#intervals], 3600000)
            check(150) closePanel() check(204) openPanel()               -- opens where it is, without a glide
            equal(long(), before) equal(panelTicks, false)
            -- the last blocker is done and 6,226 others are left: the widget's bar begins again, at once
            web.gate.finished, web.gate.buildstatus, web.parts = 1, 0, { ok = 207 }
            web.counts = { web.counts[1] + web.counts[3] - 6226, web.counts[2], 6226 }
            onIpc("force-refresh")
            equal(reads(barTree), "6.2k") equal(short(), find(barTree, "done").props.height)
        """)

    def test_the_bars(self) -> None:
        self.run_luau("""
            local bar = modules["./lib/bar.luau"]
            local function draw(part)
                local tree = bar.draw(part, { width = 100, height = 10, gap = 6 }, { done = "a", left = "b", failed = "c" }, bar.glide())
                local widths = {}
                for _, node in tree.children do table.insert(widths, `{node.props.key} {node.props.width or "-"}`) end
                return table.concat(widths, ", ")
            end
            equal(draw({ failed = 0 }), "left -")                                         -- nothing known yet
            equal(draw({ failed = 0, share = 0 }), "done 10, left -")                     -- starts as a circle
            equal(draw({ failed = 0, share = 0.5 }), "done 50, left -")
            equal(draw({ failed = 0, share = 0.99999 }), "done 94, left -")               -- one last build still shows
            equal(draw({ failed = 0, share = 1 }), "done 100, left -")
            equal(draw({ failed = 1, scale = 200, share = 0.995 }), "done 84, left -, failed 10")
            equal(draw({ failed = 50, scale = 100, share = 0.5 }), "done 44, left -, failed 50")
            equal(draw({ failed = 200, scale = 200, share = 0 }), "left -, failed 100")
            equal(draw({ failed = 700, scale = 500, share = 0 }), "left -, failed 100")   -- never wider than the bar
            equal(draw({ failed = 195, scale = 200, share = 0.025 }), "left -, failed 97.5")
            local words = modules["./lib/words.luau"]
            equal(words.number(160531), "160,531") equal(words.number(999), "999") equal(words.number(1000000), "1,000,000")
            equal(words.short(999), "999") equal(words.short(6299), "6.2k") equal(words.short(160999), "160k")
        """)

    def test_the_last_builds(self) -> None:
        # `left` non-blocking builds of 160,531 (or of `all`): how full their bar is, and whether that is nearly done.
        self.service("""
            web.gate.finished, web.gate.buildstatus, web.parts = 1, 0, { ok = 207 }
            local function with(left, bound, all)
                config.bar_builds, web.counts = bound or 5000, { (all or 160531) + 208 - left, 0, left }
                onIpc("force-refresh")
                local rest = status().others
                equal(rest.left, left) equal(rest.total, all or 160531) equal(rest.done, rest.total - left) -- never cut to the bar
                return string.format("%.4f of %d%s", rest.share, rest.scale, if status().close then ", close" else "")
            end
            equal(with(0), "1.0000 of 5000, close") equal(with(1), "0.9998 of 5000, close")
            equal(with(500), "0.9000 of 5000, close") equal(with(501), "0.8998 of 5000")
            equal(with(1000), "0.8000 of 5000") equal(with(4999), "0.0002 of 5000")
            equal(with(5000), "0.0000 of 5000") equal(with(150000), "0.0000 of 5000")
            equal(with(1000, 250000), "0.9938 of 160531, close")         -- all of them, as before 0.5.2
            equal(with(250, 500), "0.5000 of 500")
            equal(with(1000, 5000, 4000), "0.7500 of 4000")              -- fewer builds than the bar has room for
            equal(with(0, 5000, 4000), "1.0000 of 4000, close")
            web.gate = nil web.counts = { 157000, 0, 1000 }              -- blockers not known, so neither is the total
            onIpc("force-refresh")
            local rest = status().others
            equal(rest.total, nil) equal(rest.left, 1000) equal(rest.share, 0.8)
            wait(3600) held = {} update()                                -- while Hydra still thinks
            config.bar_builds = 2000 onConfigChanged()
            equal(status().others.share, 0.5)                            -- a new setting shows at once
            release() config.bar_builds = nil onConfigChanged()
            equal(status().others.scale, 5000)                           -- without one, as the manifest has it
        """)
        self.assertEqual(next(s["default"] for s in MANIFEST["setting"] if s["key"] == "bar_builds"), 5000)
        # Nearly done is what is left of all builds, the blockers and their job included.
        self.service("""
            web.parts = { ok = 200, waiting = 7 } web.counts = { 160238, 0, 501 }
            onIpc("force-refresh") equal(status().others.left, 493) equal(status().close, false)
            web.counts = { 160239, 0, 500 }
            onIpc("force-refresh") equal(status().others.left, 492) equal(status().close, true)
        """)
        # The same rule for the blockers, those that failed included. The numbers stay whole.
        self.service("""
            config.bar_builds = 500
            web.parts = { ok = 100, failed = 700, waiting = 100 } web.counts = { 150000, 10000, 739 }
            onIpc("force-refresh")
            local part = status().blocking
            equal(`{part.done} {part.left} {part.failed} {part.total} {part.share} {part.scale}`, "100 100 700 900 0 500")
        """)
        # Blockers are asked about as often as before, however empty the bar is.
        self.service("""
            web.counts = { 152739, 2000, 6000 }
            onIpc("force-refresh") equal(status().close, false) equal(status().others.share, 0) since()
            wait(3600) update() equal(since(), "revision evals gate parts")
        """)

    def test_the_numbers_beside_the_bars(self) -> None:
        self.hue("""
            local function rest() return (reads(panelTree):match("Non%-blocking | (.+)$")) end
            equal(rest(), "243 left")                                    -- the bar isn't that part of 160,531
            assert(barTooltip:find("Non-blocking: 160,288 of 160,531 finished", 1, true))
            config.bar_builds = 250000 onIpc("force-refresh")
            equal(rest(), "160,288 of 160,531 | 243 left")
            local function blockers() return (reads(panelTree):match("| Blocking | (.-) | Non%-blocking")) end
            config.bar_builds = 100
            web.parts = { ok = 200, failed = 7 } onIpc("force-refresh")
            equal(blockers(), "7 failed")                                -- none is left, but they didn't all pass
            web.parts = { ok = 207 } web.gate.finished, web.gate.buildstatus = 1, 0 onIpc("force-refresh")
            equal(blockers(), "all passed | <check>")
        """)

    def test_the_widget_settings(self) -> None:
        self.hue("""
            config.display_mode = "icon_only" widget.update() equal(reads(barTree), "")
            config.display_mode = "on_hover" widget.update() equal(reads(barTree), "")
            widget.onHover(true) equal(reads(barTree), "3") widget.onHover(false) equal(reads(barTree), "")
            config.display_mode, config.close_glyph, config.close_color = "always", "server-spark", "tertiary"
            widget.update()
            equal(reads(barTree), "<server-spark> | 3") equal(find(barTree, "done").props.fill, "tertiary")
            vertical = true widget.update() equal(barTree.kind, "column")
            web.revision["nixos-unstable"], web.counts = REVISION, { 157906, 2833, 0 }
            files[INSTALLED] = "27.05.20261218.efeb377"
            onIpc("force-refresh") equal(status().situation, "nothing")  -- at rest: not "nearly done"
            equal(reads(barTree), "") equal(find(barTree, "done").props.fill, "primary")
        """)

    def test_the_panel_while_checking(self) -> None:
        self.hue("""
            equal(find(panelTree, "refresh").props.enabled, true)
            wait(60) held = {} actions.onRefresh()
            equal(find(panelTree, "refresh").props.enabled, false) equal(panelOpen, true)
            release()
            equal(find(panelTree, "refresh").props.enabled, true)
            local shown = panelTree
            actions.onClose() onIpc("force-refresh") equal(panelTree, shown) -- nothing is drawn while it is closed
            actions.onOpenHydra() equal(panelOpen, false)
            equal(launched[1], "xdg-open 'https://hydra.nixos.org/jobset/nixos/unstable/evals'")
            actions.onOpenSettings() equal(settingsOpened, 1)
        """)

    def test_what_each_check_asks_for(self) -> None:
        self.service("""
            since()
            wait(40) update() equal(since(), "")                         -- known for less than a minute
            wait(30) update() equal(since(), "revision evals")
            wait(3600) update() equal(since(), "revision evals gate parts")       -- close to the end: often
            web.counts = { 60000, 100, 100000 }
            wait(3600) update() equal(since(), "revision evals")
            wait(3600) update() equal(since(), "revision evals gate")
            wait(5 * 3600) update() equal(since(), "revision evals gate parts")
            wait(60) onIpc("refresh") equal(since(), "revision evals gate parts")
            wait(10) onIpc("refresh") equal(since(), "")                 -- the click cooldown
            onIpc("force-refresh") equal(since(), "revision evals gate parts")
            web.id = 1833041
            wait(3600) update() equal(since(), "revision evals gate parts")
        """)

    def test_an_update_nobody_saw_pass(self) -> None:
        # The computer was off while the blockers passed and the channel moved.
        self.service("""
            wait(3 * 3600) web.revision["nixos-unstable"] = REVISION
            load() equal(status().situation, "ready")
        """)

    def test_a_published_update_rests(self) -> None:
        self.service("""
            web.gate.finished, web.gate.buildstatus, web.counts, web.parts = 1, 0, { 157906, 2833, 0 }, { ok = 207 }
            wait(3600) update()
            equal(status().situation, "leaving")
            since() web.revision["nixos-unstable"] = REVISION
            wait(61) update() equal(since(), "revision")                 -- Hydra was asked a minute ago
            equal(status().situation, "ready") equal(status().blocking.total, 207)
            wait(240) update() equal(since(), "revision evals")
            wait(3600) update() equal(since(), "revision evals")
        """)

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

    def test_fewer_builds_left_than_blockers_known_to_wait(self) -> None:
        self.hue("""
            assert(reads(panelTree):find("Blocking | 22 of 62 | 40 left | Non-blocking | 39 of 49 | 10 left", 1, true))
            web.counts, web.parts = { 98, 1, 13 }, { ok = 52, waiting = 10 }
            since() wait(3600) update() equal(since(), "revision evals parts")
            assert(reads(panelTree):find("Blocking | 52 of 62 | 10 left | Non-blocking | 47 of 49 | 2 left", 1, true))
            config.refresh_interval_minutes = 1
            web.counts, web.parts = { 108, 1, 3 }, { ok = 61, waiting = 1 } -- nine of them and one other have finished
            wait(60) update() equal(since(), "revision evals gate")
            assert(reads(panelTree):find("Non-blocking | 48 of 49 | 1 left", 1, true)) -- not "finished" from old numbers
            wait(14 * 60) update() equal(since(), "revision evals gate parts")
            assert(reads(panelTree):find("Blocking | 61 of 62 | 1 left | Non-blocking | 48 of 49 | 1 left", 1, true))
            web.counts = { 109, 1, 2 }
            wait(15 * 60) update() equal(since(), "revision evals gate parts")
            assert(reads(panelTree):find("Blocking | 61 of 62 | 1 left | Non-blocking | 49 of 49 | <check>", 1, true))
            web.counts = { 110, 1, 1 }                                   -- no others were left: that can't change
            wait(60) update() equal(since(), "revision evals")
            assert(reads(panelTree):find("Non-blocking | 49 of 49 | <check>", 1, true))
        """, "web.counts, web.parts = { 60, 1, 51 }, { ok = 22, waiting = 40 }")
        self.hue("""
            web.counts, web.parts = { 70, 1, 41 }, { ok = 32, waiting = 30 } -- just as many as were waiting, with the gate
            since() wait(3600) update() equal(since(), "revision evals parts")
            assert(reads(panelTree):find("Blocking | 32 of 62 | 30 left | Non-blocking | 39 of 49 | 10 left", 1, true))
        """, "web.counts, web.parts = { 60, 1, 51 }, { ok = 22, waiting = 40 }")
        self.hue("""
            config.refresh_interval_minutes = 1                          -- all but one finish, the gate job, too
            web.gate.finished, web.gate.buildstatus = 1, 0
            web.counts, web.parts = { 110, 1, 1 }, { ok = 62 }
            since() wait(60) update() equal(since(), "revision evals")
            assert(reads(panelTree):find("Non-blocking | 48 of 49 | 1 left", 1, true))
            wait(4 * 60) update() equal(since(), "revision evals gate parts")
            assert(reads(panelTree):find("Blocking | 62 of 62 | <check> | Non-blocking | 48 of 49 | 1 left", 1, true))
        """, "web.counts, web.parts = { 60, 1, 51 }, { ok = 22, waiting = 40 }")
        self.hue("""
            for hour = 1, 6 do                                           -- only blockers wait, and they take their time
                since() wait(3600) update()
                equal(since():find("parts") ~= nil, hour == 6)
                assert(reads(panelTree):find("Blocking | 22 of 62 | 40 left | Non-blocking | 49 of 49 | <check>", 1, true))
            end
        """, "web.counts, web.parts = { 70, 1, 41 }, { ok = 22, waiting = 40 }")

    def test_blockers_go_on_after_one_has_failed(self) -> None:
        self.hue("""
            assert(reads(panelTree):find("Blocking | 150 of 207 | 1 failed | Non-blocking | 58,683 left", 1, true))
            web.counts, web.parts = { 157800, 2900, 39 }, { ok = 190, failed = 3, waiting = 14 }
            since() wait(3600) update() equal(since(), "revision evals parts")
            assert(reads(panelTree):find("3 blockers failed", 1, true))
            assert(reads(panelTree):find("Blocking | 190 of 207 | 3 failed | Non-blocking | 25 left", 1, true))
            web.parts = { ok = 204, failed = 3 }
            wait(3600) update() since()
            for _ = 1, 9 do wait(3600) update() assert(not since():find("parts")) end
        """, """
            web.gate.finished, web.gate.buildstatus = 1, 2
            web.counts, web.parts = { 100000, 2000, 58739 }, { ok = 150, failed = 1, waiting = 56 }
        """)

    def test_missing_parts_of_a_finished_gate(self) -> None:
        for reply in ("web.down.parts = true", "web.parts = {}", "web.parts = '<html>'"):
            with self.subTest(reply):
                self.service("""
                    equal(status().situation, "blocked") equal(status().blocking.total, nil)
                    since()
                    local seen = 0
                    for _ = 1, 8 do
                        wait(900) update()
                        if since():find("parts") then seen += 1 end
                    end
                    equal(seen, 2)
                    web.down.parts, web.parts = nil, { ok = 200, failed = 7 }
                    onIpc("force-refresh")
                    equal(status().blocking.total, 207)
                """, "web.gate.finished, web.gate.buildstatus = 1, 1 " + reply)

    def test_failures_keep_the_last_answer(self) -> None:
        cases = {
            "web.down.revision = true": "Could not fetch a valid git revision from channels.nixos.org for nixos-unstable.",
            "web.revision['nixos-unstable'] = 'moved'": "Could not fetch a valid git revision from channels.nixos.org for nixos-unstable.",
            "web.down.evals = true": "Could not find the latest nixos:unstable evaluation.",
            "web.page = '<html>down for maintenance</html>'": "Could not find the latest nixos:unstable evaluation.",
            "web.counts[2] = '1e3'": "Found evaluation 1833040, but could not read its job counts.",
            "web.counts = { 0, 0, 0 }": "Found evaluation 1833040, but could not read its job counts.",
            "web.down.gate = true": "Could not fetch the job tested of evaluation 1833040.",
            "web.gate = '<html>'": "Could not read the job tested of evaluation 1833040.",
            "web.gate = { id = 5, finished = 1 }": "Could not read the job tested of evaluation 1833040.",
            "web.down.parts = true": "Could not fetch the blockers of build 357847233.",
            "web.parts = '<html>'": "Could not read the blockers of build 357847233.",
        }
        for reply, want in cases.items():
            with self.subTest(reply):
                self.service(f"""
                    {reply}
                    wait(600) onIpc("refresh")
                    equal(status().offline, true) equal(status().time, "13:20") equal(status().problem, {json.dumps(want)})
                    equal(status().blocking.left, 3) equal(status().situation, "waiting")
                """)
                self.service(f"""
                    equal(status().offline, true) equal(status().time, nil) equal(status().problem, {json.dumps(want)})
                    equal(files["/data/state.json"], nil)
                """, reply)

    def test_what_was_known_survives_a_restart(self) -> None:
        self.service("""
            wait(30) since() load()
            equal(since(), "")                                           -- known for less than a minute
            equal(status().blocking.left, 3)
            web.down.evals = true
            wait(7200) load()
            equal(status().offline, true) equal(status().blocking.left, 3)
            config.channel_preset = "nixos-unstable-small"
            web.revision["nixos-unstable-small"] = OLDER
            load() equal(status().time, nil)                             -- another channel's answer is no answer
            files["/data/state.json"] = "{ format = 1, entry = {"
            load() equal(status().time, nil)
        """)

    def test_channels(self) -> None:
        self.service("""
            local function pick(name, jobset)
                config.channel_preset, config.custom_channel = "custom", ` {name} `
                web.revision[name] = OLDER
                onConfigChanged()
                equal(status().situation, "waiting") equal(status().channel, name)
                onIpc("open") equal(launched[#launched], `xdg-open 'https://hydra.nixos.org/jobset/{jobset}/evals'`)
            end
            pick("nixos-unstable-small", "nixos/unstable-small")
            pick("nixos-26.11", "nixos/release-26.11")
            pick("nixos-26.11-small", "nixos/release-26.11-small")
            pick("nixpkgs-unstable", "nixpkgs/unstable")
            since()
            for _, name in { "nixos-26.11-large", "home-manager", "nixos-stabler", "../x" } do
                config.custom_channel = name
                onConfigChanged()
                equal(status().situation, "no_channel") assert(status().problem:find("Unsupported channel: " .. name, 1, true))
            end
            config.custom_channel = "  "
            onConfigChanged()
            equal(status().situation, "no_channel") equal(status().problem, "No exact channel is set.")
            equal(since(), "")
            config.custom_channel = "nixos-27.11"                        -- a good name, but there is none yet
            onConfigChanged() equal(status().situation, "no_channel") equal(status().offline, false)
            config.channel_preset = "nixos-unstable" onConfigChanged() equal(status().situation, "waiting")
            web.revision["nixos-unstable"] = nil                         -- one that was there is only out of reach
            wait(3600) update() equal(status().situation, "waiting") equal(status().offline, true)
        """)

    def test_stable_channels(self) -> None:
        self.service("""
            equal(status().channel, "nixos-26.05") equal(since(), "revision revision evals gate parts")
            wait(7 * 3600) update() equal(since(), "revision evals gate parts")
            web.revision["nixos-26.11"] = OLDER
            wait(18 * 3600) update()                                     -- the new release, a day later
            equal(status().channel, "nixos-26.11") equal(since(), "revision evals gate parts")
            year, month = 2027, 5
            wait(3600) update() equal(since(), "revision evals gate parts")
            web.down.revision = true
            wait(24 * 3600) update() equal(status().channel, "nixos-26.11") equal(status().offline, true)
        """, "config.channel_preset = 'nixos-stable' web.revision['nixos-26.05'] = OLDER")
        self.service("""
            equal(status().channel, "nixos-25.11-small") equal(since(), "revision evals gate parts")
        """, "month = 3 config.channel_preset = 'nixos-stable-small' web.revision['nixos-25.11-small'] = OLDER")
        self.service("""
            assert(status().problem:find("Could not find the current stable", 1, true)) equal(since(), "revision revision revision")
        """, "config.channel_preset = 'nixos-stable'")

    def test_failed_checks_are_tried_again(self) -> None:
        self.service("""
            local function fail(kind)
                web.down.evals = true
                wait(3600)
                if kind == nil then update() else onIpc(kind) end
                return intervals[#intervals] / 60000
            end
            equal(intervals[1], 600000)
            equal(fail(), 2) equal(fail("refresh"), 2) equal(fail(), 4) equal(fail(), 8) equal(fail(), 16)
            equal(fail(), 32) equal(fail(), 60) equal(fail(), 60)
            for _ = 1, 1100 do fail() end equal(fail(), 60)              -- 2 ^ 1100 is no number any more
            web.down.evals = nil
            wait(3600) onIpc("refresh") equal(intervals[#intervals], 600000)
            equal(fail("refresh"), 2)
            web.down.evals = nil
            config.close_threshold = 80 onConfigChanged() equal(intervals[#intervals], 600000)
            config.refresh_interval_minutes = 1440
            onConfigChanged() for _ = 1, 9 do fail() end equal(fail(), 1024) equal(fail(), 1440)
        """, "config.refresh_interval_minutes = 10")
        # Wi-Fi that comes up after the login: the first check counts too.
        self.service("""
            equal(status().offline, true) equal(intervals[#intervals], 120000)
            web.down = {}
            wait(120) update()
            equal(status().offline, false) equal(intervals[#intervals], 3600000)
        """, "web.down = { revision = true, evals = true }")

    def test_refresh_during_a_check(self) -> None:
        self.service("""
            local function start(run)
                since() wait(3600) held = {} run() equal(status().loading, true)
            end
            start(update)
            onIpc("refresh") onIpc("refresh") release()                  -- refused: inside the cooldown
            equal(since(), "revision evals gate parts") equal(status().loading, false)
            start(update)
            wait(31) onIpc("refresh") onIpc("refresh") release()
            equal(since(), "revision evals gate parts revision evals gate parts")
            start(function() onIpc("refresh") end)
            wait(31) onIpc("refresh") release()
            equal(since(), "revision evals gate parts")                  -- one refresh serves both
            start(function() onIpc("refresh") end)
            web.revision["nixos-unstable-small"] = OLDER
            config.channel_preset = "nixos-unstable-small"
            onConfigChanged() equal(status().situation, "checking")
            wait(31) onIpc("refresh") release()
            equal(status().channel, "nixos-unstable-small")
            equal(since(), "revision evals gate parts revision evals gate parts")
        """)

    def test_refresh_right_after_a_failure(self) -> None:
        self.service("""
            equal(status().offline, true)
            web.down.revision = nil                                      -- the network is up a moment after the login
            wait(5) onIpc("refresh") equal(status().situation, "waiting") equal(status().offline, false)
            since() wait(5) onIpc("refresh") equal(since(), "")
        """, "web.down.revision = true")

    def test_opening_hydra(self) -> None:
        self.service("""
            onIpc("open") equal(#launched, 0) equal(errors[1], "Could not open the Hydra page.")
        """, "web.down.revision = true")

    def test_every_key_has_a_text(self) -> None:
        known, hydra = texts(), SOURCES["lib/hydra.luau"]
        keys = {f"errors.{k}" for k in re.findall(r'"([a-z]+_[a-z_]+)"(?=(?: else "[a-z_]+")?, \{)', hydra)}
        keys |= {f"errors.{k}" for k in re.findall(r'then "([a-z_]+)" else "[a-z_]+", \{', hydra)} | {"errors.no_channel"}
        self.assertEqual(sorted(keys - set(known)), [])
        self.assertEqual(sorted(k for k in known if k.startswith("errors.") and k not in keys), [])
        # And every text is used somewhere.
        used = "".join(text for name, text in SOURCES.items() if not name.startswith("tests/"))
        used += (PLUGIN / "plugin.toml").read_text(encoding="utf-8")
        for key in known:
            group, _, name = re.sub(r"\.(one|other)$", "", key).rpartition(".")
            self.assertTrue(f'"{group}.{name}"' in used or f'"{group}." ..' in used or f'"{name}"' in used, key)


if __name__ == "__main__":
    unittest.main()
