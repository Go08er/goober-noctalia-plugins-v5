# Hydra Update Examiner

Native Noctalia v5 port of the Hydra Update Examiner bar widget. It estimates
how close a NixOS or Nixpkgs channel is to publishing its next update.

## Plugin

| Field | Value |
| --- | --- |
| ID | `goober/hydra-update-examiner` |
| Entries | Bar widget: `hydra`; actions panel: `actions`; service: `status` |

The singleton service polls Hydra once for all widget placements. Channel,
refresh, and threshold controls are plugin-wide; text, colors, glyphs, and
gesture bindings belong to each bar placement.

## What it does

The plugin checks public NixOS channel and Hydra endpoints. It displays a
readiness score in the bar and switches to `Launched` when the latest visible
evaluation revision matches the published channel revision.

The score combines:

- Candidate evaluation progress.
- Channel-gate status, such as `tested` or `unstable`.
- Failed and pending gate constituent builds.
- The published revision from `channels.nixos.org`.

This is a heuristic. Hydra does not publish a single authoritative estimate of
when a channel will advance.

## v5 architecture

- `service.luau` is a singleton that decides when to check, keeps the last
  answer, and publishes one status for everything else.
- `lib/hydra.luau` makes the requests, reads the answers and scores them. It
  reports facts and stable keys; the service builds all text from
  `translations/`.
- `widget.luau` is a thin bar client watching the shared status channel.
- `panel.luau` is the native attached action surface opened by right click.
- `plugin.toml` generates native settings UI; there is no QML settings page.

Everything runs inside Noctalia: a check starts no processes.

One service feeds every widget placement, avoiding duplicate requests when the
widget appears on multiple bars or monitors. Failed refreshes retain the last
successful result and Hydra link in shared state, expose last-known details in
the widget tooltip, mark the current result stale, and render `ERR` with the
configured blocked/error presentation.

## Usage

Add the published repository as a custom Noctalia v5 Git source, then enable
the plugin:

```bash
noctalia msg plugins source add goober-v5 git https://github.com/Go08er/goober-noctalia-plugins-v5
noctalia msg plugins enable goober/hydra-update-examiner
noctalia msg plugins list
```

Then add `goober/hydra-update-examiner:hydra` through the bar widget picker.
The equivalent graphical flow is **Settings** → **Plugins** → add source:
choose **Git**, name it `goober-v5`, enter
<https://github.com/Go08er/goober-noctalia-plugins-v5>, and enable
`goober/hydra-update-examiner` after the source loads.

For a declarative configuration, the relevant shape is:

```toml
[plugins]
enabled = ["goober/hydra-update-examiner"]
auto_update = "none"

[[plugins.source]]
name = "goober-v5"
kind = "git"
location = "https://github.com/Go08er/goober-noctalia-plugins-v5"
enabled = true

[widget.hydra-readiness]
type = "goober/hydra-update-examiner:hydra"
display_mode = "on_hover"
running_glyph = "server-bolt"

[plugin_settings."goober/hydra-update-examiner"]
refresh_interval_minutes = 60
```

Add `hydra-readiness` to the desired bar section using your existing bar
configuration. Retain any other `[[plugins.source]]` entries you use when
managing the configuration declaratively.

`plugins.auto_update` is a global setting, not an HUE-only preference. Set it
to `"all"` only if you explicitly want automatic updates for enabled Git sources,
including other plugins. App-dependent plugins such as Wall-in-One still need
compatible app and companion versions.

Refresh the Git source with the Settings source refresh control or:

```bash
noctalia msg plugins update goober-v5
```

After an update, restart Noctalia (or disable and enable the plugin). Noctalia
replaces the plugin's files in place but keeps the running service on its old
code, and a 0.4.3 service looks for a helper script that 0.5.0 no longer has:
until the restart, every check says that the helper is missing.

To stop using HUE, disable just this plugin:

```bash
noctalia msg plugins disable goober/hydra-update-examiner
```

Keep the `goober-v5` source if you use the Wall-in-One companion or any other
plugin from it. Removing the source removes its managed checkout and makes
all of its plugins unavailable, not just HUE. Only if you no longer use any of
them, disable the remaining plugins first, then optionally remove the source:

```bash
noctalia msg plugins source remove goober-v5
```

For development, clone the repository and use its root as a path source instead:

```bash
noctalia msg plugins source add goober-v5-dev path /absolute/path/to/goober-noctalia-plugins-v5
noctalia msg plugins enable goober/hydra-update-examiner
```

Do not use `hydra-update-examiner/` itself as the path source: Noctalia expects
the source root containing `catalog.toml`.

## Controls and IPC

- Left click: refresh, subject to a 30-second cooldown. A Refresh pressed while
  a poll is already running (and more than 30 seconds into it) is not dropped:
  it runs once, bypassing the caches, when that poll ends. Two exceptions: a
  click inside the cooldown is refused, as it would be when idle, and a click
  while the running poll is itself a Refresh with the same settings is covered
  by it and does not start another. After a settings change (another channel,
  say), the running Refresh is for the old settings, so the click is kept and
  the poll for the new settings bypasses the caches too.
- Right click: open the native actions panel, with Refresh, Open Hydra, Polling
  settings, and Documentation commands.
- Middle click: use Noctalia's built-in binding to open this placement's widget
  settings.

Left and right are native plugin action defaults, while middle is Noctalia's
host default. All three are visible and independently overridable in this
placement's **Actions** section.

The singleton service can also be driven directly:

```bash
noctalia msg plugin goober/hydra-update-examiner:status all refresh
noctalia msg plugin goober/hydra-update-examiner:status all force-refresh
noctalia msg plugin goober/hydra-update-examiner:status all open
```

Both refresh IPC actions ignore the ages below and look at a finished gate
again; `force-refresh` also bypasses the 30-second click cooldown. Scheduled
checks keep to the ages.

The actions panel is also addressable for testing or automation:

```bash
noctalia msg panel-toggle goober/hydra-update-examiner:actions
noctalia msg plugin goober/hydra-update-examiner:actions all documentation
```

## Settings

Hydra follows Noctalia v5's two settings scopes instead of duplicating the same
controls in both menus.

Open the plugin's gear under **Settings** → **Plugins**, or choose **Polling
settings** in the right-click panel, for the four values owned by the singleton
service:

| Setting | Type | Default | Description |
| --- | --- | --- | --- |
| `channel_preset` | `select` | `nixos-unstable` | Selects a supported NixOS or Nixpkgs channel, or exposes `custom_channel`. |
| `custom_channel` | `string` | empty | Exact supported channel name used only when `channel_preset` is `custom`; this is not an arbitrary Hydra URL. |
| `refresh_interval_minutes` | `int` | `60` | Poll interval in minutes, from 1 through 1440. An interval under an hour doubles while checks keep failing, up to an hour (see [Network behavior and limitations](#network-behavior-and-limitations)); at 60 minutes or more the wait never grows. A settings change or a successful Refresh returns to this interval. |
| `close_threshold` | `int` | `90` | Readiness percentage, from 1 through 100, at which the close state begins. |

### Widget appearance and glyph picker

Middle-click a Hydra widget to open that placement's settings. If its normal
middle-click binding was changed, open the widget's gear under **Settings** →
**Bar**. All presentation controls are together there:

| Setting | Type | Default | Description |
| --- | --- | --- | --- |
| `display_mode` | `select` | `always` | `on_hover`, `always`, or `icon_only` readiness text for this placement. |
| `running_color` | `color` | `secondary` | Normal-progress color for this placement. |
| `stalled_color` | `color` | `error` | Blocked, stale, or error color for this placement. |
| `close_color` | `color` | `tertiary` | Near-readiness color for this placement. |
| `launched_color` | `color` | `primary` | Publication color for this placement. |
| `running_glyph` | `glyph` | `server-bolt` | Normal-progress glyph selected with the adjacent picker button. |
| `stalled_glyph` | `glyph` | `server-off` | Blocked, stale, or error glyph selected with the adjacent picker button. |
| `close_glyph` | `glyph` | `server-spark` | Near-readiness glyph selected with the adjacent picker button. |
| `launched_glyph` | `glyph` | `rocket` | Publication glyph selected with the adjacent picker button. |

Press the button adjacent to a glyph field to open Noctalia's searchable
**Pick a Glyph** menu. The picker is not arbitrarily restricted by Hydra:
Noctalia v5 currently attaches it to widget-scoped glyph controls, while a
root plugin `glyph` setting renders as a text field. Keeping glyphs here gives
the complete native picker and lets two Hydra placements deliberately look
different.

Click, scroll, and thumb-button bindings are also per placement in the same
widget editor. This is the v5 convention: service configuration is shared by
the plugin, while presentation and gestures describe a particular bar widget.

Noctalia sends pointer enter/leave events to the widget, so `on_hover` behaves
like v4: the glyph remains visible and the readiness text expands only while
the pointer is over the widget.

### Migrating v4 appearance

Noctalia cannot import the old values automatically because v4 used a different
plugin ID, settings store, and camelCase key names. Re-enter appearance values
in each widget's settings using this mapping:

| v4 key | v5 target |
| --- | --- |
| `percentDisplayMode` | Widget `display_mode` (`onhover` → `on_hover`, `alwaysShow` → `always`, `alwaysHide` → `icon_only`) |
| `runningColor` | Widget `running_color` |
| `stalledColor` | Widget `stalled_color` |
| `closeColor` | Widget `close_color` |
| `launchedColor` | Widget `launched_color` |
| `runningIcon` | Widget `running_glyph`, selected with the native picker |
| `stalledIcon` | Widget `stalled_glyph`, selected with the native picker |
| `closeIcon` | Widget `close_glyph`, selected with the native picker |
| `launchedIcon` | Widget `launched_glyph`, selected with the native picker |

V0.4.0 removes the temporary `shared_*` appearance settings and the two
inheritance switches from v0.2/v0.3. Existing local `display_mode`, color, and
glyph values remain the active widget settings; obsolete shared keys can be
deleted from handwritten configuration.

## Supported channels

| Channel | Hydra jobset | Gate job |
| --- | --- | --- |
| `nixos-unstable` | `nixos:unstable` | `tested` |
| `nixos-unstable-small` | `nixos:unstable-small` | `tested` |
| `nixos-stable` | Current supported `nixos-YY.MM` | `tested` |
| `nixos-stable-small` | Current supported `nixos-YY.MM-small` | `tested` |
| `nixos-YY.MM` | `nixos:release-YY.MM` | `tested` |
| `nixos-YY.MM-small` | `nixos:release-YY.MM-small` | `tested` |
| `nixpkgs-unstable` | `nixpkgs:unstable` | `unstable` |

The exact-channel field is not a generic third-party Hydra URL. It accepts only
the public NixOS/Nixpkgs channels mapped by the backend.

## Requirements

Noctalia with plugin API level 22 (`v5.0.0-beta.8`) or newer, for Luau modules.
Older hosts keep HUE 0.4.3. The only command it needs is `xdg-open`, for **Open
Hydra** and **Documentation**.

Run the tests, which never contact Hydra, with:

```bash
python3 tests/test_hydra.py
```

## Network behavior and limitations

HUE makes read-only public requests to `channels.nixos.org` (which redirects to
`releases.nixos.org`) and `hydra.nixos.org`, over HTTPS, one after the other. A
full check is four requests and about 200 KB:

| Request | Gives | Asked again after |
| --- | --- | --- |
| The channel's `git-revision` | The published revision | 6 hours; 1 minute while a passed evaluation waits to be published |
| The jobset's evaluation list (30 KB) | The newest evaluation, its revision and its job counts | 1 minute; 5 minutes once it is published or its gate has finished |
| The gate job | Whether the gate waits, runs, passed or failed | 2 hours; 5 minutes near the end |
| The gate's constituents | Which builds failed or still wait | 6 hours; 15 minutes near the end; at once when the gate changes |

"Near the end" means that finished jobs have reached the close threshold, or
that the gate has failed. A published evaluation needs no gate requests. These
ages are the least time between two requests, not a schedule: HUE checks once
per refresh interval. **Refresh** ignores the ages, but not the 30-second click
cooldown.

Pending jobs are the ones Hydra lists as queued. Up to 0.4.3 HUE also counted
every job that is new in an evaluation as pending, finished or not.

Hydra can restart a finished build under the same number, so a finished gate is
looked at again 2, 4 and 8 hours later. If its constituents cannot be read, they
are asked for three times, at least 15 minutes apart.

`nixos-stable` and `nixos-stable-small` mean the newest May or November release.
Until that release exists, the one before it stands in and HUE looks again once
a day.

When Hydra cannot be reached, the last answer stays visible with its age, and
the interval doubles with each automatic check that fails, up to an hour and
never below the one you chose. Checks at startup, after a settings change or
from **Refresh** do not lengthen it, and any check that succeeds resets it.

Every request names the plugin, its version and this repository:
`hydra-update-examiner/<version> (+https://github.com/Go08er/goober-noctalia-plugins-v5)`,
so the operators can tell its requests apart and reach the author. It carries no
user data, and there is no setting to turn it off. The servers also see your IP
address, as with any request.

The last answer is kept in `state.json` in the plugin's own data folder
(`~/.local/state/noctalia/plugins/data/goober/hydra-update-examiner/`), so a
restarted Noctalia shows it at once. It is safe to delete. HUE 0.4.3 and older
used `~/.cache/hydra-update-examiner/`, which can be deleted as well. Two
Noctalia sessions each keep their own answer and check on their own.

## Development note

The v5 port was prepared with OpenAI Codex assistance. It is available as a
standalone custom Git source and has not been submitted to an upstream
Noctalia catalog. The native beta.7/API 15 integration gate passed on
2026-07-31, including shared and local presentation, hover rendering, the
attached panel, its documentation and scoped-settings actions, hot reload, and
clean shutdown. The v0.3.0 harness additionally captures the widget settings
surface and opens Noctalia's native searchable **Pick a Glyph** menu. V0.4.0
streamlined the settings scopes; the request-budget refactor retains that
presentation while replacing the backend polling lifecycle.

## License

MIT. See `LICENSE`.
