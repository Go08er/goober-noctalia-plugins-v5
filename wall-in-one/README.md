# Wall-in-One

> [!WARNING]
> **Pre-alpha — in testing.** Automated checks cover the control contract,
> but desktop compatibility and settings may still change. It also
> requires the [Wall-in-One](https://github.com/Go08er/wall-in-one) app, which
> is itself pre-alpha — this plugin is only ever as ready as that is.

The player bar of the
[Wall-in-One](https://github.com/Go08er/wall-in-one) wallpaper manager,
unfolded into a Noctalia bar panel: what each display shows and why, playback,
and playlists. All of the wallpaper logic lives in that standalone GTK4
application; this plugin is a thin client that drives it through
`wall-in-one ctl`, which routes commands to the app's two local sockets.
Nothing here downloads, decodes, or renders anything.

## Plugin

Plugin id `goober/wall-in-one`, with three entries:

- `control` — the singleton service. It is the only thing that talks to the
  app, preferring the packaged `wall-in-one.service` systemd user unit and
  preparing and validating a direct runtime when the unit is absent, running
  `wall-in-one ctl <verb>`, and republishing each atomic runtime snapshot on a
  shared state channel that every other entry reads.
- `wall-in-one` — the bar widget. It shows the wallpaper's name; clicks open
  the panel.
- `controls` — the controls panel: one card per display, playback for all
  displays or one, playlists, and links into the app. Open it from anywhere
  with `noctalia msg panel-toggle goober/wall-in-one:controls`.

The plugin deliberately chooses the **minimal** side of “minimal or fully
configurable.” It does not hide playback commands behind middle-click, wheel,
or mouse-button gestures, and it does not duplicate the application's
playlist, schedule, display, or color editors. The panel keeps only the
decisions that make sense from the bar: what plays, on which display, and
whether it follows the schedule. Everything else opens the app on the right
page.

The default left and right click actions open the panel.

### How it talks to the app

There are deliberately two sockets. The always-on Rust service owns
`$XDG_RUNTIME_DIR/wall-in-one-runtime.sock`; runtime commands and its atomic
JSON `status` snapshot live there. The GTK authoring app owns
`$XDG_RUNTIME_DIR/wall-in-one.sock` while its window process is running. The
plugin does not implement either line protocol: `wall-in-one ctl` routes each
verb to its owner, and every plugin action is one asynchronous `ctl` invocation.

One runtime `status` reply carries playback state plus the playlist and
per-display inventory. The panel never calls nonexistent runtime `playlists`,
`schedule`, or `displays` listing verbs and does not need the GTK app to be
running. Actions for one display use `wall-in-one ctl on <connector> <verb>`.

The plugin starts the service when its singleton entry loads. Without an
explicit executable override, if the packaged
systemd user unit is available, `systemctl --user start wall-in-one.service`
owns its lifetime. When the unit is absent, the plugin runs
`wall-in-one --service-startup-prepare` and `wall-in-one-service --check-config`
before starting `wall-in-one-service --wait-for-config` directly. A failed,
masked, or still-starting unit is reported; it does not trigger a competing
detached process. An explicit executable override deliberately uses its sibling
runtime directly, even if a unit is installed; it does not start a potentially
different installed package. That detached runtime is not supervised by systemd.
The older Python
`wall-in-one --service` compatibility process cannot provide the atomic
inventory and is no longer launched by this plugin. The window is only
configuration: launching plain `wall-in-one` later attaches to the existing
application instance, and closing it leaves the Rust service running.

`ctl` exits 3 immediately when nothing is listening, so a readiness probe
against a dead socket costs one failed `connect(2)`. Captured calls remain
serialized and carry a 55-second callback timeout. This covers the app's
45-second synchronous runtime-action bound (including a three-display helper
handover) while staying below Noctalia's 60-second callback clamp. Startup
readiness polling runs at 250 ms for at most 60 seconds, with serialized
six-second status callbacks, and never becomes the resting poll rate. A status
timeout during startup keeps waiting within that deadline; a migration or
validation failure still stops startup. Outside startup, an unavailable status
is shown explicitly with last-known information until a new reply arrives.
Timed-out wallpaper changes are not automatically repeated.

Status snapshots must use the app's status schema version 2. A visible
session-only crash/quarantine report triggers one serialized
`--sync-runtime-health` hand-off. This is redundant but safe with the packaged
systemd timer, and attempts durable quarantine for the direct-runtime fallback.
Failed saves are logged without clearing runtime state. Unchanged reports retry
after five minutes; a changed report set or runtime/configuration generation can
retry sooner.

## Requirements

- `wall-in-one` — the application itself
  ([Go08er/wall-in-one](https://github.com/Go08er/wall-in-one)), on `PATH`.
  Its package must include both `wall-in-one` and `wall-in-one-service`; this
  plugin needs the GTK command for configuration and the Rust command for
  runtime control.
  It requires status schema 2, the `--service-startup-prepare` and
  `--sync-runtime-health` commands, and matching executables from the same
  package. Earlier status-schema-1 app builds are incompatible; follow the app's
  [migration guide](https://github.com/Go08er/wall-in-one/blob/main/docs/migrating.md)
  before enabling this companion.
- Noctalia 5.2 or newer (plugin API 32). On an older host, the catalog's
  release row installs companion 0.1.3 (API 17) instead.

Companion **v0.2.0** works with application **v0.1.4** as released. A later
app can add the optional status fields listed under
[Status fields read when present](#status-fields-read-when-present); the
panel uses them when they appear. Install the app first, complete its normal
restart, then enable the companion; see the app's
[update guide](https://github.com/Go08er/wall-in-one/blob/main/docs/updating.md).

Application v0.1.3 remains compatible: the companion recognizes its older status
timeout message. Updating both is recommended for the explicit temporary-status
exit code and the tested pairing.

Application v0.1.2 provides the base startup/health commands but lacks battery
support and the newer configuration-recovery fixes. Battery control requires
a running Rust service that accepts runtime configuration schema 5; schema 4
remains supported without the battery option. Status schema 2 alone does not
prove battery support.

When `systemctl` is available, the plugin uses it to prefer the app's packaged
user unit. It is optional when no user unit is installed. A missing unit or an
explicit executable override uses the same migration/validation preflight
before starting a detached runtime. Startup errors appear as a banner in the
panel; use **Open Wall-in-One** to complete configuration if no library is
selected.

Install the app first. It is a Nix flake:

```console
$ nix profile install github:Go08er/wall-in-one
```

Its own README covers `nix run`, using it as a flake input, and what the
package brings with it (mpvpaper, ffmpeg, and linux-wallpaperengine). If the
binary ends up somewhere that is not on `PATH` — a checkout's
`result/bin/wall-in-one`, say — set the
**Executable** path in this plugin's settings instead of putting it on `PATH`.

## Usage

Place the **Wall-in-One** widget on a bar. Its text is the wallpaper on
screen, such as "Lily pond", or "Lily pond and Rainy window" when two displays
differ. It shows `Starting…` while the service comes up. Either click opens
the controls panel; no other gesture changes wallpaper state.

| gesture | action |
|---|---|
| left click | open the controls panel |
| right click | open the controls panel |

The panel is the app's player bar, unfolded, and uses the same words:

- **Displays.** Each display has a card with its picture, the wallpaper's name
  and why it is playing: "Frog day · from schedule", "Frog night · your pick",
  "this display's playlist", or "nothing scheduled". In mirrored mode a single
  card stands for **All displays**. A display that is playing your pick has
  **Resume schedule** on its card. The header repeats the shared reason, or
  reads "Different on each display".
- **Scope.** When displays run separately, choose **All displays** or one
  display, or click its card. The transport and the playlists then act on that
  display through `wall-in-one ctl on <connector> <verb>`. All displays use
  the plain verb.
- **Transport.** Shuffle, previous, play or pause, next, and change wallpaper
  automatically. Play and pause are always explicit, so displays in different
  states never flip into each other's. **⋯** holds Random wallpaper and Stop
  animation (keep still). While a session override is in force it also offers
  Use the app's rotation settings (`cycle default` and `shuffle default`).
- **Playlists.** Choosing one sends `playlist-use <id>` for the chosen scope.
  Playlists on screen are highlighted, with the displays they are on.
- **Banners.** There is one per condition, each with one action:
  - the service isn't running: **Start**;
  - a start or control call failed: **Try again**;
  - a playback error: **Open app**;
  - status unavailable: **Refresh**;
  - animations paused on battery: **Battery settings**;
  - wallpapers skipped after playback problems: **Review**.
- **Footer.** Library, Playlists, Schedule and Displays open the app on that
  page with `wall-in-one ctl open`.

Opening the panel only refreshes the status. **Start** starts a stopped
service, as does the play button, which then reads "Start the wallpaper
service". Looking never starts it. The plugin still starts the service when it
loads.

When the app's **Stop animations on battery** option is enabled, a banner says
so. It does not change your chosen playlist, manual playback state, or
schedule. If power status becomes unavailable while the restriction is held,
the banner says so instead of claiming that AC power has returned.

Editing playlists, schedules, display assignments and colors stays in the
app. The panel shows no palette or colors.

### Colour sync

The app installs the Noctalia user template that renders its live 72-token
palette. The Luau host API can read configuration but not write it, so the
template and its registration both belong to the app:

```
wall-in-one --install-theme-template
noctalia msg templates-apply
```

That writes a `[theme.templates.user.wall-in-one]` block into Noctalia's
`settings.toml` and points it at the app's installed template. Palette updates
are event-driven: after rendering, Noctalia runs the block's `post_hook` to
reload the app's colours; the app also watches the rendered file.

Registration and output checks cannot prove that a palette change within the
same light/dark mode rendered successfully. If colours stop matching, inspect
the template status and resolved palette, then reapply templates:

```
wall-in-one --theme-status
wall-in-one --print-palette
noctalia msg templates-apply
```

See the app's [colour-sync states](https://github.com/Go08er/wall-in-one#colour-sync)
for the live template, generated approximation and fallback distinction.
To remove the template registration:

```
wall-in-one --uninstall-theme-template
```

## Settings

Plugin settings, owned by the singleton service:

- **Refresh seconds** — how often the service asks the app for its state.
  Default 15, range 5–300. This is the only polling the plugin does.
- **Executable** (advanced) — full path to `wall-in-one`. Empty means use
  `PATH`.

Widget settings, per bar placement:

- **Wallpaper name** — always, on hover, or never.
- **Running / not-running glyph** — the icon for each state.
- **Running / not-running color** — the colour for each state.

## Status fields read when present

The panel works with the app's status schema 2 as released. A later app can
improve it by adding these optional fields to `wall-in-one ctl status`.
`status_version` stays 2: every field is additive, and leaving one out keeps
today's behavior.

| Field | Type | Used for | Without it |
|---|---|---|---|
| `displays[].entry_name` | string | the wallpaper's name on its card and in the bar | the still's file name without its extension and `-still` suffix; a generated `video-<hash>` still has no name, so the playlist name is shown |
| `displays[].thumbnail` | absolute path to a small image, about 192×108 | the card's picture | the full-size still |
| `displays[].until` | string, local `HH:MM` | "from schedule until 18:00" | no end time |
| `displays[].next_change_in_s` | integer seconds | "Next in 12 min", aged between polls | no countdown |
| `playlists[].cover_thumbnails` | up to four absolute paths; the first is shown | playlist covers | a playlist icon |
| `open_pages` | list of strings | deeper `ctl open` pages | today's pages |

`until` is shown for every reason except your pick. "Not changing" is shown
whenever automatic changes are off, with or without `next_change_in_s`.

The panel only sends these `open_pages` entries. Each has a fallback every
app accepts:

| Page | Opened by | Fallback |
|---|---|---|
| `library:problems` | **Review** on the skipped-wallpapers banner | `browse` |
| `settings:battery` | **Battery settings** | `settings` |
| `settings:log` | **Open app** on an error banner | the main window |
