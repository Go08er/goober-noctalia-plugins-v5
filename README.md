# Goober Noctalia v5 Plugins

Standalone Git plugin source for public testing against the native Noctalia v5
runtime. Noctalia can import it directly from
<https://github.com/Go08er/goober-noctalia-plugins-v5>. This tree is
intentionally separate from the Quickshell-based v4.7 repository.

This repository pins stable Noctalia tag `v5.8.0` for integration tests.
These plugin builds remain a beta test source rather than a
stable feed. It is not included in Noctalia's built-in official or community
catalogs; add it as a custom Git source using one of the methods below.

## Available plugins

| Plugin | Version | Status |
| --- | --- | --- |
| `goober/hydra-update-examiner` | `0.4.3` | API 15 minimum, streamlined v5 settings |
| `goober/wall-in-one` | `0.3.1` | **Pre-alpha, in testing.** API 32 minimum (hosts at API 17–31 get `0.1.3`); launcher and thin client for the [Wall-in-One](https://github.com/Go08er/wall-in-one) app, which is also pre-alpha |

## Repository layout

```text
catalog.toml
hydra-update-examiner/
  plugin.toml
  README.md
  thumbnail.webp
  panel.luau
  service.luau
  widget.luau
  translations/en.json
  scripts/hydra-channel-progress
wall-in-one/
  plugin.toml
  README.md
  thumbnail.webp
  service.luau
  panel.luau
  widget.luau
  translations/en.json
tools/validate.py
flake.nix
flake.lock
tests/vm/
```

Noctalia v5 discovers Git sources through `catalog.toml`. Each plugin lives in
a root directory matching the plugin part of its `author/plugin` id. Hydra
targets API 15. Wall-in-One targets API 32 (Noctalia 5.2) for Luau modules,
panel context menus and container tooltips; its `[[plugin.release]]` row in
`catalog.toml` keeps companion `0.1.3` (API 17) installable on older hosts.
These are minimum API levels, not the test host's version: updating the host
does not require dropping support for older compatible hosts.

## Install from GitHub

Repository URL:

```text
https://github.com/Go08er/goober-noctalia-plugins-v5
```

Plugin IDs:

```text
goober/hydra-update-examiner
goober/wall-in-one
```

### Settings interface

1. Open **Settings**, select **Plugins**, and add a plugin source.
2. Choose **Git**, use `goober-v5` as the source name, and enter the repository
   URL above.
3. Enable whichever plugins you want after the source finishes loading.
4. Add their widgets from the bar picker. Wall-in-One's widget opens its
   controls panel: the app's player bar, unfolded.

The source name is only a local handle. `goober-v5` is used throughout this
README so the CLI and configuration examples agree.

### Command line

```bash
noctalia msg plugins source add goober-v5 git https://github.com/Go08er/goober-noctalia-plugins-v5
noctalia msg plugins enable goober/hydra-update-examiner
noctalia msg plugins enable goober/wall-in-one
noctalia msg plugins list
```

The available bar entries are `goober/hydra-update-examiner:hydra` and
`goober/wall-in-one:wall-in-one`. Wall-in-One's attached panel entry is
`goober/wall-in-one:controls`. The source is cloned and managed by Noctalia; a
separate manual checkout is not required for the plugins. Wall-in-One is a
client for the standalone [Wall-in-One](https://github.com/Go08er/wall-in-one)
application and does nothing on its own; install that app separately and see
[`wall-in-one/README.md`](wall-in-one/README.md) for the palette-template step.

### Declarative configuration

Add the source and plugin ID to the v5 configuration:

```toml
[plugins]
enabled = [
  "goober/hydra-update-examiner",
  "goober/wall-in-one",
]
auto_update = "none"

[[plugins.source]]
name = "goober-v5"
kind = "git"
location = "https://github.com/Go08er/goober-noctalia-plugins-v5"
enabled = true

[widget.hydra-readiness]
type = "goober/hydra-update-examiner:hydra"
display_mode = "on_hover"

[widget.wall_in_one]
type = "goober/wall-in-one:wall-in-one"

[plugin_settings."goober/hydra-update-examiner"]
refresh_interval_minutes = 60
```

Add the desired widget keys to a bar section using the rest of your normal bar
configuration. When declaring `[[plugins.source]]` entries yourself, retain any
other plugin sources you still want configured.

## Updating or removing the source

Use the refresh control beside `goober-v5` in **Settings** → **Plugins**, or
request a background update from the CLI:

```bash
noctalia msg plugins update goober-v5
```

Keep `plugins.auto_update = "none"` while testing a known checkout. After you
choose to track the repository tip, setting it to `"all"` lets Noctalia refresh
enabled Git sources automatically. These values match the tested Noctalia 5.2
host; older betas used `false` and `true`, respectively. To uninstall the plugin
and remove this custom source:

```bash
noctalia msg plugins disable goober/hydra-update-examiner
noctalia msg plugins disable goober/wall-in-one
noctalia msg plugins source remove goober-v5
```

Removing a source through Noctalia also removes its managed checkout. It does
not delete an independently cloned development checkout.

### After an in-place update

An update that Noctalia applies while it runs (the refresh control, `plugins
update`, or `plugins.auto_update = "all"`) replaces the plugin's directory, but
Noctalia keeps each already running background service on its old code. The
manifest, translations, helper scripts, widget and panel are new at once; the
service stays old until **Noctalia is restarted, or the plugin is disabled and
enabled again**. Do that after every update.

Until then, for Hydra Update Examiner 0.4.3 the old service does not pass the
parent-process watch to the helper, has no failure backoff and drops a Refresh
pressed during a poll; for the Wall-in-One companion 0.3.1 the plain **Open
Wall-in-One** link still opens the app's Store instead of its Library.

Going back to an older release in place without that restart is worse: a
running 0.4.3 Hydra service passes `--parent-pid` to a restored 0.4.2 helper,
which prints nothing, so every check fails with "invalid JSON" until the
restart.

## Local development

Contributors can clone the repository and point a Noctalia v5 path source at
the repository root. Do not point it at a workspace parent or directly at the
plugin subdirectory. Replace the example path with the checkout's absolute
path:

```bash
noctalia msg plugins source add goober-v5-dev path /absolute/path/to/goober-noctalia-plugins-v5
noctalia msg plugins enable goober/hydra-update-examiner
noctalia msg plugins enable goober/wall-in-one
```

Then add the desired entries from Noctalia's widget and Control Center editors.
Luau file edits hot-reload. Manifest edits are picked up on the next Noctalia
configuration reload. If the Git and path sources are both present, source
ordering determines which copy supplies a duplicate plugin ID; remove or
disable the Git source while developing if you want to avoid that ambiguity.

### Wall-in-One boundary

Wall-in-One `0.3.1` is a thin client. Every wallpaper capability — library
scanning, still/video pairing, playlists, providers, palette generation, and
the video renderer — belongs to the standalone
[Wall-in-One](https://github.com/Go08er/wall-in-one) GTK4 application. The
plugin owns a bar widget, a controls panel, a singleton runtime client, and the
shared state it publishes. The application owns and installs the Noctalia user
palette template; this plugin does not ship a second copy.

It starts and keeps up the packaged `wall-in-one.service` user unit. It
starts the standalone `wall-in-one-service --wait-for-config` Rust runtime
instead, after preparing the saved configuration and validating it with Rust,
in only four cases: an explicit executable override; a system without
`systemctl`; a user manager that sees no such unit (`LoadState=not-found`); or
no user manager at all (no `$XDG_RUNTIME_DIR/systemd/private` socket, seen
twice more than 5 s apart). A failing `systemctl` while that socket exists is
treated as temporary, never as a reason to start directly. An installed unit's
startup failure is reported, not bypassed by a second process.
The plugin reaches both processes through `wall-in-one ctl <verb>`: runtime
verbs and one atomic inventory snapshot use
`$XDG_RUNTIME_DIR/wall-in-one-runtime.sock`, while opening an authoring page
uses the GTK app's `$XDG_RUNTIME_DIR/wall-in-one.sock`. The singleton `control`
entry is the only process client; the widget and panel use shared state. Calls
are serialized and bounded by a host callback timeout.

Open the controls panel with
`noctalia msg panel-toggle goober/wall-in-one:controls`. See
[`wall-in-one/README.md`](wall-in-one/README.md) for the gesture map, settings,
and the `wall-in-one --install-theme-template` colour-sync step.

The 0.8 tree — a 25k-line in-plugin implementation plus a separately staged
`wall-in-one-backend` Python program — was retired when the application took
over that work. Its offline contract suite, provider scripts, and NixOS VM gate
went with it. The replacement has a focused offline manifest, translation,
Luau-compile, detached-launch, queue-bound, and control-replay gate; it does not
carry a replacement VM in this repository. The application release gate loads
the exact flake-locked companion in a disposable Noctalia desktop VM and
exercises the cross-repository integration.

### Hydra Update Examiner customization

The plugin gear exposes only the singleton poller's channel, interval, and
readiness-threshold controls. Middle-click a placed widget to edit that
placement's text mode, colors, glyphs, and native Actions bindings together.
The glyph fields use Noctalia's searchable picker. Left-click refresh and
right-click panel defaults are ordinary native actions, so they are visible and
replaceable in the same widget editor; middle-click keeps the shell's standard
settings route.

V0.4.0 removes the temporary shared/local appearance duplication from v0.2 and
v0.3. Existing widget-local display, color, and glyph values remain applicable;
obsolete `shared_*` and `use_shared_*` keys can be removed from handwritten
configuration.

Run the repository checks with:

```bash
python3 tools/validate.py
noctalia plugins lint hydra-update-examiner wall-in-one
python3 wall-in-one/tests/test_thin_client.py
```

`tools/validate.py` mirrors the official plugin-file, README, translation, and
tag contracts. This custom-source repository additionally requires a
per-plugin `LICENSE`, checks `catalog.toml` against every manifest, and validates
runtime translation/config references; those are deliberate local policies,
not extra upstream submission requirements.

Run the native v5 integration test in a disposable NixOS VM with:

```bash
nix build -L path:.#vm-test
```

The VM tests pin stable Noctalia tag `v5.8.0`. They use in-guest sources,
headless Sway, software rendering, and
deterministic command fixtures without touching the host Noctalia session or
configuration. The original `vm-test` retains Hydra's render and glyph-picker
coverage. The shared `vm-test-theme` checks live theme changes in both plugins'
widgets and open panels. `nix build -L path:.#vm-preview-companion` renders the
Wall-in-One panel in 12 fixture states (runtime and keep-alive), dark and
light, against a fake app and a fake `systemctl`.
See `tests/vm/README.md` for details. This companion
repository has no standalone Wall-in-One app/runtime VM; the application
repository's release VM covers the app and runtime with its exact pinned plugin.

## Editor setup

The included `.luaurc` matches Noctalia's nonstrict plugin runtime. For host API
autocomplete and typo diagnostics, configure `luau-lsp` to use the current
[`noctalia.d.luau`](https://github.com/noctalia-dev/official-plugins/blob/main/noctalia.d.luau)
from the official plugin repository as a definition file. It is intentionally
not vendored here while these beta plugin implementations are changing quickly.

## Publication status

This repository is a directly importable custom Git source for native v5
testing. Hydra Update Examiner is ready for direct testing here.
Wall-in-One companion `0.1.3` is paired with application `0.1.4`, preserving
startup and battery support while tolerating temporary status delays. It is
loaded and exercised in the application's disposable
Noctalia desktop VM, but has no physical-desktop or long-use validation here;
treat it as a beta test target rather than unattended daily-driver software.
None of the plugins has been submitted to, accepted into, or registered with
Noctalia's
built-in official or community catalogs. See each plugin README for its
supported behavior, requirements, and remaining test boundaries.

## License

MIT. See `LICENSE`.
