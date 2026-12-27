# Changelog

All notable staging changes will be recorded here.

## 2026-12-27 — HUE 0.5.2

### Hydra Update Examiner 0.5.2

- Because Hydra reuses nearly all builds from the round before (about 160,000
  on NixOS unstable), the **Non-blocking** bar used to start almost full and
  hardly move. Now a bar stands for at most 5,000 builds: at its start with
  5,000 or more left, 80 % full with 1,000 left, full with none left.
  **Blocking** has far fewer builds, so its bar stays as it was.
- A new plugin setting, **Builds per bar**, controls that number (from 500 to
  250,000, default 5,000). Set it above the total (about 160,000 for NixOS
  unstable) to get the old view of all builds.
- In the panel, **Non-blocking** now shows only how many builds are left (for
  example *1,000 left*), because *156,800 of 157,800* wouldn't fit a bar that
  is 80 % full. The full numbers are still in the bar widget's tooltip. With
  **Builds per bar** above the total, both numbers show as before.
- **Nearly done at** (default 90) now measures the whole round the same way as
  a bar: at 90 and 5,000, the widget takes its "nearly done" color and glyph
  once 500 or fewer builds are left overall, instead of almost from the start.
  How often HUE asks Hydra about the blockers hasn't changed: still more often
  once this percentage of all builds is finished.
- Bars now jump back at once and glide forward only, both when Hydra begins a
  new round of builds and when the bar widget switches from the blockers to
  the non-blocking builds. Once all blockers pass, the widget's bar can drop
  back to its start while thousands of non-blocking builds remain, even though
  the update is closer.
- **Non-blocking** no longer shows *all finished* with a check mark while some
  of its builds are still running. Before, when blockers finished between
  checks, those old numbers could make **Non-blocking** look done and then
  drop back; now it stays at *1 left* until both counts are checked again and
  none of its builds remain.

## 2026-12-22 — HUE 0.5.1

### Hydra Update Examiner 0.5.1

- When Noctalia updates HUE while it runs, the new version now starts at once.
  With 0.5.0, Noctalia kept the old one, and the panel and bar said *Checking*
  for good. Your settings, the last answer and the place in the bar stay. If
  you are stuck on 0.5.0, update to 0.5.1. Nothing else is needed.
- **Update**, **Clean** and **Optimize** now run in your own shell, so your
  aliases and functions work as in your terminal. One switch, **Run commands
  in my shell**, on by default, turns this off for all three: then `sh` runs
  each command exactly as written, as in 0.5.0.
- A command written for `sh` can fail in your shell, for example `for … do`
  in fish. If a command worked in 0.5.0 and doesn't now, turn the switch off.
- What your `~/.bashrc` (or `~/.zshrc`, `config.fish`) prints now comes before
  each command. `bash -ic 'my-alias'` keeps working but is no longer needed;
  with it, that text comes twice.
- When HUE needs a restart, the panel and the tooltip say so: *HUE needs a
  restart. Turn it off and on under Plugins, or restart Noctalia.*
- A command that isn't found is said in words, with the setting to check:
  *A command wasn't found. Check "Update command" in HUE's settings.*
- Closing the terminal window ends the command that runs, and a click then
  opens a new window. To stop every step for sure, press Ctrl+C first.

## 2026-12-22 — HUE 0.5.0

### Hydra Update Examiner 0.5.0

- A new panel answers "can I update yet?" in its title: *Up to date*,
  *15 blockers to go*, *Blockers passed*, *Update ready*, *A blocker failed* or
  *Can't reach Hydra*. Two bars show the **Blocking** builds (the channel can't
  move before all of them pass) and the **Non-blocking** ones.
- *Update ready* appears only when the channel is newer than the newest
  installed NixOS version, read from
  `/nix/var/nix/profiles/system/nixos-version`. It is right after a rebuild
  without a restart too.
- **Update**, **Clean** and **Optimize** buttons run your own commands (new
  settings `update_command`, `clean_command`, `optimize_command`). A terminal
  shows the command and runs it only after Enter, then keeps the result until
  Enter. A second click while it is open starts nothing. Without an update
  command, Update opens the settings.
- The bar widget shows a small bar and how many builds are left ("15",
  "6.2k"), a download icon when an update is ready, a warning when a blocker
  failed and a crossed-out cloud when Hydra can't be reached. Both left and
  right click open the panel; left click used to check again.
- New default colors (`primary`, and `error` when a blocker failed) and glyphs
  (`download`, `alert-circle`, the other two empty). Values already set keep
  working.
- Removed: the readiness score, "Launched", "ERR", the Documentation button
  and its command `noctalia msg plugin goober/hydra-update-examiner:actions all
  documentation`. `refresh`, `force-refresh` and `open` stay.
- Check Hydra from inside Noctalia. The bash helper is gone, and with it the
  172 programs and about 0.4 seconds of processor time of every full check;
  now none and about 0.01 seconds. HUE no longer needs `bash`, `curl`, `jq`,
  `perl`, `flock` or the other commands; only `xdg-open` is left.
- A full check is four requests and 212 KB instead of five and 962 KB.
- After a failed check, HUE tries again in 2 minutes, then 4, 8, 16 and 32,
  then every hour (or at the chosen interval, if that is longer). That covers a
  login before the network is up. Check again works at once after a failed
  check and doesn't lengthen the wait.
- A release that doesn't exist (yet), for example a mistyped one, shows *No
  such channel* instead of *Can't reach Hydra*.
- Show the last answer at once after Noctalia restarts. It is kept in the
  plugin's data folder; the old `~/.cache/hydra-update-examiner/` can be
  deleted.
- Require plugin API 22 (`v5.0.0-beta.8`), for Luau modules. Older hosts keep
  0.4.3. Tested on 5.0.0-beta.8, 5.2.0 and 5.8.0.
- After updating in place, restart Noctalia (or disable and enable the plugin).
  Until then the old service looks for the helper and every check fails.

## 2026-11-10 — HUE 0.4.3 and Wall-in-One companion 0.3.1

### Hydra Update Examiner 0.4.3

- Stop the helper when Noctalia exits or dies. The helper's own parent is the
  `timeout` wrapper, which outlives Noctalia, so 0.4.2's "or when the service
  that started it exits" never happened. The service now passes its
  process id (Noctalia's), and the helper watches that process as well.
  Disabling, reloading or unloading the plugin still leaves a running helper
  to its 50-second deadline.
- Send a User-Agent naming the plugin, its version and this repository, for
  example `hydra-update-examiner/0.4.3
  (+https://github.com/Go08er/goober-noctalia-plugins-v5)`, so the operators of
  Hydra and the channel servers can tell its requests apart and reach the
  author. The version comes from the plugin's `plugin.toml`; without a
  readable one it is left out. There is no setting to turn the header off, and
  it also goes to redirect targets.
- Back off after failed automatic checks. Each failure in a row doubles the
  wait, up to one hour and never shorter than the configured interval; a
  success or a settings change returns to the interval. Only polls started
  by Noctalia's timer count. The startup poll, the poll a settings change
  starts, a poll that waited for another to finish and anything started by
  Refresh never count when they fail, though a success of any of them still
  returns to the interval. While another session holds the cache lock, a poll
  that gets a fresh cached result (under a minute old) counts as a success,
  and one that gets only "Another refresh is already in progress" counts as
  neither. Refresh itself is never delayed. With the default
  60-minute interval nothing changes. The interval setting's description and
  the README say that intervals under an hour double while checks keep
  failing.
- A Refresh pressed while a poll is running is queued and runs once when that
  poll ends, instead of being dropped. The 30-second click cooldown still
  applies (a click inside it is refused), and a click while the running poll
  is itself a Refresh with the same settings is covered by it. After a
  settings change the click is kept, so the poll for the new settings
  bypasses the caches too.
- Drop `tr` from the dependencies: nothing used it.
- After updating in place, restart Noctalia (or disable and enable the plugin).
  Noctalia replaces the plugin's files but keeps the running service on its
  old code, so until then the parent-process watch, the failure backoff and the
  queued Refresh above are not active (the helper, translations, widget and
  panel are new at once). Going back to 0.4.2 in place without a restart makes
  every check fail with "invalid JSON": the still-running 0.4.3 service passes
  `--parent-pid`, which the 0.4.2 helper cannot handle. Noctalia 5.4.1 offers
  a service no way to reload itself, so this is documented, not worked around.
- Correct the 0.4.2 notes below, which overstated two things. They said "A
  timeout or plugin unload can no longer leave a request running or the cache
  locked". For a timeout that held in effect: the helper's 50-second deadline
  and the 55-second `timeout` end it and free the lock before Noctalia's
  60-second callback timeout fires. Only the unload half was overstated:
  Noctalia cannot cancel a running command, so an unload never ended a
  request, and only those deadlines do. And the helper did not stop "or when
  the service that started it exits" in 0.4.2; that is the first item of this
  entry. The 0.4.2 entry itself is left as it was published.

### Wall-in-One companion 0.3.1

- The panel's **Library** link, **Review** on the skipped-wallpapers banner
  and plain **Open Wall-in-One** opened the app's Store. They now open its
  Library (the `media` page, which every supported app accepts). After an
  in-place update, restart Noctalia (or disable and enable the plugin): until
  then the running service is the old one and plain **Open Wall-in-One** still
  opens the Store.

## 2026-10-19 — Wall-in-One companion 0.3.0

### Wall-in-One companion 0.3.0

Pairs with Wall-in-One 0.4.0, which ships as a Nix package and as an Arch
Linux package (`/usr/bin/wall-in-one`, `/usr/bin/wall-in-one-service`, user
units in `/usr/lib/systemd/user/`). Starting and keeping the service up work
the same for both.

- The companion now tells the two apart and shows which one is installed
  ("Installed with Nix" or "Installed as a system package") as a quiet line
  under the panel's footer links. It is also published as `installKind`
  ("nix", "system" or "unknown"). It looks for `wall-in-one` in the Nix profile
  locations and in `/usr/bin`, only by checking that the files exist.
  `/usr/local/bin` does not count as a system package (distributions never
  install there; a link into a Nix profile used to cause a false conflict).
  Several Nix profile links count as one Nix install. `LOGNAME` stands in for
  an unset `USER` when looking in `/etc/profiles/per-user`.
- Both installed on one machine is an error. The panel and the bar say
  "Wall-in-One is installed twice", the banner names both paths, the controls
  are disabled, and the companion starts and restarts nothing (a start in
  progress is stopped) and sends no commands except the read-only status.
  Remove one install, or set **Executable**. The companion notices about a
  minute later (a little more with a long refresh interval) and at once when
  you press Refresh.
- The **Executable** setting still overrides detection, and an override skips
  the check: you chose explicitly. It also means a direct start instead of
  the `wall-in-one.service` user unit, and the setting and the conflict text
  now say so: disable the unit if it is enabled.
- The look-up runs at load, when settings change, and about every 3 minutes
  (every minute during a conflict) on the service's refresh ticks, never on
  each poll.
- A systemd user manager that cannot see the unit at all (Nix profile on a
  non-NixOS distribution), or no user manager at all (no
  `$XDG_RUNTIME_DIR/systemd/private` socket, seen twice more than 5 s apart),
  no longer leaves the service unstarted: it is started directly, and the unit is looked for
  again every 5 minutes, after a failed direct start, and after a settings
  change. A masked or misconfigured unit stays off, and a failing `systemctl`
  while the user manager's socket exists is treated as temporary and never
  starts a second runtime. The read of the unit made while the service runs
  only learns who runs it (only an `active` unit counts) and never decides a
  start; it is tried at most every 5 minutes even when it times out.
  A failing `systemctl` with the manager socket present is rechecked every 2 s
  for about 30 s, then every 5 minutes. "No user manager" needs two sightings
  within 60 s of each other, a timed-out socket test counts as present, and a
  running service forgets an earlier sighting.
- A queued command refused under a conflict no longer leaves the status queued
  behind it (polling and Refresh kept working). Each step of a start belongs to
  one generation: an aborted start, or one superseded by a change of selected
  executable, never goes on to launch the old one. Setting or changing **Executable** during a start counts as
  a change of executable, even between two unclassified paths. A running service is never
  restarted because a unit appeared.
- With exactly one install found, every command and the direct start use that
  install's binaries, even when its directory is not on `PATH`, instead of
  whichever comes first there.
- The companion does not depend on niri or any compositor.
- When the running service reports its own install kind (`install_kind` in
  its status: `nix`, `system` or `source`), that wins for the display line,
  with "Development build" for `source`. Without it (the service is down, or
  is a 0.3 service) the file check above decides. Any other value counts as
  not reported. Published as `installKindReported` (empty when not reported).
- A reported kind never clears the "installed twice" error: with both
  installed, starts and commands stay blocked, as the companion cannot know
  which binary a start would use.
- If exactly one install is found but the running service says it is the
  other (`nix` against only `/usr/bin/wall-in-one`, say), the panel adds a
  quiet line saying which install the service is from and how to restart it
  (`systemctl --user restart wall-in-one.service`, or `wall-in-one ctl quit`
  for a directly started one). The companion reads the unit once to know which,
  and names no command until it does; the unit's file has a line of its own. It blocks
  nothing, and `source` never triggers it. The "Installed with..." line is
  hidden during a conflict.

## 2026-10-03 — Wall-in-One companion 0.2.1

### Wall-in-One companion 0.2.1

- A right-click menu for one display ("Play on eDP-2 only", or eDP-2's
  Next) that stayed open while eDP-2 was unplugged, or while the displays
  switched to mirrored, no longer sends its action to every display. It sends
  nothing, and the panel says "eDP-2 is no longer controlled on its own, so
  nothing was sent." A menu opened for every display stays global. Before,
  the mirrored "All displays" menu narrowed to its first display if the mode
  changed while it was open. (Final review F-3.)
- Correct the READMEs: a direct Rust runtime starts only with an executable
  override or without `systemctl`; the companion preview has 13 fixtures; and
  the VM tests pin Noctalia 5.2.0. (Final review D-1, D-3.)

## 2026-10-02 — HUE 0.4.2 and Wall-in-One companion 0.2.0

### Hydra Update Examiner 0.4.2

- Make up to three recheck attempts for a finished gate, 2, 4 and 8 hours
  apart, failed attempts included: Hydra can restart a build under the same
  ID. Refresh now rereads a finished gate and its blocker counts, and an empty
  blocker list is no longer final.
- Read the shared cache only while holding its lock, so two sessions can no
  longer undo each other's results or repeat each other's requests.
- Keep polling and Refresh working after the system clock is set back.
- Stop the helper after 50 seconds, or when the service that started it
  exits, and keep its requests in its own process group. A timeout or plugin
  unload can no longer leave a request running or the cache locked.
- Treat malformed evaluation counts as a failed refresh, so the last result is
  marked stale instead of showing wrong numbers as current. A cold refresh
  starts about 35 fewer processes.
- Translate all status text, including the tooltip, gate states and errors.
  The helper now reports facts and keys instead of English text. "Canceled"
  uses US spelling.
- Run the offline tests without Git history. The live comparator no longer
  reports the removed click hint as a difference.

### Wall-in-One companion 0.2.0

- Require Noctalia 5.2 (plugin API 32). `catalog.toml` gains a
  `[[plugin.release]]` row so hosts at API 17–31 keep installing 0.1.3. The VM
  tests now pin Noctalia v5.2.0.
- Rework the controls panel as the app's player bar, unfolded, now 380×600.
  Each display has a card with its picture, the wallpaper's name and why it
  is playing ("Frog day · from schedule", "your pick"). **Resume schedule**
  appears on any card that is your pick. In mirrored mode one card stands for
  all displays.
- Report separately run displays honestly. A mixed pair reads "Different on
  each display" instead of "following schedule". Play and pause are explicit,
  so a half-paused pair is never flipped.
- Add an All displays / one-display scope. One-display actions use
  `wall-in-one ctl on <connector> <verb>`, restricted to the app's own
  allow-list. A command replayed after startup keeps its display.
- The transport is now icons: shuffle, previous, play/pause, next and change
  wallpaper automatically. Random and Stop sit under ⋯. Playlists are a list
  with covers when the app sends them, and are chosen by id.
- Add right-click menus. A display's name opens that display's actions. A
  playlist offers "Play on eDP-1 only" and Open in Wall-in-One. Hovering a
  card, the header, a banner or a playlist shows what a line can't hold.
- Keep the wallpaper service up; there is no Start button any more. The
  companion starts the unit at load and, when it stops, restarts it after 5 s,
  15 s, 60 s and then every 5 minutes. It never adds to systemd's own
  restarts, and it allows at most three starts a minute. Exit 78
  (configuration) and start-limit-hit are retried only every 5 minutes, the
  latter after `reset-failed`. An absent unit is reported as not installed and
  a masked one as turned off; neither is started. This replaces 0.1.3's direct
  fallback on systemd hosts without the unit; executable overrides still run
  the direct runtime, under the same schedule.
- Never start the service while the app holds its upgrade or migration locks:
  the runtime guard, the deployed-upgrade lock and the profile lock. These are
  read from `/proc/locks` without taking them. `stat` and `awk` are new
  dependencies.
- Open the app through `wall-in-one ctl open <page>`, which raises a running
  app or launches it on that page. Repeated opens while a launch settles show
  the last page once instead of starting another process.
- Show one banner per condition, each with one action: a playback error or
  failed command (Open app), stale status (Refresh), battery (Battery
  settings), and skipped wallpapers (Review). Footer links open the app's
  Library, Playlists, Schedule and Displays pages. A failed command no longer
  marks the runtime stopped.
- While the service is down, the panel shows only the header's status line,
  one status card and the footer links. The card carries Open Wall-in-One only
  when the app alone can fix the problem, such as a configuration it rejects.
- Remove the rotation-mode rows, the stop hint, the permanent Refresh button,
  Plugin settings and the read-only display-assignment text. The panel shows
  no palette or colors.
- The bar's text is now the wallpaper on screen, as its setting has always
  said, not the playlist. Its tooltip uses the panel's wording.
- Opening the panel only refreshes it.
- An open panel now shows a stale status when it happens. Before, it only
  appeared after reopening the panel.
- Publish the display mode, the display that drives the desktop colors (to
  order cards; no color data) and the skipped-wallpaper count.
- Read the optional Release 2 status fields listed in the README when an app
  sends them. Without them, the panel falls back to the still's file name, the
  still itself, no end time and today's `ctl open` pages.
- Split shared code into Luau modules (`lib/status.luau`, `lib/wording.luau`,
  `lib/keepalive.luau`). `tools/validate.py` follows `require` and checks
  catalog release rows.
- Add 13 shared fixtures. A mock-host matrix runs them through the real
  service, panel and widget. A VM preview, `vm-preview-companion`, renders
  each in dark and light against a fake app and a fake `systemctl` that
  never reaches a real user manager.

## 2026-09-23 — HUE 0.4.1 and Wall-in-One companion 0.1.3

### Hydra Update Examiner 0.4.1

- Validate constituent responses before using their counts. Retry missing
  terminal details within a bounded budget; manual refresh can retry afterward.
- Discard provisional counts when a build becomes terminal. Cache schema 3
  rebuilds older cached observations once without changing plugin settings.
  The first refresh needs network access to populate the new cache.
- Reduce repeated `jq` processes when reading cached snapshots, preserving
  status and readiness behavior. Cached strings are never evaluated as code.
- Restrict requests and redirects to HTTPS, limit connection time, and cap
  responses at 16 MiB. Require curl 8.4 or newer for the streaming size limit.
- Remove an inaccurate right-click instruction and add offline regressions for
  malformed responses, retries, cache safety, and request/process budgets.

### Wall-in-One companion 0.1.3

- Pair with app 0.1.4; retain compatibility with app 0.1.3 status timeouts.
- Keep startup pending through temporary status delays within the existing
  startup deadline. Do not replay timed-out playback changes.
- Preserve the last good menu and clearly mark it stale while status is
  unavailable, instead of claiming the runtime has stopped.
- Back off repeated health-persistence failures without reporting a runtime
  failure; retry when the report or runtime identity changes.
- Extend offline Luau regression coverage. Startup, migration safeguards,
  executable overrides, and saved plugin settings remain unchanged.

## Repository validation

- Mirror the official v5 README, required-file, translation-segment, and tag
  contracts locally; keep per-plugin `LICENSE` files as an explicit additional
  repository policy rather than presenting them as an upstream requirement.
- Remove the artificial plugin-API ceiling so future positive API levels are
  accepted while capability-specific minimums remain enforced.
- Restructure the Wall-in-One README around the published Plugin,
  Usage, Requirements, and Settings sections, and document why Wall-in-One's
  isolated Luau entries cannot be split into ordinary imported modules yet.
- Point the Hydra parity fixture at the reachable rewritten commit `9be750a`.
  Its tree and helper blob exactly match the orphaned `8fc866d` baseline, so
  this repairs full-clone CI without changing the compatibility oracle.

## Wall-in-One 0.1.1 - Current runtime contract

- Require status schema version 2 and fail closed without replaying a captured
  control action when a newer or malformed snapshot cannot be interpreted.
- Raise serialized control callbacks from 8 to 55 seconds, above the app's
  bounded 45-second multi-display handover and below Noctalia's 60-second cap.
- Persist visible session-only crash/quarantine findings through one
  deduplicated `--sync-runtime-health` hand-off for direct-runtime installs;
  durable findings do not create a refresh loop.

## Wall-in-One 0.1.0 - Thin client for the standalone application

- Separate one-shot Random from persistent Cycle and Shuffle modes in the bar
  menu. Use a dice glyph for Random, action-labelled mode buttons, and expose
  the cycle session override with a return-to-app-default action.
- Add the Rust runtime's true Stop control and three-state playback display.
  Pause keeps the renderer resident; Stop releases it while the paired still
  remains visible.
- Decode the Rust runtime's atomic JSON `status` snapshot and build playlist,
  schedule, and read-only display-assignment views from it. The bar no longer
  depends on authoring-only `playlists`, `schedule`, or `displays` verbs, so its
  complete menu works while the GTK app is closed.
- Add direct previous, play/pause, next, random, shuffle, manual-playlist, and
  return-to-schedule controls. Open schedule and display configuration on their
  exact GTK pages; display assignment remains configuration rather than a
  runtime socket mutation.
- Prefer the packaged Rust user service and directly fall back to
  `wall-in-one-service --wait-for-config`. Stop starting the 71 MB Python
  compatibility service, which cannot provide the atomic runtime inventory.
- Make the plugin deliberately minimal: both widget clicks open one compact
  playlist menu; remove hidden playback gestures, the next/random shortcut,
  and the duplicated cycle, dynamics, interval, and palette controls.
- Add playlist switching, return-to-schedule, current calendar context, and
  read-only per-display assignment to the bar menu. Editing pairings,
  playlists, display assignments, and schedule rules remains in the full
  application.
- Start wallpaper automation when the plugin loads. Prefer the packaged
  `wall-in-one.service` systemd user unit and fall back to a detached
  `wall-in-one-service --wait-for-config`; opening the GUI no longer owns
  automation lifetime.
- Replace the in-plugin wallpaper implementation with a client for the
  standalone Wall-in-One GTK4 application. The plugin now owns a bar widget, a
  playlist panel, a singleton control service, and the `palette.json.tmpl`
  Noctalia user template, and nothing else.
- Drive the running processes only through `wall-in-one ctl <verb>`, which
  routes runtime commands to `$XDG_RUNTIME_DIR/wall-in-one-runtime.sock` and
  authoring-page requests to `$XDG_RUNTIME_DIR/wall-in-one.sock`. The singleton
  `control` service is the only entry that spawns a process; the widget and
  panel communicate through shared state channels.
  Captured control invocations carry an 8-second host callback timeout, at most
  one runs at a time, the status poll coalesces across placements, and repeated
  failures are logged once rather than every tick.
- Present the GTK configuration window through a detached, no-callback plain
  `wall-in-one` invocation. It activates the already-running service process.
- Add a focused offline thin-client gate covering the manifest, translations,
  Luau compilation, detached launch, startup deadline, bounded command queue,
  status parsing, and one-shot control replay.
- Treat a missing socket as the resting state rather than a fault: `ctl` exits
  3 immediately when nothing is listening, so the widget reads `Not running`,
  the panel disables its controls, and nothing spins or notifies.
- Exercise only runtime `status`, playback, shuffle, playlist-override, and
  schedule-follow verbs. Playlist, schedule, and display mutation remain in
  the app; `quit` is deliberately not exposed by the bar.
- Remove `backend.luau`, `renderer.luau`, `motionbgs.luau`, `palettes.luau`,
  `wallhaven.luau`, the six provider scripts, the 295 KB offline contract
  suite, `ADAPTERS.md`, `TESTING.md`, and the separately staged
  `wall-in-one-backend/` Python program and its test suite. All of that work
  now lives in the application.
- Retire the 4,967-line `vm-test-wall-in-one` NixOS gate along with the
  implementation it tested. The thin client has no replacement VM gate yet.

## Hydra Update Examiner 0.4.0 - Native v5 settings scopes

- Keep the shared channel, poll interval, and readiness threshold in the plugin
  settings owned by the singleton service.
- Put text mode, colors, searchable glyph pickers, and native gesture actions
  together in each bar placement's widget editor.
- Remove the duplicated shared/local appearance controls and inheritance
  switches introduced during the initial v5 compatibility port.

## Unreleased — Wall-in-One 0.8.0

- Add a library-first playlist-entry editor with six-card pages for stills,
  videos, and installed Workshop scenes. Rebinding preserves the occurrence's
  stable ID, list position, and insertion time; representative-still and palette
  edits update the selected medium's shared defaults instead of cloning hidden
  pairings. Keep only the existing collapsed manual representative-path escape
  hatch—playlist sources no longer require typed paths or Workshop IDs.
- Reconcile representative-still eligibility in fixed 32-record frame steps and
  queue the resulting render for the ordinary update callback. A frame callback
  still never constructs a complete panel tree, and source-picker pages perform
  only six bounded library-item projections.
- Reconcile Workshop metadata and palette name/preview indexes in fixed
  32-record frame steps, atomically swapping complete lookup snapshots. Editing
  one playlist occurrence hides the unrelated 24-card add drawer and all other
  rows, and a draft is now locked to its originating playlist and position.
- Defer graphical entry replacement from the shared-state watcher into a fixed
  16-slot primitive-only queue. The coordinator performs at most one full
  normalize/persist operation per ordinary update tick, while preserving the
  existing occurrence identity and shared-default semantics.
- Consolidate the separately installed process boundary into one Python 3.11+
  executable, `wall-in-one-backend`. Its exact generic schema-1 interface owns
  `library.scan`, `palettes.inventory`, `preview.sync`, and Wallhaven
  search/detail/download/clear; its `motionbgs-*` compatibility commands
  preserve the existing MotionBGS wire without moving network or parser work
  back into Noctalia.
- Move non-recursive image/video inventory construction, managed-sidecar
  validation, Workshop metadata indexing, representative lookup, sorting, and
  result paging out of the coordinator's Luau callback budget. The new
  `backend` service remains a bounded process/file bridge and validates the
  paged response incrementally before one atomic library publication.
- Move custom/community palette discovery and cache shaping, provider-preview
  LRU maintenance and thumbnail fetch coordination, and Wallhaven API/CDN
  transport, response shaping, validation, and no-replace downloads into the
  same backend. Keep private bounded caches at their stable plugin-data paths.
- Replace the visible MotionBGS-only program setting with one advanced
  **Wall-in-One backend program** path and fixed `wall-in-one-backend` PATH
  fallback. Retain `motionbgs_binary_path` as an invisible, MotionBGS-only
  compatibility fallback for the pre-0.8 standalone helper; it cannot select
  the generic backend used by library, palette, preview, or Wallhaven work.
- Add a Home setup card and matching documentation for the external backend.
  Pick the directory the backend should live in, press **Install in terminal**,
  and Wall-in-One writes the `pluginDataDir()/backend-path` pointer and opens
  the download in the configured terminal; a pointer aimed at a file that has
  not landed yet is simply unresolved, so it is safe to write first. The block
  is three readable commands: download raw content pinned to the full
  repository commit, verify it against the SHA-256 digest pinned in the plugin
  -- not a `.sha256` fetched from the same host that served the program -- and
  only then `chmod`, write the pointer, and run the backend self-test.
  **Copy commands** still covers terminals Noctalia cannot launch; the pasted
  form writes its own pointer from `$PWD`. Resolve an explicit advanced path
  first, the automatic pointer second, and the fixed PATH name last;
  automatically discover a pointer installed while the backend is missing and
  move an active legacy MotionBGS bridge onto that shared backend. Nothing is
  downloaded, verified, or executed until the user asks, and never silently in
  the background.
  A missing backend still degrades library/external-palette refresh, provider
  previews, and integrated shops without disabling host-coupled renderer,
  wallpaper/palette application, adaptive previews, configured playlists, or
  direct-site controls.
- Fix a panel that could not load at all. Luau allows 200 locals per function
  and an entry file is one function, so `panel.luau` had grown past the limit
  and failed to compile outright. Its constants and panel-scope routines are
  now fields of `const` and `panelUi`, which cost no registers; the offline
  contract asserts that placement and compiles every entry whenever
  `luau-compile` is reachable, so the ceiling cannot be crossed silently again.
- Route three panel reconciliation caches through `preview.wake()`. They called
  the preview scheduler's private `wakeUpdate`, which is scoped to that module's
  block and resolves to nil outside it -- Luau treats the name as a global, so
  the entry still loads and only the callback that reaches the line dies. The
  offline contract now rejects any call to a block-scoped local from outside
  its block.
- Give each expensive RPC step a service tick of its own. Noctalia meters
  `update` at 12ms of thread CPU. Decoding a response envelope and validating
  every page descriptor it names shared one callback, as did decoding a page and
  normalizing its first batch of entries, and unlinking a cancelled paged
  operation's page files was an unbounded run of stat/unlink pairs in a single
  callback -- that one is now drained in batches like validation already was.
  All three overran the budget on a real library scan, and repeated overruns
  disable a plugin outright. Validation is a little slower per page and no
  longer risks the ceiling. The panel's `update` now drains a
  pending render before stepping the preview scheduler for the same reason:
  finishing a provider-preview RPC and rebuilding every card in one callback
  overran the same budget, and a render the step requests is picked up on the
  next tick, which stays at the active poll interval while one is pending.
- Hand off to Steam instead of supervising it. Noctalia signals a timed-out
  command's whole process group, and `steam -applaunch` *is* the client rather
  than a launcher, so a cold client boot was killed at the ten-second deadline
  and reported as "Could not open Wallpaper Engine through Steam". Prefer the
  `steam://run` URL the client registers, which dispatches immediately when
  Steam is up and starts it first when it is not, fall back to the bare binary
  only where no opener exists, and background the command so the deadline is
  never reached. The coordinator never learns the pid, so it still owns no
  processes. A handoff has no result worth reporting: only a launcher that
  cannot start at all is now an error.
- Record the process boundary explicitly: Noctalia host APIs, IPC dispatch,
  adaptive `noctalia theme` preview/source hashing, exact-PID renderer
  ownership, and UI stay in Luau. Schedule resolution remains a small
  time-sensitive calculation; configuration normalization and managed deletion
  remain coupled to coordinated persistence/commit checks rather than gaining a
  lossy one-shot boundary.

## Wall-in-One 0.7.1 - Bounded panel work and download UX

- Keep full panel rendering out of `onFrameTick`; frame callbacks now advance
  only one bounded drag or preview-cache state-machine step. Memoize provider
  preview validation per result generation and render 36–48-result responses as
  fixed 12-card local pages.
- Add a host VM regression with 36 MotionBGS results, sustained frame delivery,
  bounded preview diagnostics, and explicit rejection of callback CPU-budget or
  panel-disable log records.
- Put Wallhaven downloads and MotionBGS HD/4K choices directly on result cards.
  Show downloading, queued, and already-on-disk state from provider status plus
  the managed library, reject exact duplicates, and retain a compact MotionBGS
  queue summary without claiming unavailable byte-level progress.
- Remove duplicated selected-item hero cards, full result URLs, long scraper
  implementation narration, and the external backend's absolute filesystem path
  from the main shop surface. Keep detailed state in Diagnostics.
- Replace the ordinary custom-still path field with a paged picker over indexed
  user and Wallhaven images, retaining a manual-path escape hatch. Eagerly
  prepare automatic video/Workshop representatives in the bounded coordinator
  capture path so adaptive palette previews use the item's pixels without
  applying a wallpaper, palette, or renderer.
- Retain four invisible inert manifest declarations for pre-0.7 global engine
  overrides. Noctalia API 17 cannot delete host-owned plugin settings, so this
  compatibility shim prevents permanent unknown-setting warnings while all
  runtime behavior remains per display.
- Publish provider-install and automatic-representative indexes from the
  coordinator's incremental library scan, cache palette and Workshop lookups,
  and page playlist rows in fixed 12-entry windows so cold or expanded routes
  cannot grow a panel render with the full library or playlist.
- Use fixed 1160 × 780 floating panel geometry to avoid the manager warning
  caused when a saved attached-placement override meets fill sizing. Keep the
  latest validated MotionBGS receipt authoritative until the managed-library
  refresh lands, closing the post-download duplicate-request gap.

## Wall-in-One 0.7.0 - External MotionBGS and runtime stabilization

- Move MotionBGS HTTP, HTML parsing, metadata caching, and downloads out of
  Noctalia's in-process Luau callbacks into the separately installed,
  one-shot Python 3.11+ adapter (consolidated into `wall-in-one-backend` in
  0.8). Keep
  `motionbgs.luau` as a thin bridge with no update tick or provider parser.
- Detect only the fixed adapter command on `PATH`, with an
  advanced absolute-path override. Probe the external program for the schema-1
  search/details/download/clear interface, bound request files to 8 KiB and
  response files to 128 KiB, and degrade only MotionBGS when the program is
  missing or incompatible. Keep independent **Open MotionBGS** and backend
  source links in the panel.
- Preserve the provider boundary's same-origin redirect validation, disabled
  ambient curl configuration, file-size backstop, MIME/signature cross-checks,
  bounded cache, atomic no-replace media installation, and sidecar ownership.
  Bind every RPC to a revocable per-operation guard and end-to-end deadline,
  and reject a final download route whose numeric media ID differs from the
  selected detail record before installation. Reject successful responses with
  missing or contradictory cache/source/time metadata, receipt provenance, or
  clear acknowledgement before publishing them to the coordinator.
  The staged source now lives in the repository's top-level
  `wall-in-one-backend/` directory; its 0.8 compatibility commands preserve
  this provider RPC contract.
- Fix fresh, non-customized Library-card editing by declaring the `panelUi`
  namespace before `openLibraryEntryPairing` closes over it. Add source-order
  and real fresh-Workshop callback coverage for the branch that previously
  resolved `panelUi` as a nil global.
- Bound Wallhaven shop navigation, large-result presentation, and preview
  scheduling so a route click does not concentrate list and thumbnail work in
  one panel callback.
- Page local-library and playlist-library cards in fixed 24-item views and
  playlist navigation in fixed 16-item views. Rebuild drag/drop indexes in
  64-record update slices, preserve the previous complete generation until an
  atomic swap, and include connected displays that do not yet have persisted
  output configuration.
- Validate provider-preview manifests, prune owned files, and remove owned
  orphans in four-entry update slices instead of one initialization callback.
  Keep virtual-library drag tokens separate from persisted-pairing tokens so
  paging and rescans cannot retain stale render-only payloads indefinitely.

## Wall-in-One 0.6.0 - Routed hub and owned renderers

- Replace the attached all-in-one scroll with a full-size floating routed panel:
  Home with one inset route per display; Library with
  Images/Videos/Wallpaper Engine; Shops with
  Wallhaven/MotionBGS/Steam Workshop; per-playlist routes; and Diagnostics.
- Render local libraries and both provider stores as four-column still-led
  browser grids on a 1280-pixel logical panel. Replace unsupported decorative
  box layout and button-variant properties, and split weekday, month, and
  playback controls into bounded rows instead of allowing them to overlap.
- Present image, video, and Workshop inventory as still-led pairing cards with
  selected/automatic representative behavior and an adaptive wallpaper palette
  by default.
- Make indexed media identity authoritative: each file or Workshop scene is an
  implicit pairing, its source is read-only in the item editor, orphan profiles
  cannot reappear as fake Library cards, and public pairing deletion is removed.
- Replace stacked playlist drawers and display selectors with visual draggable
  libraries. Playlist pages accept pairing cards into one reorderable entry
  list; display pages accept playlist cards into a fixed row-1 default followed
  by ordered scheduled overrides, where the lowest matching row wins.
- Make Wall-in-One the direct owner of all dynamic playback through `mpvpaper`
  and `linux-wallpaperengine`. Retire plugin discovery, renderer handoff modes,
  provider control relays, the configurable provider-panel slot, and renderer
  cooperation handshakes.
- Move engine policy into schema-5 per-display state: layer; video enable,
  mute, hardware decode, auto-pause mode and options; and Workshop enable,
  FPS, volume, silent/scaling/clamp behavior, and validated flags. Older
  persisted outputs receive explicit schema-5 defaults without reading removed
  manifest keys.
- Require independent explicit existing image and video roots. Do no scan,
  download, export, capture, managed-directory creation, or provider-cache
  initialization before the matching root is ready. Show the roots, derived
  `Wall-in-One/Wallhaven`, `Wall-in-One/Automatic Stills`, and
  `Wall-in-One/MotionBGS` children, relevant defaults, and private cache paths
  on each medium's Library page.
- Keep the palette service dormant until the explicit image root exists, and
  make provider searches submit immediately on Enter. Fix MotionBGS search
  controls so typed queries do not wait for an unrelated panel refresh before
  becoming actionable.
- Keep MotionBGS at one anchor per callback but use a temporary 16ms parser
  cadence and restore 250ms on every terminal path, reducing a live-like
  206-anchor parse from roughly 52 seconds to roughly 3.3 seconds. Accept only
  an exact same-origin `/search?q=X` → `/tag:<normalized-X>/` canonical redirect
  and apply the same rule to cache validation.

## Wall-in-One 0.5.0 - Provider stores and reusable pairings

- Complete the Wallhaven browser with exact/minimum resolution modes, all
  category/purity masks, Hot/top-list filters, stable random-page seeds, and
  previous/next navigation. Add truthful MotionBGS modes: one unpaged text
  search set, pageable latest/genre/tag/4K catalogs, discoverable genre presets
  with a custom-tag escape hatch, and guarded first-page-only HD
  results while the site's HD page redirect is broken. Parse large listing
  pages across bounded service ticks to respect Noctalia's callback CPU budget.
- Render Wallhaven and MotionBGS result stills through a panel-owned local
  preview cache instead of metadata-only rows. Preview ingress is restricted to
  the providers' validated image origins, capped at 2 MiB per file with four
  workers, and evicted at 64 entries or 64 MiB before local `ui.image` display.
- Remove write-only renderer metadata arrays so every shipped shell helper is
  clean under ShellCheck 0.11.0, and make the offline socket fixture explicit
  when a restricted test sandbox forbids AF_UNIX `bind()`.
- Enforce one-to-one manifest-setting translation coverage, remove the retired
  random-order label, and keep persisted playlist order limited to Rotate or
  Shuffle with Random as an explicit navigation action.
- Refactor late panel presentation/navigation helpers into bounded namespaces
  so the complete hub compiles below Luau's 200-local-register limit; make the
  VM compile, open, render, screenshot, and exercise IPC through the real hub.
- Add bounded exponential restart backoff for an owned renderer that exits
  after its startup probe, with exact acknowledgement/state resolution and a
  stable-run reset instead of an immediate playlist restart loop.
- Keep the last pairing's Noctalia static backing, theme mode, and palette
  selection configured when Wall-in-One stops. The VM now compares all three
  values across disable and verifies bounded palette teardown plus exact-PID
  child cleanup.
- Add a six-page attached-hub router with inset playlist/display routes,
  reusable still/video/Workshop pairing drawers, panel drag/drop with explicit
  button fallbacks, and per-screen default, playback, and calendar controls.
- Add config-schema-4 reusable pairings. Playlist occurrences retain stable
  IDs and safe bundle snapshots, follow catalog edits while linked, and detach
  without data loss when their source catalog card is deleted.
- Replace numeric schedule priority with visible list precedence, add month
  filters and overnight prior-date semantics, and add per-output rotate/shuffle
  and interval overrides with an explicit inherit state.
- Preview built-in, community, and custom palette roles in pairing editors. For
  wallpaper generators, call Noctalia's exact non-applying image palette CLI,
  serialize work, identify sources by SHA-256, reject content changes before
  accepting output, clean owned reload orphans, and keep a bounded cache.
- Keep direct wallhaven.cc and MotionBGS links independent of their optional
  integration paths, so users retain a wallpaper-focused browser fallback.
- Split the coordinator's compact protocol-4 lifecycle snapshot from
  revisioned config, runtime, and library domains. Publish large state only
  when dirty, coalesce panel rendering, and retain a protocol-3 rolling-reload
  fallback instead of repeatedly rebuilding the full hub from one shared key.
- Keep heavy domain publication inside Noctalia's callback budget by trusting
  explicit dirty marks, reusing already-normalized config documents, and using
  native JSON only for exact delta suppression of the small lifecycle object.
- Keep normalized plugin settings on the bounded lifecycle object so a settings
  edit does not republish the unchanged pairing and playlist catalog.
- Make library rescans path-sensitive and defer them out of Noctalia's bounded
  settings callback; provider, playback, palette, and gesture edits no longer
  enumerate unchanged media and Workshop roots.
- Queue live-renderer continuation before observational status publication after
  a paired still is applied, preventing callback-budget pressure from leaving a
  dynamic entry with only its backing image.
- Restore a previously running playlist's exact current entry after service
  restart without consuming rotate history or shuffle state, while preserving
  future due times and schedule precedence.
- Route native Wallhaven and community-palette HTTPS ingress through a bundled
  strict-origin bounded helper with redirects and ambient curl config disabled,
  private header-file credentials, resource/file-size limits, cancellation
  cleanup, response validation, and atomic no-replace installation.
- Disable ambient curl configuration in the bounded MotionBGS backend so its
  explicit same-origin redirect loop remains authoritative, and use bounded
  regular-file reads consistently for transport responses and stored backups.
- Keep managed roots authoritative when image/video roots overlap, require
  exact provider sidecars before exposing deletion, refresh same-path provider
  downloads by completion nonce, and give per-output renderer sockets
  collision-free private names.
- Centralize bounded Workshop-ID validation, separate parameterized IPC-only
  actions from gesture settings, and expose the existing volume step controls
  consistently in the hub and widget action pickers.
- Make VM provider readiness probes one-shot, then use bounded read-only state
  polling with focused fixture/call diagnostics instead of replaying requests
  while a provider is still working.
- Coalesce provider-inventory refresh bursts behind one active probe and one
  boolean follow-up latch, so a hot-swap request is not lost without allowing
  IPC events or subprocesses to accumulate.
- Replace the legacy per-output reel/cycle model with named reusable playlists,
  stable entry IDs, rotate/shuffle order, output-specific Quick Choice parking,
  independent per-output run state, and ordered month/weekday/time schedules.
- Bundle optional dynamic media, selected/automatic still policy, and a complete
  Noctalia theme policy in each playlist entry. New entries created in the
  editor default to adaptive wallpaper colors while preserving an explicit
  **Keep Current** compatibility choice.
- Add bounded built-in, wallpaper-generator, community, and custom palette
  inventory plus missing-selection fallback diagnostics and global
  palette-leader arbitration.
- Add a native Wallhaven official-API browser with optional header-only API-key
  authentication, bounded search/detail, validated managed JPG/PNG download,
  provenance sidecars, and a direct-site fallback.
- Add one shared `bottom` or `background` layer setting for internally owned
  mpvpaper and `linux-wallpaperengine` children, retaining `bottom` as the safe
  default and documenting the compositor-specific niri backdrop use case.
- Capture rendered Workshop PNGs through the exact owned
  `linux-wallpaperengine --screenshot` path with private staging, stable-file
  detection, atomic validation, and source-video/preview fallback. Preserve the
  legacy 1–120-frame setting while clamping the owned capture command
  to linux-wallpaperengine's five-frame maximum.
- Serialize native capture with existing per-output ownership, restore only a
  still-current displaced child, and reject stale callbacks after stop, hotplug,
  backend change, reload, or disable without signalling a foreign renderer.
- Allow internally owned mpvpaper and Wallpaper Engine children to coexist on
  different outputs, with exact-PID break-before-make replacement on one output
  and explicit process ownership boundaries.
- Add capability-driven playback IPC. mpvpaper uses a private socket for
  pause/resume/toggle, mute/unmute, and volume; Wallpaper Engine exposes only
  its supported signal controls. Commands are one-shot and idle heartbeats do
  not publish unchanged state.
- Add user-selected image/video roots, shared-root media classification, marked
  managed MotionBGS and Automatic Stills children, sidecar-gated deletion, and
  automatic cleanup of only the managed still belonging to an explicitly
  deleted managed video. Add a marked native Wallhaven child while keeping every
  file without Wall-in-One provenance outside its delete authority.
- Enable automatic still creation/pairing by default, keep manual exports in
  the user image root, make configured-manual pairing an immediate standalone
  backing action, and add Steam launch plus Workshop links.
- Carry the exact active Workshop ID and selected layer in renderer status and
  migrate config/runtime storage to schema 4/6 with stable pairing/playlist state, a
  bounded per-output `current_workshops` map, and recoverable two-document
  migration from config schema 1/2/3 and runtime schema 1–5.

## Wall-in-One 0.4.0 - Unified live library and mixed scheduler

- Add an API-17 internal renderer owner for `linux-wallpaperengine` and current
  mpvpaper, with exact child-PID supervision, hotplug-safe controls, bottom-layer
  playback, and complete `runStream` process-group teardown.
- Auto-browse local videos and Steam Wallpaper Engine Workshop projects; apply
  live sources only after generating or reusing a real Noctalia static pair.
- Add persistent per-output static/video/Workshop cycles with configurable
  interval, sequential/shuffle/random order, history, pause/resume, and manual
  navigation.
- Add a bounded MotionBGS HTML search/download provider with atomic local
  imports, source sidecars, explicit degraded status, and a permanent direct
  browser fallback.
- Add an early provider-control experiment, superseded by the directly owned
  renderer and native shop services in 0.6.0.
- Move the default generated-still location to Noctalia's wallpaper directory
  and retain the complete color scheme, palette-leader, renderer, widget glyph,
  label, and gesture customization surface.

## Wall-in-One 0.3.0 - Provider policy and backing export

- Prototype provider policy and backing export. The delegation model from this
  release was retired by Wall-in-One 0.6.0's native shops and owned renderers.

## Wall-in-One 0.2.0 - Live/static coordination preview

- Rename the early wallpaper hub and its plugin, widget, panel, service, and
  Control Center IDs to `goober/wall-in-one`.
- Prototype live/static coordination and full-resolution still export from
  configured video or Workshop sources.
- Pair an exported still through `setWallpaper` so Noctalia persists a real
  image for its backdrop, hooks, lock-screen fallback, and wallpaper-derived
  colors while the dynamic provider remains active.
- Add selectable color-scheme synchronization and an optional palette-output
  leader for Noctalia's single global palette. Preserve explicit lock-screen
  wallpaper overrides instead of rewriting them.
- Establish the initial safe video/preview fallback later replaced by owned
  rendered capture.

## Hydra Update Examiner 0.3.0 - Native glyph selection

- Make Noctalia's native searchable per-widget glyph picker the default through
  `use_shared_glyphs = false`.
- Decouple glyph inheritance from `use_shared_presentation`; shared readiness
  text and colors can now remain enabled while each placement chooses its own
  glyphs.
- Retain the four plugin-wide shared glyph names as an optional shared set for
  placements that explicitly enable **Use shared glyphs**. Current Noctalia v5
  renders root plugin glyph settings as text fields, so the native picker lives
  in the widget settings surface.
- Add adjacent-picker instructions, v0.2.0 migration guidance, and VM coverage
  that opens and captures the native **Pick a Glyph** menu.
- Normalize empty glyph values to valid state-specific defaults and pin both
  shared/local glyph-and-color inheritance combinations with VM render crops.

## Hydra Update Examiner 0.2.0 - Customization parity

- Restore all 13 v4-style controls to the plugin settings page as shared data
  and appearance defaults.
- Preserve v5 per-placement appearance controls behind an explicit **Use shared
  appearance** toggle, without hiding core color or glyph choices as Advanced.
- Restore hover-only readiness text through the native `onHover` callback.
- Add a native attached action panel with Refresh, Open Hydra, Plugin settings,
  and Documentation commands.
- Declare an overridable right-click action and target plugin API 15 for native
  gesture defaults and scoped settings opening.
- Add v4-to-v5 settings mapping and clearer plugin-versus-widget settings
  documentation.
- Pass the complete beta.7/API 15 VM integration gate with shared and override
  placements, hover rendering, the attached panel, documentation and scoped
  settings actions, all three hot-reload paths, screenshots, and clean
  shutdown.

## Hydra Update Examiner 0.1.0 - Public test candidate

- Start a native Noctalia v5 source repository layout.
- Publish the repository as a directly importable custom Git source and
  document Settings, CLI, declarative configuration, update, removal, and local
  path-development workflows.
- Exercise Git-source cloning, root-catalog discovery, and managed plugin
  materialization in the disposable beta.7 VM test.
- Port the QML host layer to a Luau service and bar widget.
- Convert v4 settings to typed TOML settings.
- Preserve the existing Hydra helper as the initial backend.
- Add stale-result handling, single-flight refreshes, validation, and CI staging.
- Update the manifest and catalog to the beta.3 `plugin_api = 3` compatibility
  gate and enforce translation-only setting labels and current catalog rules.
- Pass the beta.3 first-party linter/config validator and a temporary live host
  load of both the service and bar-widget entries.
- Move continuing native integration testing into a disposable NixOS VM using
  headless Sway, deterministic Hydra fixtures, IPC, hot reload, and a guest
  screenshot.
- Pass the complete beta.3/API 3 VM test, including native lint/config checks,
  the rendered `Launched` state, open action, both hot-reload paths, and clean
  shutdown without plugin or Luau errors.
- Update the source for current community validation rules, including nested
  lowercase translation keys and the documented thumbnail constraints.
- Pin the integration harness to Noctalia v5.0.0-beta.7 while intentionally
  retaining plugin API 3 as the oldest capability level used.
- Pass the complete beta.7/API 3 VM integration test on 2026-07-31.
