# Noctalia v5 VM tests

These tests boot disposable NixOS QEMU guests against pinned Noctalia tag
`v5.8.0`. They never launch
Noctalia in the host Wayland session or read or write the host Noctalia
configuration.

Run one automated suite from the repository root:

```bash
nix build -L path:.#vm-test
nix build -L path:.#vm-test-theme
nix build -L path:.#vm-preview-companion
```

Use the explicit `path:.` source while developing: Git-backed flake evaluation
omits untracked files, which can make a new manifest entry appear to be missing
inside the guest. Once every file is committed, `.#...` is equivalent.

| Package | Coverage |
| --- | --- |
| `vm-test` | Hydra rendering, the panel and its buttons, a real terminal for Update, hot reload, an update while Noctalia runs, settings, and native searchable glyph picker |
| `vm-test-theme` | Live built-in scheme and dark/light transitions in both widgets and their already-open panels |
| `vm-preview-companion` | Screenshots of the real Wall-in-One panel in 12 fixture states, dark and light, against a fake app and a fake `systemctl` |

Each suite also exposes an interactive driver by adding `-driver` to its
package name. For example:

```bash
nix build -L path:.#vm-test-driver
./result/bin/nixos-test-driver
```

The guests use headless Sway because Noctalia's bar needs a real Wayland
compositor with `zwlr_layer_shell_v1`, an output, and EGL/GLES2. Rendering uses
Mesa software paths; no host desktop or GPU session is shared.

The automated path is offline and deterministic. Each guest commits its staged
catalog source into a local Git repository and adds that `file://` source using
the same `plugins source add ... git ...` IPC used for GitHub. This exercises
catalog discovery, lazy clone, and managed plugin materialization without
network access. Provider and external-command behavior comes from bounded guest
fixtures.

## Hydra Update Examiner

The Hydra suite covers the pinned host's native lint and config
validation; two independent widget presentations; native action defaults;
service, widget, and panel IPC; hover rendering; all three hot-reload paths;
an update to a made-up next version while Noctalia runs, whose service must
take over, and one whose service kept its name, which the panel must notice;
correctly scoped polling and appearance settings; requests over HTTPS to a
stand-in Hydra (`fake-hydra.nix`), and disabling the plugin during one;
screenshots; keyboard opening of Noctalia's native searchable glyph menu;
and rendered matching/no-match search results. Noctalia 5.1 and later host the
picker inside Settings, so the test does not depend on the former popup-size
log.

The panel test opens the real panel and presses its buttons with the keyboard.
**Open Hydra** must reach `xdg-open`. **Update** must open a real terminal
(`foot`) that waits for Enter before it runs the command; a second press while
it is open must start nothing; and when the command ends, HUE must read the
installed version again and show it as up to date.

The initial unfiltered glyph grid looked blank in this headless fixture on 5.1
and 5.2.0. On the pinned 5.8.0 it no longer does. The initial screenshot is
still retained for review, and the test checks only search results.

The headless compositor has no physical pointer, so the hover probe calls the
production `onHover(true)` callback through a temporary guest-only hot reload.
Physical pointer dispatch, choosing and applying a different glyph, live GitHub
network cloning, and the remaining Hydra response states remain exploratory
coverage.

## Live theme transitions

The theme suite runs both production plugins with fixed, offline provider
fixtures. Each real attached panel stays open while the shell changes from
Noctalia dark to Dracula dark, Noctalia light, and back to Noctalia dark. At every
step the test checks foreground pixels against the pinned host's current
primary color in both widgets and the open panel. It also verifies that
the active panel remains the same and no plugin hot reload occurs. The resulting
screenshots are retained in the test output.

The pinned host CLI can return exit code 0 with an empty acknowledgment when
its two-second response read times out. The theme test never replays a setting
or panel command: one read-only state query must confirm its outcome, or the
test fails. Any such reconciliation is recorded in `ipc-reconciliation.json`
alongside the screenshots; explicit errors are never accepted.

This covers theme-role colors under built-in schemes and light/dark mode; it
does not require custom literal colors to change or exercise wallpaper-generated
and community palettes. All IPC, fake command processes, and screenshots remain
inside the disposable guest.

All suites treat Luau runtime errors, undeclared settings, failed hot reloads,
and missing glyph warnings as failures. Run the relevant target after any
plugin or harness change; a prior result does not certify the current tree.

## Wall-in-One companion preview

`vm-preview-companion` is a preview, not a gate, so it is a package rather
than a flake check. It renders the real `goober/wall-in-one:controls` panel
for each of the 12 fixtures in `wall-in-one/tests/companion_fixtures.py`, in
dark and light, on headless Sway with two outputs. The pictures are generated
with ImageMagick at build time. The fixtures are:

- two outputs, stale status, one wallpaper on both displays, separate
  displays in a mixed state, your pick, battery pause, a skipped wallpaper,
  and a playback error;
- for the keep-alive: starting, restarting with backoff, a configuration
  error, and an app upgrade in progress.

The plugin runs as installed: no executable override, so it takes the
packaged-unit path. A fake `wall-in-one` answers `ctl status` from the
current fixture. A fake `systemctl`, first on the shell's PATH, answers
`--user show`, `--user start` and `--user reset-failed` for
`wall-in-one.service` from the fixture and logs every call. Anything else is
refused and recorded as unexpected. For the upgrade fixture the guest holds
a real `flock` on the app's deployed-upgrade lock, and the plugin reads
`/proc/locks` as it would on a desktop.

The test asserts these things:

- the shell resolves `systemctl` to the fake;
- every call was one of the three allowed ones;
- no healthy fixture caused a start;
- `restarting` made exactly one start and then backed off;
- `starting` (systemd busy), `config-error` and `updating` (20 s under the
  lock) made none;
- no direct runtime or preflight ever ran on this path.

Everything runs inside the QEMU guest; the host's user manager, session bus,
Noctalia configuration and Wall-in-One profile are never reachable.

The output holds `NN-<fixture>-<dark|light>.png`, cropped to the panel. It
also holds the uncropped screenshots in `full/`, the fakes' `calls.log`,
`preview.json` (with each fixture's start count) and the session log. The
pinned host's `plugins lint` must accept the plugin, and the session log must
be free of Luau errors, unknown UI props and missing glyphs.
