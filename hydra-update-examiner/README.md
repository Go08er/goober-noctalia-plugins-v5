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

- `service.luau` is a singleton that schedules refreshes and publishes status.
- `widget.luau` is a thin bar client watching the shared status channel.
- `panel.luau` is the native attached action surface opened by right click.
- `plugin.toml` generates native settings UI; there is no QML settings page.
- `scripts/hydra-channel-progress` is the request-budgeted shell backend. It
  reports facts and stable keys; the service builds all text from `translations/`.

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

After an update, restart Noctalia (or disable and enable the plugin) so the new
service code runs. Noctalia replaces the plugin's files in place but keeps the
running service on its old code; the helper, translations, widget and panel are
new at once. Until the restart, 0.4.3's parent-process watch, failure backoff
and queued Refresh are not active. Going back to 0.4.2 in place without a
restart is worse: the still-running 0.4.3 service passes an option the 0.4.2
helper cannot handle, so every check fails with "invalid JSON" until you
restart.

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

Both refresh IPC actions bypass the network-data TTLs and reread a finished
gate; `force-refresh` also bypasses the 30-second click cooldown. Scheduled
polls continue to use cache.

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

The pinned test source is stable Noctalia tag `v5.2.0`.
The manifest still targets plugin API level 15: API 14 provides
overridable widget gesture defaults, and API 15 provides the scoped
plugin-settings action used by the attached panel. Updating the test host does
not raise that minimum requirement. The port also needs these commands
on `PATH`:

- `bash`
- `curl` 8.4 or newer (needed to enforce the
  [response limit while streaming](https://curl.se/docs/manpage.html#--max-filesize))
- `jq`
- `perl`
- `grep`
- `awk`
- `sed`
- `head`
- `date`
- `cat`
- `flock`
- `mkdir`
- `mv`
- `rm`
- `timeout`
- `xdg-open` for the panel's Open Hydra action

On typical Linux systems, `head`, `date`, `cat`, `mkdir`, `mv`,
and `rm` are supplied by GNU coreutils. The `flock` command is supplied by
util-linux.

On NixOS, a minimal explicit addition for commonly missing tools is:

```nix
environment.systemPackages = with pkgs; [
  curl
  jq
  util-linux
  xdg-utils
];
```

The helper can be checked independently:

```bash
./scripts/hydra-channel-progress --channel nixos-unstable
python3 tests/test_request_budget.py
```

## Network behavior and limitations

The backend makes read-only public requests to `channels.nixos.org`,
`nix-channels.s3.amazonaws.com` for stable alias discovery, and
`hydra.nixos.org`. It uses Hydra JSON for build data and the compact HTML eval
list for candidate identity; Hydra's JSON eval list embeds millions of build
IDs and is not suitable for a 55-second widget backend. The eval page supplies
the grouped counts and revision in one response. Public services receive normal
connection metadata such as IP address and user agent. Every request's
User-Agent names the plugin and the repository URL:
`hydra-update-examiner/<version> (+https://github.com/Go08er/goober-noctalia-plugins-v5)`.
The version is read from the `plugin.toml` beside `scripts/` (the helper
follows a symbolic link to itself to find it). If that file cannot be read, or
its version line is not exactly `version = "x.y.z"`, the version is left out
rather than guessed: `hydra-update-examiner (+https://github.com/...)`. There is
no setting to turn the header off. It is fixed text plus that version and
carries no user data, but it goes to every host the helper contacts, redirect
targets included, so those operators can see the plugin, its version and the
author's repository.

There is a single in-process polling service and a click cooldown, measured on
a monotonic clock so that setting the clock back cannot extend it. A bounded,
single-entry cache and cross-process `flock` prevent overlapping helper
invocations from stampeding Hydra; each invocation reads the cache only while
holding the lock. The helper stops itself after 50 seconds, or sooner if the
Noctalia process that started it exits or dies. Disabling, reloading or
unloading the plugin does not stop it; it ends at its 50-second deadline. Its
requests stay in its process group, so the service's 55-second timeout also ends
any request in flight. Noctalia cannot cancel a running command when a plugin
unloads, so these limits end it instead.
Temporary Hydra outages keep the last known result visible with a stale age
when a cached result exists, or produce an error before the first successful
observation.
While polls keep failing, the automatic poll interval doubles with each
consecutive failure, up to one hour and never below the configured interval.
Only polls that Noctalia's timer starts count. These do not count when they
fail: the poll at startup, the poll a settings change starts (or re-runs), a
poll that was waiting for another to finish, and anything started by Refresh.
So after starting without a network, the first failed timer poll is the first
to count. When another session holds the cache lock (it is fetching), the
helper answers from the cache. If the cache is younger than a minute that is an
ordinary fresh result, so it counts as a success: another session has just
fetched successfully. If the cache is older, or there is none, the answer is
"Another refresh is already in progress" (stale or error), which says nothing
about Hydra and counts as neither a failure nor a success. A poll of any kind
that succeeds, or a settings change, returns the interval to the configured
one. Refresh itself is never delayed by this.

Requests and redirects are restricted to HTTPS, with a five-second connection
timeout and a 16 MiB response ceiling. Oversized or malformed responses,
including evaluation counts that are not decimal numbers of at most nine digits,
use the same failure handling as an unavailable endpoint.

The fixed-slot cache is
`$XDG_CACHE_HOME/hydra-update-examiner/state.json`, falling back to
`~/.cache/hydra-update-examiner/state.json`. Schema 3 has a 64 KiB ceiling on
both reads and writes and stores only the current configured channel. It is safe
to delete this file while troubleshooting; the helper recreates it atomically.
Older cache schemas are discarded once to remove potentially incorrect final
blocker counts. If the first fetch after upgrading is offline, HUE shows an
error until a new snapshot is available; plugin settings are not reset.

Discovery is cached for the configured channel. Normal TTLs are six hours for
the channel revision, one hour for candidate identity, one minute for eval
counts, two hours for gate status, and six hours for constituents. Once eval
progress reaches the configured close threshold (or a gate is blocked), gate
and constituent TTLs tighten to five and fifteen minutes. A changed gate also
refreshes constituents immediately. A passed terminal gate checks the channel
revision every minute, while paused candidates check for a replacement eval
every five minutes. Conditional validators are not assumed for Hydra's dynamic
responses. Stable aliases normally keep their resolved release indefinitely;
if the expected May/November release does not exist yet, the cached fallback is
marked provisional and discovery retries once per day until it appears.

Hydra can restart a finished build under the same ID, so a finished gate gets
up to three recheck attempts, 2, 4 and 8 hours apart; a failed attempt counts
too. If it is running again, its gate, blocker and eval counts are read at once. Blocker counts of a finished
gate are final only when a non-empty list was read after it finished. If they
cannot be fetched or validated, or the list is empty, known gate status remains
visible and the counts are retried at least fifteen minutes apart, at most three
times per gate. Refresh rereads a finished gate and its counts at any time.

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
