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
  app. It starts and keeps up the packaged `wall-in-one.service` systemd user
  unit, or, with an executable override, without `systemctl`, with no such
  unit, or with no user manager, prepares and validates a direct runtime. It runs `wall-in-one ctl <verb>` and
  republishes each atomic runtime snapshot on a shared state channel that every
  other entry reads.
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

The plugin starts the service when its singleton entry loads and keeps it up
(see [Keeping the service up](#keeping-the-service-up)). Without an explicit
executable override, the packaged systemd user unit owns its lifetime: the
plugin runs `systemctl --user start wall-in-one.service` only once systemd has
stopped trying. A masked unit is reported as turned off and one with a bad
setting as unavailable; neither is started. When the user manager cannot see
the unit at all (a Nix profile on a distribution that does not link the
package's `share/systemd/user` into systemd's search path, say), or there is
no user manager at all (no `$XDG_RUNTIME_DIR/systemd/private` socket, seen twice
more than 5 s apart), the service is started directly as below. A `systemctl`
that fails while that socket exists is treated as temporary: the panel says the
service is unavailable, it asks again every 2 s for about 30 s (15 tries) and
then every 5 minutes until `systemctl` answers, and nothing is started. The unit
is looked for again every 5 minutes, when a direct start fails, and after a
settings change; it is also read once, without starting anything, while a
directly started service runs. A running directly started service is never
touched when a unit appears; the unit is used the next time a start is needed.
An explicit executable override, a system without `systemctl`, no unit, or no
user manager, runs
`wall-in-one --service-startup-prepare` and `wall-in-one-service --check-config`
before starting `wall-in-one-service --wait-for-config` directly. An override
deliberately uses its sibling
runtime directly, even if a unit is installed; it does not start a potentially
different installed package. That detached runtime is not supervised by systemd.
Disabling the companion does not stop that runtime. Before an update, disable
its automatic launcher and shut it down with `wall-in-one ctl quit`; follow
the app's [restart checks](https://github.com/Go08er/wall-in-one/blob/main/docs/updating.md)
using the configured executable and the same XDG environment.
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

### Keeping the service up

When `ctl status` finds nothing listening, the companion asks systemd why
(`systemctl --user show wall-in-one.service`) and acts on the answer. The panel
shows a status line, never a Start button:

| Unit state | Panel says | The companion |
|---|---|---|
| starting, stopping, or restarting itself (`activating`, `auto-restart`) | Starting… | waits; systemd is on it |
| stopped or failed for any other reason | Restarting in 15 s… | starts it after 5 s, then 15 s, 60 s and every 5 minutes; a run of two minutes resets that |
| failed with exit 78 (configuration) in the runtime or its preflight | the error, with **Open Wall-in-One**; trying again in 5 min | starts it only every 5 minutes, since only the preflight's recompile can fix it |
| `start-limit-hit` | keeps stopping; trying again in 5 min | runs `systemctl --user reset-failed` and starts it, only every 5 minutes |
| not found, or no user manager socket (seen twice) | the first start is at once, then Restarting in 15 s… as above | starts the service directly, like a system without `systemctl`; looks for the unit again every 5 minutes |
| masked | turned off | nothing |

The unit restarts itself after crashes and gives up after five starts in 60
seconds. The companion never starts it while systemd is still trying, and its
own pacing allows at most three starts in any minute.

Before every start, the companion checks whether the app holds one of its
upgrade or migration locks: the runtime's singleton guard
(`$XDG_RUNTIME_DIR/wall-in-one-runtime.sock.lock`), the deployed-upgrade lock,
or the profile migration lock (both in `~/.local/state/wall-in-one/`). It reads
`/proc/locks` without taking a lock, as the app's own checks do. While a lock
is held, the panel says Wall-in-One is updating, nothing is started, and it
looks again every 5 seconds. If it cannot tell, it starts at most once every 5
minutes. These locks only cover the upgrade itself. Between stopping the service
for an update and the upgrade starting, nothing is held, so the companion would
start it again: follow the update guide and disable the companion first.

With an executable override, or without `systemctl`, the companion is the only
supervisor: it restarts the direct runtime on the same schedule, and a
preflight exit 78 is retried every 5 minutes.

**Open Wall-in-One** and the footer links run `wall-in-one ctl open <page>`,
which raises the running app on that page or starts it there. While a start is
settling, further requests wait and the last page is shown once, so a double
click never starts a second process.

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
- `stat` and `awk` (coreutils and any awk), which read the app's upgrade and
  migration locks from `/proc/locks` without taking them. Without them the
  companion cannot tell whether an upgrade is running and restarts the
  service only once every five minutes.
- Noctalia 5.2 or newer (plugin API 32). On an older host, the catalog's
  release row installs companion 0.1.3 (API 17) instead.

Companion **v0.3.1** is paired with application **v0.4.2** and works with
every application from **v0.4.0** on (Nix or Arch package), which reports its
own install kind. With application **0.3.x** the
companion finds the install by its files alone, and it still works with
application **v0.1.4**. A later
app can add the optional status fields listed under
[Status fields read when present](#status-fields-read-when-present); the
panel uses them when they appear. Install the app first, complete its normal
restart, then enable the companion; see the app's
[update guide](https://github.com/Go08er/wall-in-one/blob/main/docs/updating.md).

After updating the companion, restart Noctalia (or disable and enable the
plugin) so the new service code runs. Noctalia replaces the plugin's files in
place but keeps the running service on its old code until then, so with 0.3.1
the plain **Open Wall-in-One** link still opens the app's Store until the
restart.

Application v0.1.3 remains compatible: the companion recognizes its older status
timeout message. Updating both is recommended for the explicit temporary-status
exit code and the tested pairing.

Application v0.1.2 provides the base startup/health commands but lacks battery
support and the newer configuration-recovery fixes. Battery control requires
a running Rust service that accepts runtime configuration schema 5; schema 4
remains supported without the battery option. Status schema 2 alone does not
prove battery support.

When `systemctl` is available, the plugin starts and keeps up the app's
packaged user unit; on a systemd system where the user manager cannot see that
unit, it starts the service directly instead. An explicit executable override,
a system without `systemctl`, or no unit, uses the same
migration/validation preflight before starting a detached runtime. Startup
errors appear as a banner in the panel; use **Open Wall-in-One** to complete
configuration if no library is selected.

Install the app first. It ships two ways: the Nix flake, and an Arch Linux
package that installs `/usr/bin/wall-in-one`, `/usr/bin/wall-in-one-service`
and the user units. Install one of them, not both:

```console
$ nix profile install github:Go08er/wall-in-one
```

The panel shows which kind it found ("Installed with Nix" or "Installed as a
system package"). It looks for `wall-in-one` in the Nix profile locations
(`~/.nix-profile`, `~/.local/state/nix/profile`, `/etc/profiles/per-user/$USER`,
`/run/current-system/sw`, `/nix/var/nix/profiles/default`) and in `/usr/bin`.
It only checks that files exist and does not follow symlinks, so the location
decides. `/usr/local/bin` is not counted as a system location: distribution
packages never install there. If both a Nix and a system install exist, the
companion says so, names both paths in the panel (the bar says "Two installs"),
disables the controls, and starts or restarts nothing until you remove one; it
only reads status meanwhile. With exactly one install found, every command and
the direct start use that install's binaries, even when its directory is not on
the `PATH` Noctalia runs with. To use a build on `PATH` (or any other) instead
of the install found, set **Executable** to it. Setting **Executable** skips this
check, and also means a direct start instead of the `wall-in-one.service` user
unit, so disable that unit if it is enabled, or systemd and the companion may
both restart the service. The check runs at load, on a settings change, and
about every 3 minutes (about every minute during a conflict) on the service's
refresh ticks, so a little later when **Refresh seconds** is long; the panel's
Refresh button looks again at once.

A running application 0.4 also reports its own install kind (`nix`, `system`
or `source`, shown as "Development build"), and that is what the panel shows
while it runs; it never lifts the two-installs error, and if it differs from
the one install found, a quiet line says which install it is from and how
to restart it. The companion reads the unit once, without starting anything,
to know: `systemctl --user restart wall-in-one.service` when the user unit
runs it (the unit's file on a line of its own), or `wall-in-one ctl quit` when
it was started directly, after which the companion starts the installed one.
Until it knows, no command is named.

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
  Right-click one to play it on one display only, or open it in the app.
- **Right-click a display's name** on its card for that display's own
  actions: pause or resume, next, previous, random, **Resume schedule**, and
  open it in the app. Hovering a card, the header or a banner shows what a
  line can't hold, such as each display's reason when they differ.
- **Banners.** There is one per condition, each with one action:
  - a playback error or a failed command: **Open app**;
  - status unavailable: **Refresh**;
  - animations paused on battery: **Battery settings**;
  - wallpapers skipped after playback problems: **Review**.
- **Footer.** Library, Playlists, Schedule and Displays open the app on that
  page with `wall-in-one ctl open`.

Opening the panel only refreshes the status. The companion starts the service
when it loads and keeps it up. While it isn't running, the panel shows only
the header's status line (such as "Restarting in 15 s…" or "Updating…"), one
status card and the footer links. The transport and the playlists are hidden
because nothing in them can work, and there is never a Start button. When only
the app can fix the problem, such as a configuration the service rejects or a
status it can't read, the card has **Open Wall-in-One**. See
[Keeping the service up](#keeping-the-service-up).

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
  `PATH`. Setting it starts the service directly, not through the
  `wall-in-one.service` user unit (disable that unit), and skips the check for
  a Nix and a system install side by side.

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
app accepts. An entry ending in `:` advertises a family of pages, so
`playlist:` covers `playlist:frog-day`:

| Page | Opened by | Fallback |
|---|---|---|
| `library:problems` | **Review** on the skipped-wallpapers banner | `media` |
| `settings:battery` | **Battery settings** | `settings` |
| `settings:log` | **Open app** on an error banner | the main window |
| `playlist:<id>` (advertised as `playlist:`) | **Open in Wall-in-One** on a playlist's right-click menu | `playlists` |
| `displays:<connector>` (advertised as `displays:`) | **Open in Wall-in-One** on a display's right-click menu | `displays` |
